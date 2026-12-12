"""Make a self-contained HTML page with two views of the results.

  Story    step through one jury: who moved whom, and what was said
  Impact   all juries together, from `graph.analyse` (left out until that has been run)

    uv run python -m graph.viewer [--graph data/storm_lake/graph] [--out PATH]

Run `python -m graph.build`, then `python -m graph.analyse`, first. The story comes from the
graph CSVs, except what speakers said, which is only in runs.jsonl (found through build_report.json). The page works
offline: open it in any browser. It needs neither TuringDB nor a server.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from engine.settings import REPO_ROOT
from graph.build import DEFAULT_OUT, REPORT_NAME, sha256
from graph.validate import read_lines

TEMPLATE = Path(__file__).with_name("viewer_template.html")
DATA_MARK = "/*VIEWER_DATA*/null"
PANELS = ("argument_ranking", "segment_shift", "trial_effect", "verdicts", "persuasion", "gaps",
          "replay")


def _rows(graph: Path, name: str) -> list[dict[str, str]]:
    with open(graph / f"{name}.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _by_run(rows: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    out = defaultdict(list)
    for r in rows:
        out[r["run_id"]].append(r)
    return out


def _int(value: str) -> int | None:
    return int(value) if value else None


def _words(code: str) -> str:
    return code.replace("_", " ")


def _describe(r: dict[str, str]) -> str:
    """One line about a synthetic juror."""
    job = r["occupation"].split("-", 1)[-1] or _words(r["employment_status"])
    place = "rural" if r["community"] == "rural" else "town"
    return f"{r['age']}, {r['sex']}, {place}, {r['party']}, {job}"


def load_turns(report: dict) -> dict[str, dict[str, dict]]:
    """run_id -> turn_id -> turn, from the runs file this graph was built from."""
    source = report["inputs"]["runs"]
    path = REPO_ROOT / source["path"]  # an absolute path stays as it is
    if not path.exists() or sha256(path) != source["sha256"]:
        raise ValueError(f"{path} has changed or moved since the graph was built; "
                         "run `python -m graph.build` again")
    return {
        run["run_id"]: {t["turn_id"]: {"round": t["round"], "speaker": t["speaker_id"],
                                       "text": t["text"]} for t in run["turns"]}
        for run in read_lines(path) if isinstance(run, dict) and "turns" in run and "run_id" in run
    }


def load_impact(graph: Path, report: dict) -> dict | None:
    """The analysis outputs, or None if they are missing or describe other runs."""
    paths = {name: graph / "outputs" / f"{name}.json" for name in PANELS}
    if not all(p.exists() for p in paths.values()):
        return None
    panels = {name: json.loads(p.read_text(encoding="utf-8")) for name, p in paths.items()}
    wanted = report["inputs"]["runs"]["sha256"]
    return panels if all(p["runs"]["sha256"] == wanted for p in panels.values()) else None


def viewer_data(graph: Path) -> dict:
    """Everything the page needs, as plain JSON."""
    report = json.loads((graph / REPORT_NAME).read_text(encoding="utf-8"))
    turns = load_turns(report)
    residents = {r["key"]: r for r in _rows(graph, "nodes_Resident")}
    seats, leanings, shifted, persuaded = (
        _by_run(_rows(graph, f"edges_{t}")) for t in ("SEATED_ON", "LEANING", "SHIFTED", "PERSUADED"))

    runs = []
    for jury in sorted(_rows(graph, "nodes_Jury"), key=lambda j: j["key"]):
        run_id = jury["key"]
        order = [a for a in jury["argument_order"].split(";") if a]
        rounds = int(jury["rounds_used"])
        steps = [{"kind": "gut"}, {"kind": "trial"},
                 *({"kind": "argument", "id": a} for a in order),
                 *({"kind": "round", "round": n} for n in range(1, rounds + 1))]
        first_round = 1 + len(order)

        jurors = {
            s["start_key"]: {
                "id": s["start_key"], "seat": int(s["seat"]),
                "persuadability": int(s["persuadability"]),
                "assertiveness": int(s["assertiveness"]),
                "who": _describe(residents[s["start_key"]]),
                "rows": [None] * len(steps),
            } for s in seats[run_id]
        }
        for m in leanings[run_id]:
            row = {"l": int(m["leaning"]), "d": _int(m["delta"]), "c": int(m["confidence"]),
                   "v": m["verdict"], "r": m["reason"]}
            jurors[m["start_key"]]["rows"][int(m["step"])] = row
        # [step, source, juror, delta, turn id]; the source is an argument or a juror.
        arrows = [[1 + int(e["pos"]), e["start_key"], e["end_key"], int(e["delta"]), None]
                  for e in shifted[run_id]]
        arrows += [[first_round + int(e["round"]), e["start_key"], e["end_key"], int(e["delta"]),
                    e["turn_id"]] for e in persuaded[run_id]]
        runs.append({
            "id": run_id, "verdict": jury["final_verdict"], "stop": jury["stop_reason"],
            "rounds": rounds, "maxRounds": int(jury["max_rounds"]), "steps": steps,
            "jurors": sorted(jurors.values(), key=lambda j: j["seat"]),
            "arrows": arrows, "turns": turns.get(run_id, {}),
        })

    return {
        "mock": report["mock"],
        "caseTitle": _rows(graph, "nodes_Case")[0]["title"],
        "arguments": {a["key"]: {"side": a["side"], "title": a["title"], "text": a["text"]}
                      for a in _rows(graph, "nodes_Argument")},
        "runs": runs,
        "impact": load_impact(graph, report),
    }


def render(data: dict) -> str:
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(DATA_MARK) != 1:
        raise ValueError(f"{TEMPLATE} must contain {DATA_MARK} once")
    # Escaping "<" keeps juror-written text from closing the script tag.
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return template.replace(DATA_MARK, text)


def write_viewer(graph: Path, out: Path | None = None) -> Path:
    out = out or graph / "viewer.html"
    out.write_text(render(viewer_data(graph)), encoding="utf-8", newline="\n")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make the HTML viewer (story and impact views).")
    parser.add_argument("--graph", type=Path, default=DEFAULT_OUT, help="folder from graph.build")
    parser.add_argument("--out", type=Path, help="default: viewer.html in the graph folder")
    args = parser.parse_args(argv)
    if not (args.graph / REPORT_NAME).exists():
        parser.error(f"no graph in {args.graph}; run `python -m graph.build` first")
    print(f"wrote {write_viewer(args.graph, args.out)}")
    report = json.loads((args.graph / REPORT_NAME).read_text(encoding="utf-8"))
    if load_impact(args.graph, report) is None:
        print("no Impact view: run `python -m graph.analyse` on this graph, then this again")
    return 0


if __name__ == "__main__":
    sys.exit(main())
