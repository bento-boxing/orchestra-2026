"""Write the web app's metrics.json (Results and Hero chapters) from real simulated juries.

    uv run python -m analysis.web_metrics --runs data/storm_lake/results/runs.jsonl \
        --parallel 40 --wall-minutes 25

Replaces the hand-written sample (source "sample") with numbers from runs.jsonl
(source "engine"), so the web app drops its "Sample" tags. The format is the one
pipeline/sample_run.py documents (web/src/data.ts `Metrics`). Findings keep whatever
is already in the file unless `--findings` points at a JSON list of {title, body}.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from analysis.facts import load_segments
from engine.results import read_runs

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "web" / "public" / "data" / "metrics.json"
OUTCOME_LABELS = {
    "hung": "Hung jury",
    "B": "Involuntary manslaughter",
    "C": "Not guilty",
    "A": "Murder 2nd degree",
}


def _pcts(counts: dict[str, int], total: int) -> dict[str, int]:
    """Whole-number percentages that add up to 100 (largest remainders)."""
    raw = {k: 100 * v / total for k, v in counts.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - out[k], reverse=True)[: 100 - sum(out.values())]:
        out[k] += 1
    return out


def build_metrics(runs_path: str, parallel: int, wall_minutes: float | None) -> dict:
    runs = read_runs(runs_path)
    if not runs:
        raise SystemExit(f"no runs in {runs_path}")
    ids = {j.resident_id for r in runs for j in r.jurors}
    community = {rid: seg.get("community") for rid, seg in load_segments(resident_ids=ids).items()}

    counts = {k: 0 for k in OUTCOME_LABELS}
    for r in runs:
        counts[r.final_verdict] = counts.get(r.final_verdict, 0) + 1
    pct = _pcts(counts, len(runs))
    outcomes = [{"id": k, "label": OUTCOME_LABELS[k], "pct": pct[k]} for k in OUTCOME_LABELS]

    deltas: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    questions = 0
    for r in runs:
        for j in r.jurors:
            group = "rural" if community.get(j.resident_id) == "rural" else "town"
            prev = None
            for m in j.measurements:
                if m.question:
                    questions += 1
                if m.phase == "argument" and prev is not None:
                    d = m.leaning - prev
                    deltas[m.trigger]["all"].append(d)
                    deltas[m.trigger][group].append(d)
                prev = m.leaning
    mean = lambda xs: round(sum(xs) / len(xs), 1) if xs else 0.0  # noqa: E731
    impact = [
        {"id": a, "all": mean(d["all"]), "rural": mean(d["rural"]), "town": mean(d["town"])}
        for a, d in deltas.items()
    ]
    impact.sort(key=lambda x: x["all"], reverse=True)

    if wall_minutes is None:  # juries ran side by side: the longest one is about the batch time
        wall_minutes = max(r.duration_s for r in runs) / 60
    return {
        "source": "engine",
        "juries_simulated": len(runs),
        "parallel_workers": parallel,
        "wall_clock_minutes": round(wall_minutes),
        "deliberation_turns": sum(len(r.turns) for r in runs),
        "juror_agents": sum(len(r.jurors) for r in runs),
        "arguments_scripted": len(runs[0].argument_order) + len(runs[0].arguments_removed),
        "arguments_surfaced_by_jurors": questions,
        "cost_usd_total": round(sum(r.cost_usd for r in runs), 2),
        "outcomes": outcomes,
        "argument_impact": impact,
    }


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--runs", default=str(ROOT / "data/storm_lake/results/runs.jsonl"))
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--parallel", type=int, default=40, help="calls in flight used for the batch")
    p.add_argument("--wall-minutes", type=float, help="batch wall time (default: longest jury)")
    p.add_argument("--findings", help="JSON file with a list of {title, body}")
    a = p.parse_args(argv)

    metrics = build_metrics(a.runs, a.parallel, a.wall_minutes)
    out = Path(a.out)
    old = json.loads(out.read_text()) if out.exists() else {}
    if a.findings:
        metrics["findings"] = json.loads(Path(a.findings).read_text())
    else:
        metrics["findings"] = old.get("findings", [])
    out.write_text(json.dumps(metrics, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {out}: {metrics['juries_simulated']} juries, outcomes "
          + ", ".join(f"{o['id']} {o['pct']}%" for o in metrics["outcomes"])
          + f", ${metrics['cost_usd_total']}, {metrics['wall_clock_minutes']} min")


if __name__ == "__main__":
    main()
