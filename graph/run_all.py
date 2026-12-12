"""Build everything from the simulation results: graph files, analysis and viewer.

    uv run python -m graph.run_all [--runs data/storm_lake/results/runs.jsonl]

Same as running graph.build, graph.analyse and graph.viewer in turn. Loading into TuringDB is
not part of this yet; see graph/TURINGDB.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from engine.settings import REPO_ROOT
from graph import analyse, build, viewer
from graph.validate import REAL_RUNS


def run_all(runs: Path, out: Path | None = None) -> Path:
    """Returns the folder everything was written to."""
    report = build.build(runs, out)
    folder = REPO_ROOT / report["folder"]  # an absolute path stays as it is
    kind = "MOCK" if report["mock"] else "real"
    print(f"graph     {report['runs_in_graph']} {kind} juries, {report['nodes']['total']:,} nodes, "
          f"{report['edges']['total']:,} edges")
    if left_out := report["runs_read"] - report["runs_in_graph"]:
        print(f"          {left_out} runs left out as invalid, see {build.REPORT_NAME}")

    panels = analyse.analyse(folder)
    print(f"analysis  {len(panels)} files in {folder / 'outputs'}")
    print(analyse.summary(panels))

    print(f"viewer    {viewer.write_viewer(folder)}  <- open this in a browser")
    return folder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the graph, the analysis and the viewer.")
    parser.add_argument("--runs", type=Path, default=REAL_RUNS)
    parser.add_argument("--out", type=Path, help="default: data/storm_lake/graph, "
                        "or its mock/ subfolder for mock runs")
    args = parser.parse_args(argv)
    if not args.runs.exists():
        parser.error(f"{args.runs} does not exist")
    run_all(args.runs, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
