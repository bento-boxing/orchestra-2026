# Synthetic Jury Simulator: Storm Lake, Iowa

Hackathon project: simulate mock juries from AI personas built on the real makeup of a venue.

## Start here

| Doc | What's in it |
|---|---|
| [PROJECT_BRIEF.md](PROJECT_BRIEF.md) | The idea, pipeline, pitfalls, demo scope, team split |
| [CASE_FILE.md](CASE_FILE.md) | Fictional case *State of Iowa v. Dale Hendricks* ("The Night Knock"), with argument IDs |
| [DATA_SOURCES.md](DATA_SOURCES.md) | Public data sources, how they're stitched, headline numbers, caveats |
| [DATA_DICTIONARY.md](DATA_DICTIONARY.md) | Output tables, columns, keys, suggested graph shape |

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
