# Task: build the results knowledge graph in TuringDB

> Brief for Claude Code. Owner: Shreenij (knowledge graph). Read this whole file before writing code.
> Work in stages, run the tests after each stage, and stop to report at the end of each stage. **Do not commit or push**: I review and commit myself.

## Goal

Turn simulation results (`runs.jsonl`, format in `RESULTS_SCHEMA.md` v1.1) plus the static data (`residents.csv`, the case file) into a knowledge graph in **TuringDB**, then run analysis queries whose outputs the dashboard can read as JSON.

The real engine isn't producing results yet, so start with **mock runs**. When real `runs.jsonl` arrives, the only change should be the input path.

## Read first (in this order)

1. `RESULTS_SCHEMA.md`: the results contract (v1.1). The source of truth for every field.
2. `DATA_DICTIONARY.md`: `residents.csv`, `segments.csv`, `areas.csv`, and its "Suggested graph shape".
3. `data/storm_lake/case/night_knock.json`, loaded via `engine/case.py` (`load_case`): arguments with `relies_on`, disputed facts, evidence, witnesses, wildcards.
4. `engine/rules.py` and `engine/settings.py`: `final_verdict`, `assign_roles`, `stop_reason_after_round`, deliberation settings.
5. TuringDB docs: https://docs.turingdb.ai/llms.txt (index), especially "Import a JSONL file", the Python SDK reference and the Cypher pages. If the TuringDB Claude Code skill is installed, use it.

## Rules

- **Don't modify** `engine/`, `pipeline/`, `web/`, `RESULTS_SCHEMA.md` or existing data. New code goes in a new package `graph/`, new tests in `tests/test_graph_*.py`, outputs under `data/storm_lake/graph/`.
- **Reuse** `engine/case.py` and `engine/rules.py` instead of re-implementing case loading, roles or verdict logic.
- **Code calculates, never the LLM:** delta, verdicts, roles, statistics.
- Python ≥ 3.11, `pandas`, `numpy`, `turingdb>=3.1` (add with `uv add turingdb`). Keep everything seeded and deterministic.
- Keep mock and real data apart: mock runs carry `"mock": true` and live in `data/storm_lake/results/mock/`.
- **Robust deployment:** the graph builder must always write `graph.jsonl` (and the node/edge CSVs) even if TuringDB isn't installed or fails to load. Analysis must have a pandas fallback for any query TuringDB can't run, and log which path it used.

## Stage 1: mock results (`graph/mock_runs.py`)

Write `python -m graph.mock_runs --runs 20 --out data/storm_lake/results/mock/runs.jsonl`, producing valid v1.1 records:

- Draw 12 jurors per run from `residents.csv` (seeded; skip `english_ability` "Not well" / "Not at all").
- `persuadability` and `assertiveness`: `engine/persona.py` doesn't exist yet, so use a clearly labelled placeholder (stable per `resident_id`, e.g. a hash) and a `TODO` to swap in `engine.persona` when it lands.
- Measurements per juror in order: `gut` → `evidence` (trigger `trial`) → one `argument` per argument in a shuffled `argument_order` (with `pos`) → `deliberation` rounds.
- Leanings: crude, believable rules (attitudes give the gut prior; prosecution arguments push +, defence −, scaled by persuadability; noise). Verdict from leaning (e.g. > 40 → A, > −10 → B, else C).
- Roles via `engine.rules.assign_roles`; deliberation up to `max_rounds` with early stop via `engine.rules.stop_reason_after_round`; `final_verdict` via `engine.rules.final_verdict`.
- Speakers write `turns`; listeners name `influenced_by` (a speaker) most of the time; ~15% of measurements have a `question` with a `q_target` (argument, fact or evidence ID from the case).
- Vary convergence between runs so the verdict mix includes hung **and** unanimous juries.
- Validate each record against every check in `RESULTS_SCHEMA.md` → "Checks the engine should run" before writing it. Put the validator in `graph/validate.py` so it can also check real runs.

## Stage 2: build the graph (`graph/build.py`)

`python -m graph.build [--runs PATH] [--out data/storm_lake/graph]` writes:
- `graph.jsonl` in TuringDB's import format
- `nodes_<Label>.csv` and `edges_<TYPE>.csv`, for inspection and the pandas fallback
- `build_report.json`: counts per label and edge type, invalid rows skipped, and the input file hash

### TuringDB JSONL format (verify against the docs)

- Node: `{"type":"node","id":"0","labels":["Resident"],"properties":{...}}`
- Relationship: `{"type":"relationship","id":"0","label":"SHIFTED","start":{"id":"5"},"end":{"id":"9"},"properties":{...}}`
- Node IDs **and** relationship IDs are integers starting at 0 with no gaps (two separate sequences). Keep a mapping from natural keys (`BV-00417`, `run-007`, `P2`) to integer IDs, and store the natural key as a property (`key`).
- One label per relationship. Properties are scalars only: join lists with `;`. Leave out null properties.
- `LOAD JSONL` reads only from the `data/` subfolder of TuringDB's working directory.

### Nodes

| Label | From | Key | Main properties |
|---|---|---|---|
| `Area` | `areas.csv` | `area_id` | name, level |
| `Segment` | `segments.csv` | `segment_id` | party, ethnicity, community, educ, age_band, sex |
| `Resident` | `residents.csv` (all 12,514) | `resident_id` | scalar demographics + the 13 attitudes (see DATA_DICTIONARY) |
| `Case` | case JSON | `case_id` | title |
| `Argument` | case JSON | `id` (P1…D8) | side, title |
| `Fact` | case `disputed_facts` | `id` (F1…) | point |
| `Evidence` | case `evidence` | `id` (E…) | name |
| `Witness` | case `witnesses` | `id` (W…) | name, side |
| `Jury` | each run | `run_id` | seed, final_verdict, rounds_used, max_rounds, stop_reason, decision_rule, mock, prompt_version, cost_usd |
| `Question` | measurements with `question` | `run_id`/`resident_id`/step | text, phase |

### Relationships

| Type | Direction | Properties |
|---|---|---|
| `PART_OF` | Area → Area | |
| `LIVES_IN` | Resident → Area | |
| `IN_SEGMENT` | Resident → Segment | |
| `HAS_ARGUMENT` | Case → Argument | |
| `RELIES_ON` | Argument → Fact / Evidence / Witness | from `relies_on` |
| `TRIED` | Jury → Case | |
| `SEATED_ON` | Resident → Jury | run_id, seat, role, foreperson, persuadability, assertiveness, gut_leaning, evidence_leaning, trial_delta (= evidence − gut), post_argument_leaning, final_leaning, final_verdict (the juror's own), deliberation_delta (= final − post_argument) |
| `SHIFTED` | Argument → Resident | run_id, pos, delta (vs the previous measurement; the first argument is compared with `evidence`), leaning_after, confidence, verdict |
| `PERSUADED` | Resident (speaker) → Resident (listener) | run_id, round, delta, turn_id (the turn by that speaker in that round) |
| `ASKED` | Resident → Question | run_id, phase |
| `GAP_IN` | Question → Argument / Fact / Evidence | from `q_target` |

Skip rows marked `"valid": false`, and count them in `build_report.json`.

## Stage 3: load into TuringDB (`graph/load.py`)

`python -m graph.load [--graph jury]`:
- Prefer **embedded mode** (no server): `TuringDB(type="embedded", data_dir=...)`. Fall back to a server URL from the env var `TURINGDB_URL` if set.
- Copy `graph.jsonl` into the working directory's `data/` folder, run `LOAD JSONL 'graph.jsonl' AS jury`, and set the graph active.
- Verify with `CALL db.labels()` and `CALL db.edgeTypes()`, and check the counts match `build_report.json`.
- If the graph name already exists, follow the docs to replace or version it. Rebuilding everything each time is fine (about 13k nodes).

## Stage 4: analysis queries (`graph/analyse.py`)

`python -m graph.analyse` writes one JSON file per dashboard panel to `data/storm_lake/graph/outputs/`. Use Cypher through the SDK (it returns pandas DataFrames). Where an aggregation isn't supported, pull rows and aggregate in pandas. Each output records `"source": "turingdb" | "pandas_fallback"`.

1. `argument_ranking.json`: per argument: mean `SHIFTED.delta`, n, side, and a **95% bootstrap CI that resamples juries (runs), not measurements**, because measurements inside one jury aren't independent. 2,000 resamples, seeded.
2. `segment_shift.json`: mean delta per argument × segment dimension (`age_band`, `party`, `community`, `educ`), with n. Flag cells with n < 10.
3. `trial_effect.json`: mean `trial_delta` overall and by segment dimension.
4. `verdicts.json`: distribution of `final_verdict`, `stop_reason`, and `rounds_used`.
5. `persuasion.json`: PERSUADED edges aggregated (speaker role → listener role, mean delta, count per round, so runs that stopped early don't skew counts), plus the top 10 edges.
6. `gaps.json`: question counts by `q_target`, with labels from the case file.
7. `replay.json`: the single largest absolute `PERSUADED.delta`, with its run, both residents (key demographics), the round, and the speaker's turn text from `runs.jsonl`.
8. `jury_subgraph_<run_id>.json`: nodes and edges for one run (jury, its 12 residents, arguments, questions), in a simple `{nodes:[], links:[]}` shape for a front-end graph view. Default: the run that contains the replay moment.

## Stage 5: tests and one command

- `tests/test_graph_build.py`: node and relationship IDs are contiguous from 0; every relationship's start and end exist; counts match the runs; `SHIFTED.delta` matches hand-computed values on a tiny fixture; invalid rows are skipped and counted.
- `tests/test_graph_mock.py`: mock runs pass `graph/validate.py`, and `final_verdict` matches `engine.rules`.
- `tests/test_graph_analyse.py`: bootstrap CI contains the mean and is reproducible with the seed.
- `graph/run_all.py`: `python -m graph.run_all [--runs PATH]` runs build → load (skip with a warning if TuringDB is unavailable) → analyse.
- Add a short `graph/README.md`: commands, outputs, and how to switch from mock to real runs.

## Definition of done

`uv run pytest` passes, and `uv run python -m graph.run_all` on 20 mock runs produces `graph.jsonl`, loads it into TuringDB (or clearly reports why not), and writes all files in `outputs/`. Report the counts, the verdict mix, the top 3 arguments with CIs, and anything in the TuringDB docs that contradicted this brief.
