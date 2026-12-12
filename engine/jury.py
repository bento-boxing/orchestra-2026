"""Run one synthetic jury end to end and return its RunRecord (RESULTS_SCHEMA.md v1.1).

Flow (see the schema's "Simulation flow"):

1. Draw: `jury_size` eligible residents (not limited-English), seats 1..N in draw order.
2. Gut reaction to the neutral packet: one call per juror.
3. Trial (facts, evidence, witnesses, legal rules, admitted wildcards): one call per juror.
4. Arguments, in this run's shuffled order: one call per juror per argument, each call
   carrying only the arguments heard so far. All of these are independent, so they are
   issued together.
5. Roles from the leanings after the last argument (`rules.assign_roles`).
6. Deliberation rounds: speakers one after another (each hears the previous), then all
   listeners together. Stops early once the jury is unanimous, else at `max_rounds`.
7. Final verdict from each juror's last verdict and the decision rule.

Everything random comes from `random.Random(options.seed)`, so the same seed with the
fake backend reproduces the same record (apart from `duration_s`). LLM values are kept
raw; `results.mark_invalid` flags out-of-range or contradictory answers. A failed call
never crashes the run: the juror's previous position is carried forward with
`valid: false` and the call's error.

Nothing here writes files; the batch CLI (`engine/run.py`) appends the record.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel

from engine import rules
from engine.case import Case
from engine.llm import Block, LLMBackend, LLMResult, Usage
from engine.persona import Persona, Resident, build_persona, excluded_reason
from engine.prompts import (
    JurorMeasurement,
    JurorStatement,
    SpokenTurn,
    Standing,
    argument_prompt,
    evidence_prompt,
    gut_prompt,
    listener_prompt,
    speaker_prompt,
    system_for,
)
from engine.results import (
    EVIDENCE_TRIGGER,
    GUT_TRIGGER,
    SCHEMA_VERSION,
    JurorRecord,
    Measurement,
    RunRecord,
    SpeakerRule,
    TurnRecord,
    mark_invalid,
)
from engine.settings import DeliberationSettings

PROMPT_VERSION = "v1"

MEASUREMENT_MAX_TOKENS = 400
STATEMENT_MAX_TOKENS = 600
RECENT_TURNS = 8  # how many past turns a deliberating juror sees
NO_TURN_TRIGGER = "none"  # trigger for a deliberation measurement before any turn exists

# Fallback position when a juror's very first call fails.
_DEFAULT_LEANING, _DEFAULT_CONFIDENCE, _DEFAULT_VERDICT = 0, 0, "C"
_SPEAKER_ROLES = (rules.ROLE_SPEAKER_GUILTY, rules.ROLE_SPEAKER_NOT_GUILTY, rules.ROLE_SWING)


@dataclass(frozen=True)
class RunOptions:
    run_id: str
    seed: int
    arguments_removed: tuple[str, ...] = ()
    wildcards: tuple[str, ...] = ()  # admitted wildcard ids, e.g. ("X6",)


@dataclass
class _Juror:
    resident: Resident
    persona: Persona
    seat: int
    record: JurorRecord
    call_errors: dict[int, str] = field(default_factory=dict)  # measurement index -> LLM error

    @property
    def rid(self) -> str:
        return self.resident.resident_id

    @property
    def latest(self) -> Measurement | None:
        ms = self.record.measurements
        return ms[-1] if ms else None


class _Run:
    """State for one jury run: the jurors, turns and token usage."""

    def __init__(
        self,
        case: Case,
        backend: LLMBackend,
        settings: DeliberationSettings,
        options: RunOptions,
    ) -> None:
        self.case = case
        self.backend = backend
        self.settings = settings
        self.options = options
        self.usage = Usage()
        self.jurors: list[_Juror] = []
        self.turns: list[TurnRecord] = []
        self.spoken: list[SpokenTurn] = []
        self.case_ids = case.all_ids()

    # ------------------------------------------------------------------ calls

    def _seed_key(self, juror: _Juror, phase: str, trigger: str, round_: int) -> str:
        return f"{self.options.run_id}:{juror.rid}:{phase}:{trigger}:round{round_}"

    def _system(self, juror: _Juror, *, include_trial: bool) -> list[Block]:
        return system_for(
            self.case,
            juror.persona.text,
            juror.seat,
            include_trial=include_trial,
            wildcards_admitted=self.options.wildcards,
        )

    async def _call(
        self,
        juror: _Juror,
        system: list[Block],
        user: str,
        output_model: type[BaseModel],
        *,
        max_tokens: int,
        seed_key: str,
    ) -> LLMResult:
        try:
            result = await self.backend.structured(
                system, user, output_model, max_tokens=max_tokens, seed_key=seed_key
            )
        except Exception as exc:  # a backend bug must not lose the whole run
            result = LLMResult(output=None, usage=Usage(calls=1, errors=1), error=f"exception: {exc!r}")
        self.usage.add(result.usage)
        return result

    # ------------------------------------------------------------------ recording

    def _clean_refs(self, refs: Sequence[str]) -> list[str]:
        """Keep only case ids and turn ids of this run, first occurrence only."""
        turn_ids = {t.turn_id for t in self.turns}
        out: list[str] = []
        for r in refs:
            if (r in self.case_ids or r in turn_ids) and r not in out:
                out.append(r)
        return out

    def _record(
        self,
        juror: _Juror,
        result: LLMResult,
        *,
        phase: str,
        trigger: str,
        pos: int | None = None,
        round_: int | None = None,
        influenced_by: str | None = None,
    ) -> Measurement:
        """Append one measurement to the juror from a call result (or carry forward on failure)."""
        out = result.output
        if out is None:
            prev = juror.latest
            m = Measurement(
                phase=phase,
                trigger=trigger,
                pos=pos,
                round=round_,
                leaning=prev.leaning if prev else _DEFAULT_LEANING,
                confidence=prev.confidence if prev else _DEFAULT_CONFIDENCE,
                verdict=prev.verdict if prev else _DEFAULT_VERDICT,
                reason=prev.reason if prev else "",
                refs=[],
                valid=False,
                error=result.error or "no output",
            )
            juror.call_errors[len(juror.record.measurements)] = m.error
        else:
            question = getattr(out, "question", None) or None
            q_target = getattr(out, "q_target", None) if question else None
            if q_target is not None and q_target not in self.case_ids:
                q_target = None
            m = Measurement(
                phase=phase,
                trigger=trigger,
                pos=pos,
                round=round_,
                leaning=out.leaning,
                confidence=out.confidence,
                verdict=out.verdict,
                reason=out.reason,
                refs=self._clean_refs(out.refs),
                question=question,
                q_target=q_target,
                influenced_by=influenced_by,
            )
        juror.record.measurements.append(m)
        return m

    # ------------------------------------------------------------------ phases

    async def gut(self) -> None:
        user = gut_prompt()
        results = await asyncio.gather(
            *(
                self._call(
                    j,
                    self._system(j, include_trial=False),
                    user,
                    JurorMeasurement,
                    max_tokens=MEASUREMENT_MAX_TOKENS,
                    seed_key=self._seed_key(j, "gut", GUT_TRIGGER, 0),
                )
                for j in self.jurors
            )
        )
        for j, res in zip(self.jurors, results):
            self._record(j, res, phase="gut", trigger=GUT_TRIGGER)

    async def trial(self) -> None:
        user = evidence_prompt()
        results = await asyncio.gather(
            *(
                self._call(
                    j,
                    self._system(j, include_trial=True),
                    user,
                    JurorMeasurement,
                    max_tokens=MEASUREMENT_MAX_TOKENS,
                    seed_key=self._seed_key(j, "evidence", EVIDENCE_TRIGGER, 0),
                )
                for j in self.jurors
            )
        )
        for j, res in zip(self.jurors, results):
            self._record(j, res, phase="evidence", trigger=EVIDENCE_TRIGGER)

    async def arguments(self, order: Sequence[str]) -> None:
        if not order:
            return
        prompts = [argument_prompt(self.case, order[:k]) for k in range(1, len(order) + 1)]
        systems = {j.rid: self._system(j, include_trial=True) for j in self.jurors}
        calls = [
            self._call(
                j,
                systems[j.rid],
                prompts[k],
                JurorMeasurement,
                max_tokens=MEASUREMENT_MAX_TOKENS,
                seed_key=self._seed_key(j, "argument", arg_id, 0),
            )
            for j in self.jurors
            for k, arg_id in enumerate(order)
        ]
        results = await asyncio.gather(*calls)
        it = iter(results)
        for j in self.jurors:
            for k, arg_id in enumerate(order):
                self._record(j, next(it), phase="argument", trigger=arg_id, pos=k + 1)

    def standings(self) -> list[Standing]:
        out = []
        for j in self.jurors:
            m = j.latest
            if m is not None:
                out.append(Standing(seat=j.seat, verdict=m.verdict, leaning=m.leaning, reason=m.reason))
        return out

    def _last_turn_id(self) -> str:
        return self.turns[-1].turn_id if self.turns else NO_TURN_TRIGGER

    async def deliberation_round(self, round_: int, speakers: Sequence[_Juror], listeners: Sequence[_Juror]) -> None:
        systems = {j.rid: self._system(j, include_trial=True) for j in self.jurors}
        spoke: list[_Juror] = []

        for sp in speakers:
            user = speaker_prompt(round_, self.standings(), self.spoken[-RECENT_TURNS:], sp.seat)
            turn_id = f"t-{len(self.turns) + 1:02d}"
            res = await self._call(
                sp,
                systems[sp.rid],
                user,
                JurorStatement,
                max_tokens=STATEMENT_MAX_TOKENS,
                seed_key=self._seed_key(sp, "deliberation", turn_id, round_),
            )
            if res.output is not None:
                self.turns.append(
                    TurnRecord(
                        turn_id=turn_id,
                        round=round_,
                        speaker_id=sp.rid,
                        text=res.output.text,
                        refs=self._clean_refs(res.output.refs),
                    )
                )
                self.spoken.append(SpokenTurn(turn_id=turn_id, round=round_, seat=sp.seat, text=res.output.text))
                spoke.append(sp)
                self._record(sp, res, phase="deliberation", trigger=turn_id, round_=round_)
            else:
                # No turn recorded; the measurement points at the latest real turn (if any).
                self._record(sp, res, phase="deliberation", trigger=self._last_turn_id(), round_=round_)

        if not listeners:
            return
        speaker_seats = [s.seat for s in spoke]
        by_seat = {s.seat: s.rid for s in spoke}
        trigger = self._last_turn_id()
        standings = self.standings()
        recent = self.spoken[-RECENT_TURNS:]
        results = await asyncio.gather(
            *(
                self._call(
                    j,
                    systems[j.rid],
                    listener_prompt(round_, standings, recent, j.seat, speaker_seats),
                    JurorMeasurement,
                    max_tokens=MEASUREMENT_MAX_TOKENS,
                    seed_key=self._seed_key(j, "deliberation", trigger, round_),
                )
                for j in listeners
            )
        )
        for j, res in zip(listeners, results):
            seat = getattr(res.output, "influenced_by_seat", None) if res.output is not None else None
            influenced_by = by_seat.get(seat) if seat is not None else None
            self._record(
                j, res, phase="deliberation", trigger=trigger, round_=round_, influenced_by=influenced_by
            )

    def latest_verdicts(self) -> list[str]:
        return [j.latest.verdict for j in self.jurors if j.latest is not None]


# ---------------------------------------------------------------------------- setup helpers


def _validate_options(case: Case, options: RunOptions) -> None:
    arg_ids = {a.id for a in case.arguments}
    unknown = sorted(set(options.arguments_removed) - arg_ids)
    if unknown:
        raise ValueError(f"arguments_removed has unknown argument ids: {unknown}")
    wc_ids = {w.id for w in case.wildcards}
    unknown = sorted(set(options.wildcards) - wc_ids)
    if unknown:
        raise ValueError(f"wildcards has unknown wildcard ids: {unknown}")


def draw_jury(residents: Sequence[Resident], size: int, rng: random.Random) -> list[Resident]:
    """`size` eligible residents (no excluded_reason), sampled without replacement, in draw order."""
    eligible = [r for r in residents if excluded_reason(r) is None]
    if len(eligible) < size:
        raise ValueError(f"only {len(eligible)} eligible residents for a jury of {size}")
    return rng.sample(eligible, size)


def argument_order(case: Case, removed: Sequence[str], rng: random.Random) -> list[str]:
    """Case arguments minus `removed`, shuffled with `rng`."""
    gone = set(removed)
    order = [a.id for a in case.arguments if a.id not in gone]
    rng.shuffle(order)
    return order


def _finalize_errors(jurors: Sequence[_Juror]) -> None:
    """After mark_invalid, keep each failed call's error in front of any check errors."""
    for j in jurors:
        for idx, call_error in j.call_errors.items():
            m = j.record.measurements[idx]
            m.valid = False
            if m.error and m.error != call_error and not m.error.startswith(call_error):
                m.error = f"{call_error}; {m.error}"
            else:
                m.error = call_error


# ---------------------------------------------------------------------------- entry point


async def run_jury(
    case: Case,
    residents: Sequence[Resident],
    backend: LLMBackend,
    settings: DeliberationSettings,
    options: RunOptions,
) -> RunRecord:
    """Simulate one jury and return its RunRecord (checked with mark_invalid, not written)."""
    started = time.monotonic()
    _validate_options(case, options)
    rng = random.Random(options.seed)
    run = _Run(case, backend, settings, options)

    # 1. Draw.
    for seat, resident in enumerate(draw_jury(residents, settings.jury_size, rng), start=1):
        persona = build_persona(resident)
        record = JurorRecord(
            resident_id=resident.resident_id,
            seat=seat,
            foreperson=False,
            persuadability=persona.persuadability,
            assertiveness=persona.assertiveness,
            role=rules.ROLE_LISTENER,  # replaced after the argument phase
        )
        run.jurors.append(_Juror(resident=resident, persona=persona, seat=seat, record=record))

    # 2. Argument order.
    order = argument_order(case, options.arguments_removed, rng)

    # 3-5. Gut, trial, arguments.
    await run.gut()
    await run.trial()
    await run.arguments(order)

    # 6. Roles from each juror's latest position.
    positions = {j.rid: (j.latest.leaning, j.latest.confidence) for j in run.jurors}  # type: ignore[union-attr]
    roles = rules.assign_roles(positions, settings, rng)
    for j in run.jurors:
        j.record.role = roles[j.rid]
    speakers = sorted(
        (j for j in run.jurors if j.record.role in _SPEAKER_ROLES),
        key=lambda j: (-j.record.assertiveness, j.seat),
    )
    listeners = [j for j in run.jurors if j.record.role not in _SPEAKER_ROLES]

    # 7. Deliberation.
    rounds_used = 0
    stop_reason: str | None = None
    for round_ in range(1, settings.max_rounds + 1):
        await run.deliberation_round(round_, speakers, listeners)
        rounds_used = round_
        stop_reason = rules.stop_reason_after_round(round_, run.latest_verdicts(), settings)
        if stop_reason is not None:
            break
    assert stop_reason is not None  # max_rounds >= 1 guarantees a reason on the last round

    # 8. Final vote.
    verdict = rules.final_verdict(run.latest_verdicts(), settings.decision_rule, settings.jury_size)

    # 9. Record.
    u = run.usage
    record = RunRecord(
        schema_version=SCHEMA_VERSION,
        run_id=options.run_id,
        seed=options.seed,
        case_id=case.case_id,
        mock=backend.name == "fake",
        jury_size=settings.jury_size,
        decision_rule=settings.decision_rule,
        argument_order=order,
        arguments_removed=list(options.arguments_removed),
        wildcards=list(options.wildcards),
        speaker_rule=SpeakerRule(**settings.speaker_rule()),
        max_rounds=settings.max_rounds,
        rounds_used=rounds_used,
        stop_reason=stop_reason,
        final_verdict=verdict,
        model_juror=backend.model,
        prompt_version=PROMPT_VERSION,
        tokens_in=u.input_tokens + u.cache_read_input_tokens + u.cache_creation_input_tokens,
        tokens_out=u.output_tokens,
        cost_usd=u.cost_usd,
        duration_s=round(time.monotonic() - started, 3),
        jurors=[j.record for j in run.jurors],
        turns=run.turns,
    )
    # RunRecord copies the nested models; re-point the error bookkeeping at the copies.
    for j, rec in zip(run.jurors, record.jurors):
        j.record = rec
    mark_invalid(record)
    _finalize_errors(run.jurors)
    return record


__all__ = ["PROMPT_VERSION", "RunOptions", "run_jury", "draw_jury", "argument_order"]
