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

### Rate limits

All juries in a batch share one rate limiter, which keeps the batch at `RATE_LIMIT_FRACTION` (default 70%) of your per-minute limits in any 60-second window, so 429 errors shouldn't happen. Set the limits for your account in `.env` (defaults are Claude Haiku 5.5's: `RATE_LIMIT_RPM=4000`, `RATE_LIMIT_INPUT_TPM=2000000`, `RATE_LIMIT_OUTPUT_TPM=400000`). Input tokens count the way the API counts them: input + cache writes, not cache reads. `RATE_LIMIT_FRACTION=0` turns the limiter off; a limit left empty is not enforced. `MAX_CONCURRENCY` (default 100) only caps calls in flight.

- Before each call the limiter reserves 1 request plus estimated input and output tokens, and waits if that would go over. Early in a batch the estimate assumes no cache hits (request size / 3) and `max_tokens` of output. After 50 calls it uses the 90th percentile of what calls actually used. When a call finishes, the estimate is replaced by the real usage. A failed call keeps its estimate.
- A 429 (rate limited) or 529 (overloaded) answer is waited out (honouring `retry-after`, otherwise backoff up to 60 s) and retried for up to 15 minutes before the measurement is marked invalid. Other errors behave as before (transient ones retried 5 times).
- The batch summary has a `rate:` line: peak use in any 60 s window per limit (and % of the full limit), whether the limiter held calls back, and how many 429/529 retries there were. Example:

```
rate:        peak 60s 2,712 req (68% of 4,000), 1,351,220 input tok (68% of 2,000,000), 201,334 output tok (50% of 400,000); limiter 70% (held 40 calls, 12s total); 0 rate-limit/overload retries
```
