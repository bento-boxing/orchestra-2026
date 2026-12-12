# Jury Engine web demo

Two modes:

- **Story** (`/`): the pitch, chapter by chapter. Press PageDown/PageUp (what a presentation clicker sends) or ←/→ to jump between chapters.
- **Studio** (`/#/studio`): the lawyer's view. Replay a deliberation, pause it, take a juror's seat, and put an argument to the other eleven.

## Run

```bash
npm --prefix web install
npm --prefix web run dev
```

Open http://localhost:5173.

## Where the data comes from

| File in `public/data/` | Written by | Real or sample |
|---|---|---|
| `town.json` | `uv run python -m pipeline.demo_export` | Real: ACS, QCEW, election returns |
| `jury.json` | same | Real draws from the synthetic pool. Names, bios and `gut_leaning` are placeholders until `pipeline/personas.py` exists |
| `runs/sample-0001.json` | `uv run python -m pipeline.sample_run` | **Sample**: hand-written deliberation using the real jury |
| `metrics.json` | same | **Sample**: hand-written batch metrics |

Anything with `"source": "sample"` shows a dashed "Sample" tag in the UI. Once the engine writes the same files with `"source": "engine"`, the tags disappear.

## Plugging in the engine

- **Runs:** write `runs/<id>.json` in the shape of `Run` in `src/data.ts`. Every event carries the full 12-seat leaning vector, from −100 (certain not guilty) to +100 (certain guilty of murder 2).
- **Live "join":** set `VITE_ENGINE_URL`. The studio then POSTs `{text, argument_id, leanings, taken_seat, juror_ids}` to `$VITE_ENGINE_URL/present` and expects `{argumentId, leanings, shifts: [{seat, delta, reasons}], replies?}` back. Without it, `src/engine.ts` runs an offline preview model, and the UI says so.
