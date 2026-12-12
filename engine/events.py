"""Live events from a running jury (`run_jury(..., on_event=callback)`).

Small typed records the engine emits as soon as each thing happens, so a terminal view
(`engine/live.py`, `python -m engine.run --live`) or a dashboard can follow a jury while
it runs. They are a view of the run, not the results: the RunRecord in runs.jsonl stays
the source of truth, and these events are NOT part of RESULTS_SCHEMA.md (their fields
may change without a schema version bump).

Order within one run:

    JuryDrawn
    PhaseStarted(gut)       + 12 MeasurementTaken(gut)
    PhaseStarted(evidence)  + 12 MeasurementTaken(evidence)
    PhaseStarted(argument, pos k) once per argument, when the first juror reaches it,
                            then MeasurementTaken(argument) as each juror's call returns
                            (jurors run in parallel, so arguments overlap between jurors)
    per round: RoundStarted, then per speaker MeasurementTaken(role speaker) followed by
               SpeakerStatement (if the call worked), then the listeners'
               MeasurementTaken(role listener), then RoundEnded, then (once per run at
               most, when the jury is deadlocked) JudgeInstruction
    RunStopped

Every measurement in the final RunRecord has exactly one MeasurementTaken event with
the same values (verdict, leaning, confidence, reason, trigger, ...). `valid` / `error`
here only say whether the LLM call failed; range and consistency checks
(`results.mark_invalid`) run after the jury finishes, so the record may flag more.

A callback that raises never breaks or changes a run: the error is logged once per run
and later events are still delivered. A callback may be async (return an awaitable): it
is scheduled on the running loop and awaited before `run_jury` returns.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any, ClassVar, Union

from engine.persona import NOT_IN_LABOR_FORCE, RETIREMENT_AGE, UNEMPLOYED, Resident, occupation_phrase
from pipeline.config import current as current_venue

log = logging.getLogger(__name__)

VERDICT_CODES = ("A", "B", "C")


@dataclass(frozen=True)
class _Event:
    kind: ClassVar[str] = ""
    run_id: str

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON-ready dict with the event `kind` first."""
        return {"kind": self.kind, **asdict(self)}


@dataclass(frozen=True)
class SeatInfo:
    seat: int
    resident_id: str
    description: str  # short, e.g. "54M, white, farmer, rural"
    persuadability: int
    assertiveness: int


@dataclass(frozen=True)
class JuryDrawn(_Event):
    kind: ClassVar[str] = "jury_drawn"
    seats: tuple[SeatInfo, ...]
    argument_order: tuple[str, ...]


@dataclass(frozen=True)
class PhaseStarted(_Event):
    """gut / evidence (once each); argument (once per argument, when the first juror reaches it)."""

    kind: ClassVar[str] = "phase_started"
    phase: str
    trigger: str  # "packet", "trial" or the argument id
    pos: int | None = None  # argument only: 1-based position in argument_order
    of: int | None = None  # argument only: number of arguments
    title: str | None = None  # argument only
    side: str | None = None  # argument only: "prosecution" / "defense"


@dataclass(frozen=True)
class MeasurementTaken(_Event):
    kind: ClassVar[str] = "measurement"
    seat: int
    resident_id: str
    phase: str
    trigger: str
    pos: int | None
    round: int | None
    role: str | None  # deliberation only: "speaker" / "listener"
    verdict: str
    leaning: int
    confidence: int
    reason: str
    prev_verdict: str | None  # None for the juror's first measurement
    prev_leaning: int | None
    leaning_delta: int | None  # leaning - prev_leaning
    verdict_changed: bool
    influenced_by: str | None = None  # resident id (listeners only)
    influenced_by_seat: int | None = None
    question: str | None = None
    valid: bool = True  # False when the LLM call failed (position carried forward)
    error: str | None = None


@dataclass(frozen=True)
class RoundStarted(_Event):
    kind: ClassVar[str] = "round_started"
    round: int
    speakers: tuple[int, ...]  # seats, in speaking order (swing speakers included)
    swing: tuple[int, ...]  # the subset picked as swing speakers


@dataclass(frozen=True)
class SpeakerStatement(_Event):
    kind: ClassVar[str] = "statement"
    round: int
    turn_id: str
    seat: int
    resident_id: str
    text: str
    verdict: str  # position after speaking
    leaning: int
    confidence: int
    prev_verdict: str | None
    leaning_delta: int | None


@dataclass(frozen=True)
class RoundEnded(_Event):
    kind: ClassVar[str] = "round_ended"
    round: int
    tally: dict[str, int]  # {"A": n, "B": n, "C": n} from each juror's latest verdict
    verdict_changes: int  # jurors whose verdict differs from the end of the previous round


@dataclass(frozen=True)
class JudgeInstruction(_Event):
    """The judge's verdict-urging instruction after `after_round`; deliberation goes on."""

    kind: ClassVar[str] = "judge_instruction"
    after_round: int
    tally: dict[str, int]  # standings when the instruction was given


@dataclass(frozen=True)
class RunStopped(_Event):
    kind: ClassVar[str] = "stopped"
    stop_reason: str
    rounds_used: int
    final_verdict: str
    tally: dict[str, int]


JuryEvent = Union[
    JuryDrawn, PhaseStarted, MeasurementTaken, RoundStarted, SpeakerStatement, RoundEnded, JudgeInstruction, RunStopped
]
EventCallback = Callable[[JuryEvent], Union[None, Awaitable[None]]]


def tally(verdicts: Sequence[str]) -> dict[str, int]:
    """Counts of A/B/C (always all three keys; anything else counted under its own key)."""
    out = {v: 0 for v in VERDICT_CODES}
    for v in verdicts:
        out[v] = out.get(v, 0) + 1
    return out


# ---------------------------------------------------------------------------- descriptions

_ETHNICITY = {"white_nh": "white", "hispanic": "Hispanic", "black_nh": "Black", "asian_nh": "Asian"}


def _short_job(r: Resident) -> str:
    if r.employment_status == UNEMPLOYED:
        return "unemployed"
    if r.employment_status == NOT_IN_LABOR_FORCE:
        return "retired" if r.age >= RETIREMENT_AGE else "not working"
    if r.employment_status.startswith("Armed forces"):
        return "military"
    job = occupation_phrase(r.occupation).split(" ", 1)[-1]  # drop the article
    listed = ", " in job
    job = job.split(", ")[0]  # "farmer, rancher, or ..." -> "farmer"
    first = job.split(" or ")[0]
    # "pharmacy aide or ..." -> "pharmacy aide"; "laborer or freight, stock, ..." -> "laborer";
    # but "dental or ophthalmic technician" stays whole ("dental" alone is not a job).
    if " " in first or listed:
        job = first
    job = job or "employed"
    if len(job) > 32:
        job = job[:31].rstrip() + "…"
    label = current_venue().key_industry.label
    if r.works_in_meatpacking and label:  # the venue's key industry (config [economy])
        job += f" ({label})"
    return job


def describe_resident(r: Resident) -> str:
    """'54M, white, farmer, rural': age+sex, ethnicity, job, town (venue config) or rural."""
    sex = {"female": "F", "male": "M"}.get(r.sex, "")
    eth = _ETHNICITY.get(r.ethnicity, "other")
    venue = current_venue()
    place = venue.town if r.area_id == venue.town_area_id else "rural"
    return f"{r.age}{sex}, {eth}, {_short_job(r)}, {place}"


# ---------------------------------------------------------------------------- emitter


class Emitter:
    """Delivers events to one callback without ever letting it break the run."""

    def __init__(self, callback: EventCallback, run_id: str) -> None:
        self.callback = callback
        self.run_id = run_id
        self._logged = False
        self._pending: list[asyncio.Future[Any]] = []

    def _failed(self, exc: BaseException) -> None:
        if not self._logged:
            self._logged = True
            log.warning(
                "on_event callback raised for run %s (logged once; the run continues): %r",
                self.run_id,
                exc,
                exc_info=exc,
            )

    def emit(self, event: JuryEvent) -> None:
        try:
            result = self.callback(event)
            if inspect.isawaitable(result):
                self._pending.append(asyncio.ensure_future(result))
        except Exception as exc:
            self._failed(exc)

    async def drain(self) -> None:
        """Await any async callbacks still running (their errors are logged, not raised)."""
        while self._pending:
            pending, self._pending = self._pending, []
            for res in await asyncio.gather(*pending, return_exceptions=True):
                if isinstance(res, Exception):
                    self._failed(res)


__all__ = [
    "JuryEvent",
    "EventCallback",
    "SeatInfo",
    "JuryDrawn",
    "PhaseStarted",
    "MeasurementTaken",
    "RoundStarted",
    "SpeakerStatement",
    "RoundEnded",
    "JudgeInstruction",
    "RunStopped",
    "Emitter",
    "tally",
    "describe_resident",
]
