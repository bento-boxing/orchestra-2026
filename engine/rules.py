"""Deterministic jury rules: decision rule, stopping, speaker selection.

Pure functions only. The LLM never decides any of this (see RESULTS_SCHEMA.md).
"""

from __future__ import annotations

import random
import re
from collections import Counter
from typing import TYPE_CHECKING, Mapping, Sequence

if TYPE_CHECKING:
    from engine.settings import DeliberationSettings

VERDICT_CODES = ("A", "B", "C")
HUNG = "hung"

ROLE_SPEAKER_GUILTY = "speaker_guilty"
ROLE_SPEAKER_NOT_GUILTY = "speaker_not_guilty"
ROLE_SWING = "swing"
ROLE_LISTENER = "listener"

STOP_UNANIMOUS = "unanimous"
STOP_MAX_ROUNDS = "max_rounds"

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


def stop_reason_after_round(
    round_: int, latest_verdicts: Sequence[str], settings: DeliberationSettings
) -> str | None:
    """Why deliberation stops after `round_` (1-based), or None to keep going.

    "unanimous" takes priority over "max_rounds" when both apply.
    """
    if settings.stop_when_unanimous and is_unanimous(latest_verdicts):
        return STOP_UNANIMOUS
    if round_ >= settings.max_rounds:
        return STOP_MAX_ROUNDS
    return None


def assign_roles(
    leanings: Mapping[str, tuple[int, int]],
    settings: DeliberationSettings,
    rng: random.Random,
) -> dict[str, str]:
    """Assign each juror one role from their (leaning, confidence) after the argument phase.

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
