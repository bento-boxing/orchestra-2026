# Synthetic Jury Simulator: Storm Lake, Iowa

Hackathon project: simulate mock juries from AI personas built on the real makeup of a venue.

## Start here

| Doc | What's in it |
|---|---|
| [PROJECT_BRIEF.md](PROJECT_BRIEF.md) | The idea, pipeline, pitfalls, demo scope, team split |
| [CASE_FILE.md](CASE_FILE.md) | Fictional case *State of Iowa v. Dale Hendricks* ("The Night Knock"), with argument IDs |
| [DATA_SOURCES.md](DATA_SOURCES.md) | Public data sources, how they're stitched, headline numbers, caveats |
| [DATA_DICTIONARY.md](DATA_DICTIONARY.md) | Output tables, columns, keys, suggested graph shape |
| [graph/README.md](graph/README.md) | **Results**: the graphs, the knowledge graph behind them, and where every file is |

## Data (already built, in `data/storm_lake/`)

- `processed/residents.csv`: 12,514 synthetic jury-eligible residents of Buena Vista County, with demographics + 13 attitudes (+ Big Five personality if you add the ANES files, see below)
- `processed/validation.md`: checks against Census totals and the 2024 vote
- `processed/snapshot.md`: town vs. county vs. state headline numbers
- `raw/`: source downloads + `manifest.json` (URLs, timestamps, sha256)

## Rebuild from scratch (needs [uv](https://docs.astral.sh/uv/), Python 3.11+)

```bash
uv sync
uv run python -m pipeline.fetch      config/storm_lake.toml
uv run python -m pipeline.snapshot   config/storm_lake.toml
uv run python -m pipeline.population config/storm_lake.toml
uv run python -m pipeline.validate   config/storm_lake.toml
```

No API keys needed. Seeded, so the same output every time.

### Optional: Big Five personality from ANES

Jurors get Big Five (OCEAN) personality scores fitted on the American National Election
Studies, if you have the ANES files. ANES needs a free account and its terms forbid
sharing the data, so the files are **not in git** (`data/anes/raw/` is git-ignored).
Without them everything runs as before (rule-based `persuadability` / `assertiveness`).

1. Register (free) at <https://electionstudies.org/data-center/> and accept the terms.
2. Download the **2016 Time Series** (and, for more respondents, the **2012 Time Series**)
   in Stata `.dta` format (CSV or the pipe-delimited ASCII file also work).
3. Unzip into `data/anes/raw/`, any sub-folders, e.g.
   `data/anes/raw/anes_timeseries_2016/anes_timeseries_2016.dta`. Duplicate
   `_Stata12` / `_Stata13` copies and the codebook PDFs are ignored. To keep the files
   elsewhere, set `ANES_RAW_DIR` (see `.env.example`).
4. Record the files and rebuild the pool:

```bash
uv run python -m pipeline.fetch      config/storm_lake.toml --only anes   # hashes into manifest.json
uv run python -m pipeline.population config/storm_lake.toml               # adds big5_* columns
```

How it works: [DATA_SOURCES.md](DATA_SOURCES.md) (ANES row and step 7); columns:
[DATA_DICTIONARY.md](DATA_DICTIONARY.md#big-five-personality-optional-source-anes-2012--2016-tipi-modelled).

## Run it for another county

Everything specific to a place is in the venue config (`config/*.toml`); the pipeline and the engine read it from there. [`config/examples/gainesville_ga.toml`](config/examples/gainesville_ga.toml) (Hall County, Georgia) is a worked example.

1. **Write a config.** Copy `config/storm_lake.toml` (or the example) and set `[venue]`: `name = "<Town>, <State>"`, `county_name`, and the FIPS codes `state_fips`, `county_fips`, `place_fips` (the town) and `state_abbr` (lower case, as in the Census PUMS file names). Codes: <https://www.census.gov/library/reference/code-lists/ansi.html>. From these the config derives the data folder (`data/<town>/`), the area ids (`<town>`, `rural_<county>`), the resident id prefix (county initials), the state name and the Census region. Any of them can be set explicitly (see the comments in `config/storm_lake.toml`).
2. **Fetch and build** (no API keys; Census, BLS, the county election results file and the GSS are public):

   ```bash
   uv run python -m pipeline.fetch      config/<venue>.toml
   uv run python -m pipeline.snapshot   config/<venue>.toml
   uv run python -m pipeline.population config/<venue>.toml
   uv run python -m pipeline.validate   config/<venue>.toml
   ```

   Read `data/<venue>/processed/validation.md`: the pool should match the Census jury-pool totals and the county's 2024 vote. The raw downloads are tens of MB: add `data/<venue>/` to `.gitignore` unless the team wants it committed.
3. **Point the engine at it.** In `.env` set `JURY_CONFIG=config/<venue>.toml` and leave `CASE_JSON`, `RESIDENTS_CSV` and `RESULTS_JSONL` blank: they then default to the config's `[case] path`, `data/<venue>/processed/residents.csv` and `data/<venue>/results/runs.jsonl`. (If they still name Storm Lake's files, `engine.run` stops with an error rather than mixing venues.) Persona text then says "You live in the town of <Town>" / "in rural <County>, outside <Town>" and "born in <State>".

**Automatic:** Census tables (town, county, state), PUMS microdata for the PUMA(s) covering the county, the county's presidential results, BLS QCEW, GSS attitudes; raking to the town and rest-of-county totals; party calibration to the county's latest vote; area names; persona place text.

**Written by hand:**

- **The case** (`[case] path`). `data/storm_lake/case/night_knock.json` encodes *Iowa* law: the charge and lesser offence, the verdict options and their elements, `legal_rules` (self-defense, no duty to retreat at home, presumptions), the court name and the story's place names. A venue in another state needs its own case file with that state's offence definitions and jury instructions, checked by a lawyer. The judge's verdict-urging ("Allen-type") instruction is the ABA standard wording (`JUDGE_INSTRUCTION` in `engine/prompts.py`); some states restrict such instructions, so check it, or set `judge_instruction = false` in `[deliberation]`.
- **The local-industry flag** (`[economy]`): `key_industry_codes` (ACS PUMS `INDP` codes), a short `key_industry_label`, the persona phrase `key_industry_workplace` and, for the snapshot, the QCEW `key_industry_naics` code. Leave the codes out if no single employer dominates. The column keeps its Storm Lake name, `works_in_meatpacking`, so `graph/` and `web/` keep working.
- **`town_community`** if the town is not a small city (10,000–49,999 people): `urban_suburban` or `rural`. It picks the GSS community type used by the attitude model.
- **The website** (`web/`): the Story text, chapters, map and portraits are written for Storm Lake, and `pipeline.demo_export` / `pipeline.results_export` write into `web/public/data/` for the current venue only.

## Simulation engine (in progress, `engine/`)

Reads the case (the config's `[case] path`: `data/storm_lake/case/night_knock.json`, kept in sync with CASE_FILE.md by the tests) and the residents, and writes runs in the format in [RESULTS_SCHEMA.md](RESULTS_SCHEMA.md). Deliberation settings are in the `[deliberation]` section of `config/storm_lake.toml`; set `JURY_CONFIG` to use another config file.

```bash
uv sync
uv run pytest
```

### Run juries

Copy `.env.example` to `.env`. With `LLM_BACKEND=fake` (the default) runs are free, instant and marked `"mock": true`. For real runs set `LLM_BACKEND=anthropic` and `ANTHROPIC_API_KEY` (about 4–8 cents per jury on Claude Haiku 5.5).

Run from the repo root:

```bash
uv run python -m engine.run --n 1 --backend fake            # dry run
uv run python -m engine.run --n 20 --seed 1 --backend anthropic
uv run python -m engine.run --n 20 --seed 1 --prefix noP4 --remove P4   # leave an argument out
uv run python -m engine.run --n 20 --seed 1 --prefix x6 --wildcard X6   # admit a wildcard fact
```

Each finished jury is appended as one line to `data/storm_lake/results/runs.jsonl` (`--out` to change). Run ids are `<prefix>-<seed>`; reusing one is refused. The same seed draws the same jury, so compare variants on the same seeds.

Deliberation settings are in `config/storm_lake.toml` `[deliberation]`. As in a real trial, a deadlocked jury is not sent home the first time: the judge gives a verdict-urging instruction once and the jury deliberates again (`judge_instruction`, `instruction_by_round`; see RESULTS_SCHEMA.md flow step 5). `--no-judge-instruction` switches it off for a batch.

### Watch a jury live

Add `--live` to print what each juror says and decides as it happens (works with the fake backend too, as a free demo of the format):

```bash
uv run python -m engine.run --n 1 --seed 1 --backend anthropic --live                # everything
uv run python -m engine.run --n 5 --seed 1 --live=deliberation --live-run run-0003   # one jury, rounds only
```

```
[run-0001] jury drawn: 12 jurors, arguments in order P3 P4 D5 ...
[run-0001]   seat  1 BV-02340  (54M, white, farmer, rural; persuadable 35, assertive 70)
[run-0001] ── gut reaction to the neutral case packet ──
[run-0001] gut        J4  C    −20           "I'd want to know why he fired without looking."
[run-0001] ── argument 3/15 D2 (defense): ... ──
[run-0001] arg D2     J4  C→B  +20 (▲+40)    "..."
[run-0001] round 2    ── speakers in order: J7, J2, J9 (swing), J11, J4 ──
[run-0001] round 2    J7 says (C −40, ▼−5):
[run-0001]              Juror 4, I hear you, but he called 911 before he ever touched that gun...
[run-0001] round 2    J9  C→B  +15 (▲+35)    moved by J4 "..."
[run-0001] round 2    tally A 1 · B 10 · C 1  (1 verdict change)
[run-0001] ⚖ judge's instruction after round 4 (A 1 · B 10 · C 1): the jury is sent back to keep deliberating
[run-0001] STOP stalemate after round 7 — hung (A 1 · B 10 · C 1)
```

Leaning runs from −100 (sure not guilty) to +100 (sure of verdict A); ▲/▼ is the change since that juror's previous reading, and `C→B` marks a verdict change. `--live` (= `--live=all`) shows every phase, about 200 lines per jury; `--live=deliberation` shows only the rounds, the judge's instruction and the stop line. Lines from parallel juries interleave, each prefixed by its run id; `--live-run RUN_ID` shows one jury. Colour is used only on a terminal and never when `NO_COLOR` is set.

`--live-jsonl PATH` also appends every event as one JSON line (e.g. for a dashboard to tail). It is a separate file from `runs.jsonl`, its format is unstable and not part of RESULTS_SCHEMA.md; `runs.jsonl` remains the only results. In code, pass `on_event=callback` to `engine.jury.run_jury` to get the same events (`engine/events.py`).

### Live jury in the Studio

Watch a jury in the web app while the engine runs it:

1. In `web/`, run `npm run dev` and open the Studio (`#/studio`), then pick **Live**. It shows "Waiting for a live jury…" until events arrive.
2. From the repo root, start one jury:

   ```bash
   bash scripts/live_jury.sh --seed 1                  # real jury: about 2-3 minutes, about $0.07
   bash scripts/live_jury.sh --seed 1 --backend fake   # free dry run, finishes in about a second
   ```

The script clears `web/public/live/events.jsonl` (git-ignored), runs `engine.run --n 1 --live-jsonl web/public/live/events.jsonl` with results in a temp file, and passes any extra args through (`--seed`, `--backend`, `--remove P4`, ...). The Studio polls that file once a second: the twelve seats move with each juror's latest leaning and verdict, with the current phase or round, the latest statement, the vote tally, the judge's instruction and the final verdict. Running the script again starts the view over. It works only with the dev server (`npm run dev`), not in a static build.

## Results graph (`graph/`)

Open `data/storm_lake/graph/viewer.html` in a browser to explore the results, as **one jury's story** or **the impact across all juries**. To rebuild it after new runs:

```bash
uv run python -m graph.run_all
```

See [graph/README.md](graph/README.md) for every graph and file, and [graph/TURINGDB.md](graph/TURINGDB.md) to load the graph into TuringDB (optional, not built yet).

## Trial playbook (`analysis/`)

Turns the jury runs into evidence-backed advice for **both sides**: arguments to lead with, keep, rework or cut; gaps to close (what jurors still ask); evidence to emphasize; phrasing that moved simulated jurors; jury-selection topics (attitudes and life circumstances only, never race, ethnicity, origin, language, sex or religion); and what to expect from the other side.

```bash
uv run python -m analysis.playbook --dry-run     # facts only, free, no API call
uv run python -m analysis.playbook               # facts + one Claude Opus 5.5 call
uv run python -m analysis.playbook --compare data/storm_lake/results/noD2.jsonl --compare-label "Without D2"
```

1. **Facts (code):** `playbook_facts.json`: verdicts and hang rate (with where hung juries ended up), the judge's instruction (schema 1.3), the trial's effect, each argument's mean shift with a 95% interval that resamples whole juries ("clear" only if it excludes 0; "backfire" if it clearly helps the other side), argument × attitude-group contrasts (groups of 20+ jurors), jurors' open questions, evidence cited by jurors who moved, the most persuasive deliberation moments with the speaker's words, and the holdouts in hung juries. `--compare` adds the verdict difference for an experiment file (e.g. runs made with `--remove D2`).
2. **Playbook (one API call):** Claude Opus 5.5 (`ANALYSIS_MODEL`), adaptive thinking, effort high, structured output, with a server-side fallback if the model declines. It writes `playbook.json`; `playbook.md` is rendered from it in code. Every claim must quote a number from the facts; numbers it can't find in the facts, unknown argument ids and quotes that don't match a persuasive moment are listed under "Automatic checks".

Outputs go to `data/<venue>/results/playbook/`, i.e. `data/storm_lake/results/playbook/` (`--out-dir` to change; `--runs` defaults to `$RESULTS_JSONL`, else the venue's `results/runs.jsonl`). Credentials as for the engine: `ant auth login`, or `ANTHROPIC_API_KEY` in `.env`. The prompt is about 28K tokens for 20 juries, so one playbook costs roughly $0.30–0.60 (Opus 5.5: $4/M input, $20/M output, thinking included); the script prints the actual tokens and cost.

**Read it with care:** the jurors are simulated from synthetic residents, 20 juries give wide intervals, the case is fictional with simplified law, and segment contrasts are leads (many are tested, so some are chance). It is a preparation aid, not a prediction or legal advice.

## Story as a PDF

`deck/trial-run.pdf` is the website's Story, one page per chapter, plus a page of the Studio's Live view. With `npm run dev` running in `web/`:

```bash
uv run --with playwright --with pillow python -m playwright install --with-deps chromium-headless-shell
uv run --with playwright --with pillow python scripts/story_pdf.py http://localhost:5173/ deck/trial-run.pdf /tmp/story_shots
```

PDF can't play animation, so each page is a still of the chapter.
