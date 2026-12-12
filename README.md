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

- `processed/residents.csv`: 12,514 synthetic jury-eligible residents of Buena Vista County, with demographics + 13 attitudes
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

## Simulation engine (in progress, `engine/`)

Reads the case (`data/storm_lake/case/night_knock.json`, kept in sync with CASE_FILE.md by the tests) and the residents, and writes runs in the format in [RESULTS_SCHEMA.md](RESULTS_SCHEMA.md). Deliberation settings are in the `[deliberation]` section of `config/storm_lake.toml`; set `JURY_CONFIG` to use another config file.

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

## Results graph (`graph/`)

Open `data/storm_lake/graph/viewer.html` in a browser to explore the results, as **one jury's story** or **the impact across all juries**. To rebuild it after new runs:

```bash
uv run python -m graph.run_all
```

See [graph/README.md](graph/README.md) for every graph and file, and [graph/TURINGDB.md](graph/TURINGDB.md) to load the graph into TuringDB (optional, not built yet).
