"""Turn runs.jsonl plus the static data into graph files.

    uv run python -m graph.build [--runs PATH] [--out DIR]

Reads the engine's real runs by default and writes to data/storm_lake/graph/. A graph built
from mock runs goes to data/storm_lake/graph/mock/ instead, so it can't replace the real one.

Writes to the output folder:
  graph.jsonl                             TuringDB `LOAD JSONL` format
  nodes_<Label>.csv, edges_<TYPE>.csv     the same graph for inspection, the pandas fallback
                                          and the viewer
  build_report.json                       counts, skipped rows, validation issues, input hashes

TuringDB is not needed for any of this. Nodes and relationships are listed in GRAPH_TASK.md,
plus one addition from RESULTS_SCHEMA.md: a LEANING relationship (Resident -> Jury) for every
valid measurement, so the graph holds each juror's whole path and not only the attributed shifts.

What is left out, and counted under "skipped" in the report:
  - measurements marked `"valid": false`, or that the engine's own checks reject
  - SHIFTED/PERSUADED when the measurement just before is invalid: the delta would span two
    causes, and crediting it all to the second one would distort the argument ranking
  - whole runs whose structure is broken or whose run_id was already used
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

from engine.case import Case, load_case
from engine.results import JurorRecord, Measurement, RunRecord
from engine.settings import REPO_ROOT
from graph.validate import (
    CASE_PATH,
    DATA_DIR,
    REAL_RUNS,
    RESIDENTS_PATH,
    check_parsed,
    errors,
    parse_run,
    read_lines,
)

DEFAULT_OUT = DATA_DIR / "graph"
MOCK_OUT = DEFAULT_OUT / "mock"
AREAS_PATH = DATA_DIR / "processed" / "areas.csv"
SEGMENTS_PATH = DATA_DIR / "processed" / "segments.csv"
REPORT_NAME = "build_report.json"

NODE_LABELS = (
    "Area", "Segment", "Resident", "Case", "Argument", "Fact", "Evidence", "Witness",
    "Jury", "Question",
)
EDGE_TYPES = (
    "PART_OF", "LIVES_IN", "IN_SEGMENT", "HAS_ARGUMENT", "RELIES_ON", "TRIED", "SEATED_ON",
    "LEANING", "SHIFTED", "PERSUADED", "ASKED", "GAP_IN",
)

SEGMENT_COLUMNS = ("party", "ethnicity", "community", "educ", "age_band", "sex")
RESIDENT_INT = ("age", "year_of_entry_us", "household_size", "personal_income", "household_income")
RESIDENT_BOOL = (
    "born_in_us", "born_in_state", "moved_in_last_year", "works_in_meatpacking",
    "works_in_agriculture", "veteran", "has_disability", "hearing_difficulty",
    "in_group_quarters", "lives_alone", "children_in_household", "homeowner", "lot_10_acres_plus",
)
RESIDENT_STR = (
    "community", "age_band", "sex", "ethnicity", "race_detail", "hispanic_origin", "citizenship",
    "birthplace", "ancestry", "home_language", "english_ability", "educ", "marital_status",
    "employment_status", "class_of_worker", "industry", "occupation",
    # the 13 attitudes
    "party", "ideology", "gun_in_home", "gun_permit_law", "death_penalty", "courts_harshness",
    "police_force_ok", "afraid_at_night", "trust_in_people", "immigration_level",
    "confidence_supreme_court", "religious_attendance", "religion",
)
MAX_ISSUES_IN_REPORT = 50

NodeRef = tuple[str, str]  # (label, natural key)


class Graph:
    """Nodes and relationships with contiguous integer ids, in insertion order."""

    def __init__(self) -> None:
        self.nodes: list[tuple[str, dict[str, Any]]] = []
        self.edges: list[tuple[str, int, int, dict[str, Any]]] = []
        self.ids: dict[NodeRef, int] = {}
        self._types: dict[str, type] = {}

    def _clean(self, props: dict[str, Any]) -> dict[str, Any]:
        """Drop nulls. TuringDB needs one type per property name across the whole graph."""
        props = {k: v for k, v in props.items() if v is not None}
        for name, value in props.items():
            kind = type(value)
            if kind not in (str, int, float, bool):
                raise TypeError(f"property {name!r} is a {kind.__name__}, not a scalar")
            if self._types.setdefault(name, kind) is not kind:
                raise TypeError(f"property {name!r} is both {self._types[name].__name__} "
                                f"and {kind.__name__}; TuringDB allows one type per name")
        return props

    def node(self, label: str, key: str, **props: Any) -> None:
        if (label, key) in self.ids:
            raise ValueError(f"duplicate {label} {key!r}")
        self.ids[label, key] = len(self.nodes)
        self.nodes.append((label, self._clean({"key": key, **props})))

    def edge(self, type_: str, start: NodeRef, end: NodeRef, **props: Any) -> None:
        self.edges.append((type_, self.ids[start], self.ids[end], self._clean(props)))


# --- static data --------------------------------------------------------------

def _read(path: Path) -> list[dict[str, str]]:
    return pd.read_csv(path, dtype=str, keep_default_na=False).to_dict("records")


def add_static(g: Graph, case: Case) -> None:
    """Areas, segments, all residents and the case."""
    areas = _read(AREAS_PATH)
    for a in areas:
        g.node("Area", a["area_id"], name=a["name"], level=a["level"])
    for a in areas:
        if a["parent_id"]:
            g.edge("PART_OF", ("Area", a["area_id"]), ("Area", a["parent_id"]))

    for s in _read(SEGMENTS_PATH):
        g.node("Segment", s["segment_id"], **{c: s[c] or None for c in SEGMENT_COLUMNS})

    for r in _read(RESIDENTS_PATH):
        resident = ("Resident", r["resident_id"])
        props: dict[str, Any] = {c: int(float(r[c])) if r[c] else None for c in RESIDENT_INT}
        props |= {c: r[c] == "True" if r[c] else None for c in RESIDENT_BOOL}
        props |= {c: r[c] or None for c in RESIDENT_STR}
        g.node(*resident, **props)
        g.edge("LIVES_IN", resident, ("Area", r["area_id"]))
        g.edge("IN_SEGMENT", resident, ("Segment", r["segment_id"]))

    g.node("Case", case.case_id, title=case.title)
    for f in case.disputed_facts:
        g.node("Fact", f.id, point=f.point)
    for e in case.evidence:
        g.node("Evidence", e.id, name=e.name)
    for w in case.witnesses:
        g.node("Witness", w.id, name=w.name, side=w.side)
    for a in case.arguments:
        g.node("Argument", a.id, side=a.side, title=a.title, text=a.text)
        g.edge("HAS_ARGUMENT", ("Case", case.case_id), ("Argument", a.id))
        for ref in a.relies_on:
            g.edge("RELIES_ON", ("Argument", a.id), _case_item(g, ref, "Fact", "Evidence", "Witness"))


def _case_item(g: Graph, id_: str | None, *labels: str) -> NodeRef | None:
    """The case node with this id, if it has one of these labels."""
    return next(((label, id_) for label in labels if (label, id_) in g.ids), None)


# --- runs ---------------------------------------------------------------------

def _minus(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else a - b


class RunAdder:
    """Adds validated runs to the graph, counting everything it leaves out."""

    def __init__(self, g: Graph, case: Case):
        self.g, self.case = g, case
        self.residents = {key for label, key in g.ids if label == "Resident"}
        self.skipped: Counter[str] = Counter()
        self.issues: list[str] = []
        self.n_errors = self.n_warnings = 0

    def add(self, data: object) -> bool:
        """Add one run record. False if the whole run had to be skipped."""
        run, issues = parse_run(data)
        if run is not None:
            issues = check_parsed(run, self.case, self.residents)
        n_err = len(errors(issues))
        self.n_errors += n_err
        self.n_warnings += len(issues) - n_err
        self.issues += map(str, issues)
        if run is None:
            self.skipped["runs_broken_structure"] += 1
            return False
        if ("Jury", run.run_id) in self.g.ids:
            self.skipped["runs_duplicate_id"] += 1
            return False
        if run.case_id != self.case.case_id:
            self.skipped["runs_other_case"] += 1
            return False

        self.run, self.run_id, self.jury = run, run.run_id, ("Jury", run.run_id)
        self.bad_rows = {(i.resident_id, i.step) for i in errors(issues) if i.step is not None}
        self.g.node(
            *self.jury, seed=run.seed, final_verdict=run.final_verdict,
            rounds_used=run.rounds_used, max_rounds=run.max_rounds,
            stalemate_rounds=run.stalemate_rounds, stop_reason=run.stop_reason,
            decision_rule=run.decision_rule, mock=run.mock, model_juror=run.model_juror,
            prompt_version=run.prompt_version, cost_usd=run.cost_usd,
            argument_order=";".join(run.argument_order),
        )
        self.g.edge("TRIED", self.jury, ("Case", self.case.case_id))
        for juror in run.jurors:
            if juror.excluded_reason is not None:
                self.skipped["jurors_excused"] += 1
            elif juror.resident_id not in self.residents:
                self.skipped["jurors_unknown_resident"] += 1
            else:
                self.add_juror(juror)
        return True

    def add_juror(self, juror: JurorRecord) -> None:
        rid = juror.resident_id
        # None marks an invalid row, so list index stays equal to step.
        rows = [None if m.valid is False or (rid, s) in self.bad_rows else m
                for s, m in enumerate(juror.measurements)]
        self.skipped["measurements_invalid"] += rows.count(None)
        self.add_seat(juror, rows)
        for step, m in enumerate(rows):
            if m is not None:
                prev = rows[step - 1] if step else None
                self.add_measurement(rid, step, m, _minus(m.leaning, prev and prev.leaning))

    def add_seat(self, juror: JurorRecord, rows: list[Measurement | None]) -> None:
        def leaning(phase: str) -> int | None:
            """Leaning at the last row of a phase; None if that row is invalid or absent."""
            steps = [s for s, m in enumerate(juror.measurements) if m.phase == phase]
            row = rows[steps[-1]] if steps else None
            return None if row is None else row.leaning

        final = next((m for m in reversed(rows) if m is not None), None)
        final_leaning = None if final is None else final.leaning
        gut, evidence = leaning("gut"), leaning("evidence")
        post_argument = leaning("argument") if self.run.argument_order else evidence
        self.g.edge(
            "SEATED_ON", ("Resident", juror.resident_id), self.jury, run_id=self.run_id,
            seat=juror.seat, role=juror.role, foreperson=juror.foreperson,
            persuadability=juror.persuadability, assertiveness=juror.assertiveness,
            gut_leaning=gut, evidence_leaning=evidence, trial_delta=_minus(evidence, gut),
            post_argument_leaning=post_argument, final_leaning=final_leaning,
            final_verdict=None if final is None else final.verdict,
            deliberation_delta=_minus(final_leaning, post_argument),
        )

    def add_measurement(self, rid: str, step: int, m: Measurement, delta: int | None) -> None:
        g, resident = self.g, ("Resident", rid)
        g.edge(
            "LEANING", resident, self.jury, run_id=self.run_id, step=step, phase=m.phase,
            trigger=m.trigger, pos=m.pos, round=m.round, leaning=m.leaning,
            confidence=m.confidence, verdict=m.verdict, delta=delta, reason=m.reason,
            refs=";".join(m.refs) or None,
        )
        if m.phase == "argument":
            if ("Argument", m.trigger) not in g.ids:
                self.skipped["shifted_unknown_argument"] += 1
            elif delta is None:
                self.skipped["shifted_no_delta"] += 1
            else:
                g.edge("SHIFTED", ("Argument", m.trigger), resident, run_id=self.run_id,
                       pos=m.pos, delta=delta, leaning_after=m.leaning, confidence=m.confidence,
                       verdict=m.verdict)
        if m.influenced_by is not None:
            self.add_persuasion(rid, m, delta)
        if m.question:
            self.add_question(rid, step, m)

    def add_persuasion(self, rid: str, m: Measurement, delta: int | None) -> None:
        if delta is None:
            self.skipped["persuaded_no_delta"] += 1
            return
        # A valid row's influencer always has a turn in that round (checked by engine.results).
        turn_id = next(t.turn_id for t in self.run.turns
                       if t.speaker_id == m.influenced_by and t.round == m.round)
        self.g.edge("PERSUADED", ("Resident", m.influenced_by), ("Resident", rid),
                    run_id=self.run_id, round=m.round, delta=delta, turn_id=turn_id)

    def add_question(self, rid: str, step: int, m: Measurement) -> None:
        key = f"{self.run_id}/{rid}/{step}"
        self.g.node("Question", key, text=m.question, phase=m.phase)
        self.g.edge("ASKED", ("Resident", rid), ("Question", key),
                    run_id=self.run_id, phase=m.phase)
        item = _case_item(self.g, m.q_target, "Argument", "Fact", "Evidence")
        if item is None:
            self.skipped["questions_without_gap_target"] += 1
        else:
            self.g.edge("GAP_IN", ("Question", key), item)


# --- output -------------------------------------------------------------------

def sha256(path: Path) -> str:
    """Fingerprint of a text file, the same whether git checked it out with LF or CRLF."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def rel(path: Path) -> str:
    """Repo-relative with forward slashes if possible, so reports match across machines."""
    path = path.resolve()
    return path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else str(path)


def write_jsonl(g: Graph, path: Path) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        def line(obj: dict) -> None:
            f.write(json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n")

        for i, (label, props) in enumerate(g.nodes):
            line({"type": "node", "id": str(i), "labels": [label], "properties": props})
        for i, (type_, start, end, props) in enumerate(g.edges):
            line({"type": "relationship", "id": str(i), "label": type_,
                  "start": {"id": str(start)}, "end": {"id": str(end)}, "properties": props})


def write_csvs(g: Graph, out: Path) -> None:
    """One file per label and type, including empty ones so no stale file survives a rebuild."""
    def write(path: Path, base: list[str], rows: list[dict]) -> None:
        columns = list(dict.fromkeys([*base, *(k for r in rows for k in r)]))
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    nodes: dict[str, list[dict]] = {label: [] for label in NODE_LABELS}
    edges: dict[str, list[dict]] = {type_: [] for type_ in EDGE_TYPES}
    for i, (label, props) in enumerate(g.nodes):
        nodes[label].append({"id": i, **props})
    for i, (type_, start, end, props) in enumerate(g.edges):
        edges[type_].append({"id": i, "start_id": start, "end_id": end,
                             "start_key": g.nodes[start][1]["key"],
                             "end_key": g.nodes[end][1]["key"], **props})
    for label, rows in nodes.items():
        write(out / f"nodes_{label}.csv", ["id", "key"], rows)
    for type_, rows in edges.items():
        write(out / f"edges_{type_}.csv", ["id", "start_id", "end_id", "start_key", "end_key"], rows)


def default_out(mock: bool) -> Path:
    return MOCK_OUT if mock else DEFAULT_OUT


def build(runs_path: Path, out: Path | None = None) -> dict:
    """Build the graph files and return the report. `out` defaults by mock or real runs."""
    runs = list(read_lines(runs_path))
    if not runs:
        raise ValueError(f"{runs_path} has no runs")
    mock = {r.get("mock") is True for r in runs if isinstance(r, dict)}
    if len(mock) > 1:
        raise ValueError(f"{runs_path} mixes mock and real runs; keep them in separate files")

    out = out or default_out(mock == {True})
    case = load_case(CASE_PATH)
    g = Graph()
    add_static(g, case)
    adder = RunAdder(g, case)
    used = sum([adder.add(run) for run in runs])

    labels = Counter(label for label, _ in g.nodes)
    types = Counter(type_ for type_, *_ in g.edges)
    report = {
        "mock": mock == {True}, "folder": rel(out),
        "runs_read": len(runs), "runs_in_graph": used,
        "nodes": {"total": len(g.nodes), **{k: labels[k] for k in NODE_LABELS}},
        "edges": {"total": len(g.edges), **{k: types[k] for k in EDGE_TYPES}},
        "skipped": {k: n for k, n in sorted(adder.skipped.items()) if n},
        "validation": {"errors": adder.n_errors, "warnings": adder.n_warnings,
                       "first_issues": adder.issues[:MAX_ISSUES_IN_REPORT]},
        "inputs": {"runs": {"path": rel(runs_path), "sha256": sha256(runs_path)},
                   **{p.stem: {"path": rel(p), "sha256": sha256(p)}
                      for p in (RESIDENTS_PATH, SEGMENTS_PATH, AREAS_PATH, CASE_PATH)}},
    }
    out.mkdir(parents=True, exist_ok=True)
    write_jsonl(g, out / "graph.jsonl")
    write_csvs(g, out)
    (out / REPORT_NAME).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                   encoding="utf-8", newline="\n")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the results graph files.")
    parser.add_argument("--runs", type=Path, default=REAL_RUNS,
                        help="runs.jsonl to read (default: the engine's real runs)")
    parser.add_argument("--out", type=Path, help="default: data/storm_lake/graph, "
                        "or its mock/ subfolder for mock runs")
    args = parser.parse_args(argv)
    if not args.runs.exists():
        parser.error(f"{args.runs} does not exist")

    report = build(args.runs, args.out)
    print(f"{'MOCK' if report['mock'] else 'real'} graph from {report['runs_in_graph']} of "
          f"{report['runs_read']} runs -> {report['folder']}")
    for kind in ("nodes", "edges", "skipped"):
        print(f"{kind:8}" + (", ".join(f"{k} {n:,}" for k, n in report[kind].items()) or "none"))
    v = report["validation"]
    print(f"input    {v['errors']} errors, {v['warnings']} warnings (details in {REPORT_NAME})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
