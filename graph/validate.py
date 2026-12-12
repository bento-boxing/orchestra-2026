"""Check a runs.jsonl file before it goes into the graph.

    uv run python -m graph.validate data/storm_lake/results/runs.jsonl

The contract itself (RESULTS_SCHEMA.md v1.2) is checked by `engine.results`, the same code
the engine uses before writing a run. This module adds what only matters to the graph
(residents, case ids and refs must exist, run ids must be unique) and says which juror and
step each problem belongs to.

  error    breaks the contract or a graph join
  warning  allowed but worth knowing: refs to unknown ids, reasons over the word limit
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from pydantic import ValidationError

from engine.case import Case, load_case
from engine.results import RunRecord, check_run, mark_invalid
from engine.settings import REPO_ROOT

DATA_DIR = REPO_ROOT / "data" / "storm_lake"
CASE_PATH = DATA_DIR / "case" / "night_knock.json"
RESIDENTS_PATH = DATA_DIR / "processed" / "residents.csv"
REAL_RUNS = DATA_DIR / "results" / "runs.jsonl"
MOCK_RUNS = DATA_DIR / "results" / "mock" / "runs.jsonl"

ERROR, WARNING = "error", "warning"
MAX_REASON_WORDS = 25


@dataclass(frozen=True)
class Issue:
    """One problem. `resident_id` and `step` (index in `measurements`) locate it if known."""

    check: str
    message: str
    severity: str = ERROR
    run_id: str | None = None
    resident_id: str | None = None
    step: int | None = None

    def __str__(self) -> str:
        step = None if self.step is None else f"step {self.step}"
        where = " ".join(p for p in (self.run_id, self.resident_id, step) if p)
        return f"{self.severity.upper()} [{self.check}] {where}: {self.message}"


def errors(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == ERROR]


def parse_run(data: object) -> tuple[RunRecord | None, list[Issue]]:
    """The typed record, or None and the reasons it doesn't fit the schema."""
    run_id = data.get("run_id") if isinstance(data, dict) else None
    run_id = run_id if isinstance(run_id, str) else None
    try:
        return RunRecord.model_validate(data), []
    except ValidationError as e:
        return None, [
            Issue("structure", f"{'.'.join(map(str, x['loc']))}: {x['msg']}", run_id=run_id)
            for x in e.errors()
        ]


def check_parsed(
    run: RunRecord, case: Case, known_residents: Collection[str] | None = None
) -> list[Issue]:
    """Problems in a parsed run. Rows already marked `valid: false` are not reported again."""
    issues: list[Issue] = []

    def add(check: str, message: str, severity: str = ERROR,
            rid: str | None = None, step: int | None = None) -> None:
        issues.append(Issue(check, message, severity, run.run_id, rid, step))

    # Row problems: let the engine mark a copy, then see which rows it newly rejected.
    marked = mark_invalid(run.model_copy(deep=True))
    for juror, marked_juror in zip(run.jurors, marked.jurors):
        for step, (m, checked) in enumerate(zip(juror.measurements, marked_juror.measurements)):
            if checked.valid is False and m.valid is not False:
                add("measurement", checked.error or "invalid", rid=juror.resident_id, step=step)
    # Run problems: the rest of check_run, which prefixes row problems with the row's address.
    rows = tuple(f"juror {j.resident_id} measurement " for j in run.jurors)
    for problem in check_run(run):
        if not problem.startswith(rows or ("\0",)):
            add("run", problem)

    # Graph joins.
    if run.case_id != case.case_id:
        add("case_id", f"expected {case.case_id!r}, got {run.case_id!r}")
    case_ids = case.all_ids()
    for name, ids in (("argument_order", run.argument_order),
                      ("arguments_removed", run.arguments_removed), ("wildcards", run.wildcards)):
        if unknown := [i for i in ids if i not in case_ids]:
            add(name, f"unknown ids {unknown}")
    for j in run.jurors:
        if known_residents is not None and j.resident_id not in known_residents:
            add("resident_id", "not in residents.csv", rid=j.resident_id)

    # LLM-written content.
    known = case_ids | {t.turn_id for t in run.turns}
    for t in run.turns:
        if unknown := [r for r in t.refs if r not in known]:
            add("refs", f"{t.turn_id}: unknown ids {unknown}", WARNING)
    n_long = n_rows = 0
    for j in run.jurors:
        for step, m in enumerate(j.measurements):
            refs = [*m.refs, *([m.q_target] if m.q_target is not None else [])]
            if unknown := [r for r in refs if r not in known]:
                add("refs", f"unknown ids {unknown}", WARNING, j.resident_id, step)
            n_rows += 1
            n_long += len(m.reason.split()) > MAX_REASON_WORDS
    if n_long:  # one line per run: this is common and harmless
        add("reason_length", f"{n_long} of {n_rows} reasons exceed {MAX_REASON_WORDS} words", WARNING)
    return issues


def validate_run(
    data: object, case: Case, known_residents: Collection[str] | None = None
) -> list[Issue]:
    """All problems in one run record as read from JSON; no errors means it meets the contract."""
    run, issues = parse_run(data)
    return issues if run is None else check_parsed(run, case, known_residents)


def read_lines(path: str | Path) -> Iterator[object]:
    """Yield each raw JSON record. Unlike `engine.results.read_runs`, one record that breaks
    the schema does not stop the rest of the file from being read."""
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, start=1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as e:
                    raise ValueError(f"{path}:{n}: invalid JSON: {e}") from e


def validate_file(
    path: str | Path, case: Case, known_residents: Collection[str] | None = None
) -> tuple[int, list[Issue]]:
    """(number of runs, issues). Also checks run ids are unique and mock/real are not mixed."""
    records = list(read_lines(path))
    issues = [i for r in records for i in validate_run(r, case, known_residents)]
    dicts = [r for r in records if isinstance(r, dict)]
    ids = Counter(str(r.get("run_id")) for r in dicts)
    issues += [Issue("run_id", f"used by {n} runs", run_id=i) for i, n in ids.items() if n > 1]
    if len({r.get("mock") is True for r in dicts}) > 1:
        issues.append(Issue("mock", "file mixes mock and real runs"))
    return len(records), issues


def load_resident_ids() -> set[str]:
    return set(pd.read_csv(RESIDENTS_PATH, usecols=["resident_id"], dtype=str)["resident_id"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check a runs.jsonl file against RESULTS_SCHEMA.md v1.2.")
    parser.add_argument("runs", type=Path, nargs="?", default=REAL_RUNS)
    parser.add_argument("--max-print", type=int, default=50, help="issues to print (default 50)")
    args = parser.parse_args(argv)

    n, issues = validate_file(args.runs, load_case(CASE_PATH), load_resident_ids())
    for issue in issues[: args.max_print]:
        print(issue)
    if len(issues) > args.max_print:
        print(f"... and {len(issues) - args.max_print} more")
    n_err = len(errors(issues))
    print(f"{n} runs: {n_err} errors, {len(issues) - n_err} warnings")
    return 1 if n_err or n == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
