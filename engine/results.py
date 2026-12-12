"""Typed, validated results records (RESULTS_SCHEMA.md v1.3; v1.2 files still read).

One line of `runs.jsonl` = one finished jury run = one `RunRecord`.

The models accept any int for LLM-reported values (`leaning`, `confidence`) and any
string for `verdict`, so one bad LLM answer never crashes a run. Problems are found by
`check_run` and recorded on the row by `mark_invalid` (`"valid": false` + `"error"`),
as the schema asks: keep the row, report a quality rate.

Typical engine use before writing a run:

    problems = check_run(run)      # everything, for the log
    mark_invalid(run)              # flag bad measurements in place
    append_run(path, run)
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from engine.rules import (
    GIVE_INSTRUCTION,
    ROLE_SPEAKER_GUILTY,
    ROLE_SPEAKER_NOT_GUILTY,
    ROLE_SWING,
    STOP,
    STOP_MAX_ROUNDS,
    STOP_STALEMATE,
    STOP_UNANIMOUS,
    VERDICT_CODES,
    RoundVerdicts,
    deliberation_step,
    final_verdict,
    is_stalemate,
    is_unanimous,
    parse_rule,
)
from engine.settings import DeliberationSettings

SCHEMA_VERSION = "1.3"
# Versions read_runs and check_run accept. 1.3 only adds optional run-level fields
# (the judge's instruction), so a 1.2 record is a valid 1.3 record without them.
SCHEMA_VERSIONS = ("1.2", SCHEMA_VERSION)

PHASES = ("gut", "evidence", "argument", "deliberation")
SPEAKER_ROLES = (ROLE_SPEAKER_GUILTY, ROLE_SPEAKER_NOT_GUILTY, ROLE_SWING)
GUT_TRIGGER = "packet"
EVIDENCE_TRIGGER = "trial"

LEANING_MIN, LEANING_MAX = -100, 100
CONFIDENCE_MIN, CONFIDENCE_MAX = 0, 100
# "verdict should agree with leaning: flag +80 with C" (and, symmetrically, -80 with A).
CONTRADICTION_LEANING = 80

Phase = Literal["gut", "evidence", "argument", "deliberation"]
Role = Literal["speaker_guilty", "speaker_not_guilty", "swing", "listener"]
StopReason = Literal["unanimous", "stalemate", "max_rounds"]
FinalVerdict = Literal["A", "B", "C", "hung"]


class _Record(BaseModel):
    # Unknown keys are a contract break (usually a typo), so reject them.
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Measurement(_Record):
    """One juror reading after one step. LLM-reported fields are deliberately unconstrained."""

    phase: Phase
    trigger: str
    pos: int | None = None  # argument only, 1-based position in argument_order
    round: int | None = None  # deliberation only
    leaning: int
    confidence: int
    verdict: str
    reason: str
    refs: list[str] = Field(default_factory=list)
    question: str | None = None
    q_target: str | None = None
    influenced_by: str | None = None
    valid: bool | None = None  # only written when a check failed
    error: str | None = None


class JurorRecord(_Record):
    """One seat. `role` is what the juror did in deliberation round 1 (speakers rotate,
    so later rounds are read from `turns`)."""

    resident_id: str
    seat: int
    foreperson: bool
    persuadability: int
    assertiveness: int
    role: Role
    excluded_reason: str | None = None
    measurements: list[Measurement] = Field(default_factory=list)


class TurnRecord(_Record):
    turn_id: str
    round: int
    speaker_id: str
    text: str
    refs: list[str] = Field(default_factory=list)


class SpeakerRule(_Record):
    threshold: int
    per_side: int
    swing: int
    rotate: bool


class RunRecord(_Record):
    schema_version: str = SCHEMA_VERSION
    run_id: str
    seed: int
    case_id: str
    mock: bool
    jury_size: int
    decision_rule: str
    argument_order: list[str]
    arguments_removed: list[str] = Field(default_factory=list)
    wildcards: list[str] = Field(default_factory=list)
    speaker_rule: SpeakerRule
    max_rounds: int
    stalemate_rounds: int
    # 1.3: the judge's verdict-urging instruction. `judge_instruction` = enabled for this
    # run (written only when true); the other two only when it is enabled / was given.
    judge_instruction: bool = False
    instruction_by_round: int | None = None
    judge_instruction_round: int | None = None
    rounds_used: int
    stop_reason: StopReason
    final_verdict: FinalVerdict
    model_juror: str
    prompt_version: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    duration_s: float = 0.0
    jurors: list[JurorRecord]
    turns: list[TurnRecord] = Field(default_factory=list)

    def to_json_line(self) -> str:
        """Compact one-line JSON. Unset optional keys are omitted, never written as null.

        No required field is nullable, so `exclude_none` can only drop optional keys.
        Empty lists (e.g. `refs: []`) are kept. `judge_instruction` is written only when
        true, so a run without the instruction has exactly the 1.2 keys.
        """
        exclude = None if self.judge_instruction else {"judge_instruction"}
        return self.model_dump_json(exclude_none=True, exclude=exclude)

    @classmethod
    def from_json_line(cls, line: str) -> RunRecord:
        return cls.model_validate_json(line)


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def check_measurement(m: Measurement) -> list[str]:
    """Problems with one measurement on its own (ranges, codes, phase-only fields)."""
    problems: list[str] = []
    if not LEANING_MIN <= m.leaning <= LEANING_MAX:
        problems.append(f"leaning {m.leaning} out of range {LEANING_MIN}..{LEANING_MAX}")
    if not CONFIDENCE_MIN <= m.confidence <= CONFIDENCE_MAX:
        problems.append(f"confidence {m.confidence} out of range {CONFIDENCE_MIN}..{CONFIDENCE_MAX}")
    if m.verdict not in VERDICT_CODES:
        problems.append(f"verdict {m.verdict!r} not one of A/B/C")
    elif m.leaning >= CONTRADICTION_LEANING and m.verdict == "C":
        problems.append(f"verdict C contradicts leaning {m.leaning}")
    elif m.leaning <= -CONTRADICTION_LEANING and m.verdict == "A":
        problems.append(f"verdict A contradicts leaning {m.leaning}")

    if m.phase == "argument":
        if m.pos is None:
            problems.append("argument measurement has no pos")
    elif m.pos is not None:
        problems.append(f"pos set on a {m.phase} measurement")
    if m.phase == "deliberation":
        if m.round is None:
            problems.append("deliberation measurement has no round")
    elif m.round is not None:
        problems.append(f"round set on a {m.phase} measurement")
    if m.influenced_by is not None and m.phase != "deliberation":
        problems.append(f"influenced_by set on a {m.phase} measurement")
    if m.q_target is not None and m.question is None:
        problems.append("q_target set without question")
    if m.phase == "gut" and m.trigger != GUT_TRIGGER:
        problems.append(f"gut trigger {m.trigger!r}, expected {GUT_TRIGGER!r}")
    if m.phase == "evidence" and m.trigger != EVIDENCE_TRIGGER:
        problems.append(f"evidence trigger {m.trigger!r}, expected {EVIDENCE_TRIGGER!r}")
    return problems


def _is_seated(juror: JurorRecord) -> bool:
    return juror.excluded_reason is None


def last_verdicts(run: RunRecord) -> list[str]:
    """Each seated juror's last verdict (their final vote), in jurors[] order."""
    return [j.measurements[-1].verdict for j in run.jurors if _is_seated(j) and j.measurements]


def verdict_history(run: RunRecord) -> list[dict[str, str | None]]:
    """Each seated juror's verdict after every round, rounds 0..rounds_used.

    Round 0 is the juror's last measurement before deliberation; round r is their last
    deliberation measurement with round <= r (carried forward if they have none in r).
    None if the juror has no measurement yet. This is what stalemate is judged on.
    """
    seated = [j for j in run.jurors if _is_seated(j)]
    history: list[dict[str, str | None]] = []
    for r in range(max(run.rounds_used, 0) + 1):
        row: dict[str, str | None] = {}
        for j in seated:
            v: str | None = None
            for m in j.measurements:
                if m.phase != "deliberation" or (m.round is not None and m.round <= r):
                    v = m.verdict
            row[j.resident_id] = v
        history.append(row)
    return history


def _measurement_problems(run: RunRecord) -> dict[tuple[int, int], list[str]]:
    """Problems keyed by (juror index, measurement index): these get valid=false."""
    found: dict[tuple[int, int], list[str]] = defaultdict(list)
    spoke_in_round: dict[int, set[str]] = defaultdict(set)
    for t in run.turns:
        spoke_in_round[t.round].add(t.speaker_id)
    turn_ids = {t.turn_id for t in run.turns}
    arg_pos = {arg: i + 1 for i, arg in enumerate(run.argument_order)}
    phase_rank = {p: i for i, p in enumerate(PHASES)}

    for ji, juror in enumerate(run.jurors):
        ms = juror.measurements
        seen_args: set[str] = set()
        for mi, m in enumerate(ms):
            out = found[(ji, mi)]
            out.extend(check_measurement(m))

            # Order: exactly one gut first, exactly one evidence second, then the rest.
            if mi == 0 and m.phase != "gut":
                out.append(f"first measurement is {m.phase}, expected gut")
            elif mi == 1 and m.phase != "evidence":
                out.append(f"second measurement is {m.phase}, expected evidence")
            elif mi >= 2 and m.phase in ("gut", "evidence"):
                out.append(f"extra {m.phase} measurement")
            if mi > 0 and phase_rank[m.phase] < phase_rank[ms[mi - 1].phase]:
                out.append(f"{m.phase} measurement after {ms[mi - 1].phase}")

            if m.phase == "argument":
                if m.trigger not in arg_pos:
                    out.append(f"argument {m.trigger!r} not in argument_order")
                else:
                    if m.trigger in seen_args:
                        out.append(f"duplicate argument measurement for {m.trigger}")
                    seen_args.add(m.trigger)
                    if m.pos is not None and m.pos != arg_pos[m.trigger]:
                        out.append(f"pos {m.pos} but {m.trigger} is at position {arg_pos[m.trigger]}")

            if m.phase == "deliberation":
                if m.trigger not in turn_ids:
                    out.append(f"trigger {m.trigger!r} is not a turn_id in this run")
                if m.round is not None and not 1 <= m.round <= run.rounds_used:
                    out.append(f"round {m.round} outside 1..rounds_used ({run.rounds_used})")

            if m.influenced_by is not None:
                if m.influenced_by == juror.resident_id:
                    out.append("influenced_by is the juror themself")
                elif m.influenced_by not in spoke_in_round.get(m.round, set()):
                    out.append(f"influenced_by {m.influenced_by!r} has no turn in round {m.round}")
    return {k: v for k, v in found.items() if v}


def _run_problems(run: RunRecord) -> list[str]:
    """Problems that belong to the run, not to a single measurement."""
    problems: list[str] = []
    if run.schema_version not in SCHEMA_VERSIONS:
        problems.append(f"schema_version {run.schema_version!r}, expected one of {SCHEMA_VERSIONS}")
    elif run.schema_version != SCHEMA_VERSION and (
        run.judge_instruction or run.instruction_by_round is not None or run.judge_instruction_round is not None
    ):
        problems.append(f"judge's instruction fields need schema_version {SCHEMA_VERSION!r}")

    rule_ok = True
    try:
        parse_rule(run.decision_rule, run.jury_size)
    except ValueError as exc:
        rule_ok = False
        problems.append(f"decision_rule: {exc}")

    seated = [j for j in run.jurors if _is_seated(j)]
    if len(seated) > run.jury_size:
        problems.append(f"{len(seated)} seated jurors for jury_size {run.jury_size}")
    for label, values in (
        ("resident_id", [j.resident_id for j in run.jurors]),
        ("seat", [j.seat for j in run.jurors]),
    ):
        dupes = sorted({str(v) for v, n in Counter(values).items() if n > 1})
        if dupes:
            problems.append(f"duplicate {label}: {', '.join(dupes)}")
    if sum(j.foreperson for j in seated) > 1:
        problems.append("more than one foreperson")

    dupes = sorted(a for a, n in Counter(run.argument_order).items() if n > 1)
    if dupes:
        problems.append(f"argument_order repeats {', '.join(dupes)}")
    removed_but_heard = sorted(set(run.argument_order) & set(run.arguments_removed))
    if removed_but_heard:
        problems.append(f"arguments both removed and heard: {', '.join(removed_but_heard)}")

    # Per-juror structure that has no single measurement to flag.
    for j in seated:
        if len(j.measurements) < 2:
            problems.append(f"juror {j.resident_id}: {len(j.measurements)} measurements, need gut + evidence")
        heard = Counter(m.trigger for m in j.measurements if m.phase == "argument")
        missing = [a for a in run.argument_order if heard[a] == 0]
        if missing:
            problems.append(f"juror {j.resident_id}: no argument measurement for {', '.join(missing)}")

    # Deliberation length and stopping.
    if run.rounds_used < 0:
        problems.append(f"rounds_used {run.rounds_used} is negative")
    if run.rounds_used > run.max_rounds:
        problems.append(f"rounds_used {run.rounds_used} > max_rounds {run.max_rounds}")
    if run.stop_reason == STOP_MAX_ROUNDS and run.rounds_used != run.max_rounds:
        problems.append(f"stop_reason max_rounds but rounds_used {run.rounds_used} != max_rounds {run.max_rounds}")

    # Stalemate: no juror's verdict changed for the last `stalemate_rounds` rounds
    # (round 0 = before deliberation). Priority: unanimous > stalemate > max_rounds.
    # With the judge's instruction the whole stop sequence is replayed instead.
    k = run.stalemate_rounds
    if k < 0:
        problems.append(f"stalemate_rounds {k} is negative")
    elif run.judge_instruction:
        problems.extend(_instruction_problems(run))
    elif run.rounds_used >= 0:
        history = verdict_history(run)
        stalled = [r for r in range(1, run.rounds_used + 1) if is_stalemate(r, history, k)]
        if run.stop_reason == STOP_STALEMATE and run.rounds_used not in stalled:
            problems.append(
                f"stop_reason stalemate but verdicts did not stay unchanged for the last {k} "
                f"round(s) up to round {run.rounds_used} (stalemate_rounds {k})"
            )
        if stalled and stalled[0] < run.rounds_used:
            problems.append(
                f"stalemate after round {stalled[0]} (stalemate_rounds {k}) but deliberation "
                f"went on to round {run.rounds_used}"
            )
        if run.stop_reason == STOP_MAX_ROUNDS and run.rounds_used in stalled:
            problems.append(f"stop_reason max_rounds but stalemate also held after round {run.rounds_used}")

    if not run.judge_instruction:
        for name, value in (
            ("instruction_by_round", run.instruction_by_round),
            ("judge_instruction_round", run.judge_instruction_round),
        ):
            if value is not None:
                problems.append(f"{name} set but judge_instruction is false")

    votes = last_verdicts(run)
    if run.stop_reason == STOP_UNANIMOUS and not is_unanimous(votes):
        problems.append(f"stop_reason unanimous but last verdicts are split: {dict(Counter(votes))}")

    # Final verdict: code applies the decision rule to each juror's last verdict.
    if rule_ok:
        try:
            expected = final_verdict(votes, run.decision_rule, run.jury_size)
        except ValueError as exc:
            problems.append(f"cannot compute final_verdict: {exc}")
        else:
            if run.final_verdict != expected:
                problems.append(
                    f"final_verdict {run.final_verdict!r} but {run.decision_rule} on last verdicts gives {expected!r}"
                )

    # Turns.
    dupes = sorted(t for t, n in Counter(t.turn_id for t in run.turns).items() if n > 1)
    if dupes:
        problems.append(f"duplicate turn_id: {', '.join(dupes)}")
    # Speakers rotate, so a juror's `role` (round 1) says nothing about later turns.
    seated_ids = {j.resident_id for j in seated}
    for t in run.turns:
        if t.speaker_id not in seated_ids:
            problems.append(f"turn {t.turn_id}: speaker_id {t.speaker_id!r} is not a seated juror")
        if not 1 <= t.round <= run.rounds_used:
            problems.append(f"turn {t.turn_id}: round {t.round} outside 1..rounds_used ({run.rounds_used})")
    return problems


def _replay(
    history: list[RoundVerdicts], settings: DeliberationSettings, rounds_used: int
) -> tuple[int | None, int | None, str | None]:
    """`rules.deliberation_step` over recorded verdicts: (instruction round, stop round,
    stop reason); stop round and reason are None if the rules don't stop by `rounds_used`."""
    instruction: int | None = None
    for r in range(1, rounds_used + 1):
        step = deliberation_step(r, history, settings, instruction)
        if step.action == STOP:
            return instruction, r, step.stop_reason
        if step.action == GIVE_INSTRUCTION:
            instruction = r
    return instruction, None, None


def _instruction_problems(run: RunRecord) -> list[str]:
    """Judge's instruction fields, and the stop sequence replayed with them (1.3).

    The instruction must be justified (a stalemate, or no verdict by
    `instruction_by_round`), given at the first round it was due, at most once, and
    the run must stop exactly where `rules.deliberation_step` stops it (stalemate
    counted from the instruction). `stop_when_unanimous` is not recorded, so a run
    that matches the rules with it on or off is accepted.
    """
    jir, ibr = run.judge_instruction_round, run.instruction_by_round
    if ibr is None:
        return ["judge_instruction is true but instruction_by_round is missing"]
    if jir is not None and not 1 <= jir < run.rounds_used:
        return [f"judge_instruction_round {jir} outside 1..rounds_used-1 ({run.rounds_used - 1})"]
    if run.rounds_used < 1:
        return []
    try:
        variants = [
            DeliberationSettings(
                jury_size=run.jury_size,
                decision_rule=run.decision_rule,
                max_rounds=run.max_rounds,
                stalemate_rounds=run.stalemate_rounds,
                stop_when_unanimous=unanimous_stops,
                judge_instruction=True,
                instruction_by_round=ibr,
            )
            for unanimous_stops in (True, False)
        ]
    except ValueError as exc:
        return [f"cannot check the judge's instruction: {exc}"]
    history = verdict_history(run)
    replays = [_replay(history, s, run.rounds_used) for s in variants]
    if (jir, run.rounds_used, run.stop_reason) in replays:
        return []

    problems: list[str] = []
    want_jir, stop_round, reason = replays[0]
    if want_jir != jir:
        got = f"judge_instruction_round {jir}" if jir is not None else "no judge_instruction_round"
        want = f"after round {want_jir}" if want_jir is not None else "not at all"
        problems.append(f"{got} but the rules give the judge's instruction {want} (instruction_by_round {ibr})")
    if stop_round is None:
        problems.append(
            f"stop_reason {run.stop_reason} after round {run.rounds_used} but the rules keep deliberating"
        )
    elif stop_round < run.rounds_used:
        problems.append(
            f"the rules stop ({reason}) after round {stop_round} but deliberation went on to round {run.rounds_used}"
        )
    elif reason != run.stop_reason:
        problems.append(f"stop_reason {run.stop_reason} but the rules give {reason} after round {run.rounds_used}")
    return problems or [f"stop sequence does not match the rules: expected {replays[0]}"]


def check_run(run: RunRecord) -> list[str]:
    """Every problem in the run as a readable string; [] means OK.

    Run-level problems come first, then measurement-level ones (which `mark_invalid`
    records on the rows). The decision rule and jury size are taken from the run.
    """
    problems = _run_problems(run)
    for (ji, mi), errs in sorted(_measurement_problems(run).items()):
        juror = run.jurors[ji]
        m = juror.measurements[mi]
        where = f"juror {juror.resident_id} measurement {mi} ({m.phase} {m.trigger})"
        problems.extend(f"{where}: {e}" for e in errs)
    return problems


def mark_invalid(run: RunRecord) -> RunRecord:
    """Set valid=False and error on each measurement with a problem; keep the row.

    Mutates `run` in place and returns it. Measurements without problems are left
    untouched. Run-level problems are not recorded here: log `check_run(run)`.
    """
    for (ji, mi), errs in _measurement_problems(run).items():
        m = run.jurors[ji].measurements[mi]
        m.valid = False
        m.error = "; ".join(errs)
    return run


# ---------------------------------------------------------------------------
# File IO
# ---------------------------------------------------------------------------


def append_run(path: str | Path, run: RunRecord) -> None:
    """Append one finished run as one compact UTF-8 line (creates parent dirs).

    The line is written with a single write() to a file opened for append, so lines
    from parallel runs do not interleave.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = run.to_json_line() + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)


def read_runs(path: str | Path) -> list[RunRecord]:
    """Read every run in a JSONL file. Blank lines are skipped.

    Raises ValueError naming the file and line number for bad JSON, a record that does
    not match the models, or a schema_version not in SCHEMA_VERSIONS (1.2 or 1.3).
    """
    path = Path(path)
    runs: list[RunRecord] = []
    with path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
            version = data.get("schema_version") if isinstance(data, dict) else None
            if version not in SCHEMA_VERSIONS:
                raise ValueError(f"{path}:{lineno}: schema_version {version!r}, expected one of {SCHEMA_VERSIONS}")
            try:
                runs.append(RunRecord.model_validate(data))
            except ValidationError as exc:
                raise ValueError(f"{path}:{lineno}: {exc}") from exc
    return runs


# ---------------------------------------------------------------------------
# Derived on read
# ---------------------------------------------------------------------------


def derived_deltas(juror: JurorRecord) -> list[tuple[str, int]]:
    """(trigger, delta) for each measurement after the first; delta = leaning - previous leaning."""
    ms = juror.measurements
    return [(cur.trigger, cur.leaning - prev.leaning) for prev, cur in zip(ms, ms[1:])]


__all__ = [
    "SCHEMA_VERSION",
    "SCHEMA_VERSIONS",
    "Measurement",
    "JurorRecord",
    "TurnRecord",
    "SpeakerRule",
    "RunRecord",
    "check_measurement",
    "check_run",
    "mark_invalid",
    "last_verdicts",
    "verdict_history",
    "append_run",
    "read_runs",
    "derived_deltas",
]
