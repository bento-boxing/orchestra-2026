"""Deterministic jury rules: decision rule, stopping, speaker rotation.

Pure functions only. The LLM never decides any of this (see RESULTS_SCHEMA.md).
"""

from __future__ import annotations

import random
import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping, Sequence, Union

if TYPE_CHECKING:
    from engine.settings import DeliberationSettings

VERDICT_CODES = ("A", "B", "C")
HUNG = "hung"

ROLE_SPEAKER_GUILTY = "speaker_guilty"
ROLE_SPEAKER_NOT_GUILTY = "speaker_not_guilty"
ROLE_SWING = "swing"
ROLE_LISTENER = "listener"

STOP_UNANIMOUS = "unanimous"
STOP_STALEMATE = "stalemate"
STOP_MAX_ROUNDS = "max_rounds"
STOP_REASONS = (STOP_UNANIMOUS, STOP_STALEMATE, STOP_MAX_ROUNDS)

_MAJORITY_RE = re.compile(r"^majority_(\d+)$")


def parse_rule(rule: str, jury_size: int) -> int:
    """Return how many jurors must agree under `rule` ("unanimous" or "majority_N")."""
    if jury_size < 1:
        raise ValueError(f"jury_size must be >= 1, got {jury_size}")
    if rule == "unanimous":
        return jury_size
    match = _MAJORITY_RE.match(rule) if isinstance(rule, str) else None
    if not match:
        raise ValueError(f"unknown decision rule {rule!r}; use 'unanimous' or 'majority_N'")
    required = int(match.group(1))
    if not 1 <= required <= jury_size:
        raise ValueError(f"{rule!r} needs 1..{jury_size} agreeing jurors, got {required}")
    return required


def _check_verdicts(verdicts: Sequence[str]) -> None:
    for v in verdicts:
        if v not in VERDICT_CODES:
            raise ValueError(f"invalid verdict {v!r}; expected one of {VERDICT_CODES}")


def final_verdict(verdicts: Sequence[str], rule: str, jury_size: int) -> str:
    """Return the verdict code shared by at least the required number of jurors, else "hung".

    `verdicts` are each juror's last verdict. Fewer votes than `jury_size` is allowed
    (e.g. an excused juror) but the required count still comes from `jury_size`.
    """
    _check_verdicts(verdicts)
    if len(verdicts) > jury_size:
        raise ValueError(f"{len(verdicts)} verdicts for a jury of {jury_size}")
    required = parse_rule(rule, jury_size)
    winners = [code for code, n in Counter(verdicts).items() if n >= required]
    # Two winners can only happen with a rule of half the jury or less (e.g. 6-6
    # under majority_6); treat that deadlock as hung.
    return winners[0] if len(winners) == 1 else HUNG


def is_unanimous(verdicts: Sequence[str]) -> bool:
    """True if there is at least one verdict and all are identical."""
    return len(verdicts) > 0 and len(set(verdicts)) == 1


# One round's verdicts: a sequence in a fixed juror order, or a mapping juror id -> verdict.
RoundVerdicts = Union[Sequence[str], Mapping[str, str]]


def _as_comparable(verdicts: RoundVerdicts) -> tuple | dict:
    return dict(verdicts) if isinstance(verdicts, Mapping) else tuple(verdicts)


def _values(verdicts: RoundVerdicts) -> list[str]:
    return list(verdicts.values()) if isinstance(verdicts, Mapping) else list(verdicts)


def _check_history(round_: int, verdict_history: Sequence[RoundVerdicts]) -> None:
    if round_ < 0 or len(verdict_history) < round_ + 1:
        raise ValueError(
            f"verdict_history has {len(verdict_history)} entries, need rounds 0..{round_}"
        )


def is_stalemate(round_: int, verdict_history: Sequence[RoundVerdicts], stalemate_rounds: int) -> bool:
    """True if no juror's verdict changed in each of the last `stalemate_rounds` rounds.

    `verdict_history[r]` holds every juror's verdict after round r; index 0 is each
    juror's last verdict before deliberation. Needs `round_ >= stalemate_rounds`, so
    a stalemate can be called at round `stalemate_rounds` at the earliest.
    `stalemate_rounds` 0 disables the rule.
    """
    if stalemate_rounds <= 0 or round_ < stalemate_rounds:
        return False
    _check_history(round_, verdict_history)
    return all(
        _as_comparable(verdict_history[r]) == _as_comparable(verdict_history[r - 1])
        for r in range(round_ - stalemate_rounds + 1, round_ + 1)
    )


def stop_reason_after_round(
    round_: int, verdict_history: Sequence[RoundVerdicts], settings: DeliberationSettings
) -> str | None:
    """Why deliberation stops after `round_` (1-based), or None to keep going.

    `verdict_history` is every juror's verdict per round, rounds 0..round_ (round 0 =
    each juror's last verdict before deliberation); entries after `round_` are ignored.
    When several reasons hold at once the priority is
    "unanimous" > "stalemate" > "max_rounds":

    - "unanimous": `stop_when_unanimous` and every juror's verdict after `round_` is the same.
    - "stalemate": `stalemate_rounds` > 0, `round_ >= stalemate_rounds`, and no juror's
      verdict changed in any of the last `stalemate_rounds` rounds (see `is_stalemate`).
    - "max_rounds": `round_ >= max_rounds`.
    """
    _check_history(round_, verdict_history)
    latest = _values(verdict_history[round_])
    if settings.stop_when_unanimous and is_unanimous(latest):
        return STOP_UNANIMOUS
    if is_stalemate(round_, verdict_history, settings.stalemate_rounds):
        return STOP_STALEMATE
    if round_ >= settings.max_rounds:
        return STOP_MAX_ROUNDS
    return None


CONTINUE = "continue"
GIVE_INSTRUCTION = "give_instruction"
STOP = "stop"


@dataclass(frozen=True)
class Step:
    """What happens after a round: `action` is CONTINUE, GIVE_INSTRUCTION (the judge's
    verdict-urging instruction, then deliberation continues) or STOP (with `stop_reason`)."""

    action: str
    stop_reason: str | None = None


def _has_verdict(verdicts: Sequence[str], settings: DeliberationSettings) -> bool:
    """True if the decision rule already gives a verdict (not hung). For the unanimous
    rule this is "every juror agrees". Unreadable verdicts count as no verdict."""
    try:
        return final_verdict(verdicts, settings.decision_rule, settings.jury_size) != HUNG
    except ValueError:
        return False


def deliberation_step(
    round_: int,
    verdict_history: Sequence[RoundVerdicts],
    settings: DeliberationSettings,
    instruction_round: int | None,
) -> Step:
    """What happens after `round_` (1-based), with the judge's instruction.

    `verdict_history` as for `stop_reason_after_round`; `instruction_round` is the round
    after which the judge gave the instruction (None = not yet, else 1..round_-1).

    With `settings.judge_instruction` off this is exactly `stop_reason_after_round`.
    With it on:

    - "unanimous" (with `stop_when_unanimous`) always stops first.
    - Before the instruction: if the jury has no verdict under the decision rule and
      either a stalemate holds (`is_stalemate`) or `round_ >= instruction_by_round`,
      the judge gives the instruction (GIVE_INSTRUCTION) instead of stopping. Otherwise
      the old rules apply (stalemate, then max_rounds), which only matter for a jury
      that already has a verdict but is not unanimous, or a call past the limits.
    - After the instruction: the verdicts after `instruction_round` are the new round 0,
      so "stalemate" needs `stalemate_rounds` unchanged rounds after the instruction;
      "max_rounds" stops at `max_rounds` as always.

    Stop priority stays "unanimous" > "stalemate" > "max_rounds", and the instruction is
    given at most once (the caller passes the round it was given back in).
    """
    if not settings.judge_instruction:
        reason = stop_reason_after_round(round_, verdict_history, settings)
        return Step(STOP, reason) if reason is not None else Step(CONTINUE)
    _check_history(round_, verdict_history)
    latest = _values(verdict_history[round_])
    if settings.stop_when_unanimous and is_unanimous(latest):
        return Step(STOP, STOP_UNANIMOUS)

    k = settings.stalemate_rounds
    if instruction_round is None:
        stalled = is_stalemate(round_, verdict_history, k)
        if not _has_verdict(latest, settings) and round_ < settings.max_rounds and (
            stalled or round_ >= settings.instruction_by_round
        ):
            return Step(GIVE_INSTRUCTION)
    else:
        if not 1 <= instruction_round < round_:
            raise ValueError(f"instruction_round must be 1..{round_ - 1}, got {instruction_round}")
        stalled = is_stalemate(round_ - instruction_round, verdict_history[instruction_round:], k)

    if stalled:
        return Step(STOP, STOP_STALEMATE)
    if round_ >= settings.max_rounds:
        return Step(STOP, STOP_MAX_ROUNDS)
    return Step(CONTINUE)


# ---------------------------------------------------------------------------
# Speaker rotation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpeakerPick:
    """Who speaks in one deliberation round.

    `speakers` is in speaking order and includes the swing speakers; `swing` is the
    subset picked in step 5 (as swing speakers rather than for their verdict group).
    """

    speakers: tuple[str, ...]
    swing: frozenset[str]


def pick_speakers(
    standings: Mapping[str, tuple[int, int, str]],
    turns_so_far: Mapping[str, int],
    spoke_last_round: set[str] | frozenset[str],
    assertiveness: Mapping[str, int],
    settings: DeliberationSettings,
    rng: random.Random,
) -> SpeakerPick:
    """Pick this round's speakers. Speakers rotate from round to round.

    `standings` maps juror id -> (leaning, confidence, verdict) at the start of the
    round. `turns_so_far` is how many times each juror has spoken in earlier rounds
    (missing = 0), `spoke_last_round` who spoke in the previous round.

    Rule (per_side = `speakers_per_side`, swing = `swing_speakers`):
      1. Group jurors by current verdict (A, B, C).
      2. Candidate order within a group: fewest turns so far; then did not speak last
         round; then higher assertiveness; then a random tie-break.
      3. Each verdict group present gets one speaker (its top candidate), smallest group
         first (equal sizes: A, B, C order), up to 2 x per_side slots.
      4. Remaining slots up to 2 x per_side go round the groups again, smallest group
         first, each taking its next candidate, so minority positions are heard. A group
         with no candidates left is skipped.
      5. Then up to `swing` extra speakers from everyone not yet picked: fewest turns
         so far, then did not speak last round, then lowest confidence, then leaning
         closest to 0, then a random tie-break (the least-heard, least-sure juror).
      6. Speaking order: assertiveness descending, ties by fewest turns so far, then id.

    Small or one-sided juries just yield fewer speakers; nobody is picked twice. The
    random tie-break keys are drawn from `rng` in sorted juror-id order, so the same
    seed gives the same picks regardless of mapping order.
    """
    ids = sorted(standings)
    tiebreak = {jid: rng.random() for jid in ids}

    def turns(j: str) -> int:
        return turns_so_far.get(j, 0)

    def spoke(j: str) -> bool:
        return j in spoke_last_round

    def assertive(j: str) -> int:
        return assertiveness.get(j, 0)

    groups: dict[str, list[str]] = {}
    for j in ids:
        groups.setdefault(standings[j][2], []).append(j)
    for members in groups.values():
        members.sort(key=lambda j: (turns(j), spoke(j), -assertive(j), tiebreak[j]))

    def verdict_rank(v: str) -> tuple[int, str]:
        return (VERDICT_CODES.index(v) if v in VERDICT_CODES else len(VERDICT_CODES), v)

    group_order = sorted(groups, key=lambda v: (len(groups[v]), verdict_rank(v)))
    slots = 2 * settings.speakers_per_side
    picked: list[str] = []
    # Steps 3 and 4: go round the groups, smallest first, one candidate per visit.
    while len(picked) < slots and any(groups.values()):
        for v in group_order:
            if len(picked) >= slots:
                break
            if groups[v]:
                picked.append(groups[v].pop(0))

    rest = [j for j in ids if j not in picked]
    rest.sort(
        key=lambda j: (turns(j), spoke(j), standings[j][1], abs(standings[j][0]), tiebreak[j])
    )
    swing = rest[: settings.swing_speakers]
    picked.extend(swing)

    order = sorted(picked, key=lambda j: (-assertive(j), turns(j), j))
    return SpeakerPick(speakers=tuple(order), swing=frozenset(swing))


def round1_role(
    juror_id: str, pick_round1: SpeakerPick, standings_round1: Mapping[str, tuple[int, int, str]]
) -> str:
    """A juror's `role` in the results: what they did in deliberation round 1.

    "swing" if picked as a swing speaker; otherwise, if picked to speak, "speaker_guilty"
    for verdict A or B at the start of round 1 and "speaker_not_guilty" for C; else
    "listener".
    """
    if juror_id in pick_round1.swing:
        return ROLE_SWING
    if juror_id in pick_round1.speakers:
        return ROLE_SPEAKER_NOT_GUILTY if standings_round1[juror_id][2] == "C" else ROLE_SPEAKER_GUILTY
    return ROLE_LISTENER


def assign_roles(
    leanings: Mapping[str, tuple[int, int]],
    settings: DeliberationSettings,
    rng: random.Random,
) -> dict[str, str]:
    """Assign each juror one fixed role from their (leaning, confidence) after the argument phase.

    Superseded by `pick_speakers` (speakers now rotate each round); kept for reference
    and no longer used by the engine.

    Order of selection (a juror gets the first role they are picked for):
      1. Guilty speakers: up to `speakers_per_side` jurors with leaning >= +threshold,
         most positive first.
      2. Not-guilty speakers: up to `speakers_per_side` jurors with leaning <= -threshold,
         most negative first.
      3. Fallback: a side that got nobody in steps 1-2 gets its single most extreme
         unused juror (most positive for guilty, most negative for not-guilty), even if
         that juror leans the other way. E.g. a jury that all leans not guilty still gets
         one "speaker_guilty": the least not-guilty juror. Skipped if `speakers_per_side`
         is 0 or nobody is left.
      4. Swing: up to `swing_speakers` unused jurors closest to 0, lowest confidence first.
      5. Everyone else: "listener".

    Ties at every step: higher confidence wins for speakers (lower for swing), then
    `rng`. Random tie-break keys are drawn in sorted juror-id order, so the same seed
    gives the same roles regardless of mapping order.
    """
    thr = settings.speaker_threshold
    per_side = settings.speakers_per_side
    ids = sorted(leanings)
    tiebreak = {jid: rng.random() for jid in ids}
    roles: dict[str, str] = {}

    def lean(jid: str) -> int:
        return leanings[jid][0]

    def conf(jid: str) -> int:
        return leanings[jid][1]

    def unused() -> list[str]:
        return [j for j in ids if j not in roles]

    guilty_order = sorted(ids, key=lambda j: (-lean(j), -conf(j), tiebreak[j]))
    not_guilty_order = sorted(ids, key=lambda j: (lean(j), -conf(j), tiebreak[j]))

    picked_guilty = [j for j in guilty_order if lean(j) >= thr][:per_side]
    for j in picked_guilty:
        roles[j] = ROLE_SPEAKER_GUILTY
    picked_ng = [j for j in not_guilty_order if lean(j) <= -thr and j not in roles][:per_side]
    for j in picked_ng:
        roles[j] = ROLE_SPEAKER_NOT_GUILTY

    if per_side > 0:
        if not picked_guilty:
            fallback = [j for j in guilty_order if j not in roles]
            if fallback:
                roles[fallback[0]] = ROLE_SPEAKER_GUILTY
        if not picked_ng:
            fallback = [j for j in not_guilty_order if j not in roles]
            if fallback:
                roles[fallback[0]] = ROLE_SPEAKER_NOT_GUILTY

    swing_order = sorted(unused(), key=lambda j: (abs(lean(j)), conf(j), tiebreak[j]))
    for j in swing_order[: settings.swing_speakers]:
        roles[j] = ROLE_SWING

    for j in unused():
        roles[j] = ROLE_LISTENER
    return roles
