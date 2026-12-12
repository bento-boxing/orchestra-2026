"""Prompt text for juror calls, plus the structured-output models jurors fill in.

Layout of every juror call (caching depends on it):

    system = base_blocks(...)   shared by every juror in every run: byte-identical,
                                 last block cache=True
           + persona_block(...) per juror, cache=True
    user   = gut_prompt() / evidence_prompt() / argument_prompt(...) /
             speaker_prompt(...) / listener_prompt(...)   (not cached)

Update calls (argument, speaker, listener) end with the juror's own previous position
and a short per-call line chosen by their persuadability band; both go at the very end of
the user prompt so everything before them is shared between jurors. Deliberation calls
after the judge's verdict-urging instruction (`judge_instruction_after`) add that
instruction after them, as the last paragraph; the system blocks never change.

Nothing case-specific is hard-coded: court, charge, verdict options and their elements all
come from the Case, so the base blocks are byte-stable per case and work for any case file.
The prompts never tell a juror how to vote. Jurors refer to each other only as
"Juror N" (seat number). Leaning/confidence ranges are stated in the text, not in
the JSON schema (structured outputs may not support min/max); the orchestrator
range-checks the answers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from engine.case import Case, VerdictOption
from engine.persona import band

try:
    from engine.llm import Block
except ImportError:  # engine/llm.py not written yet: same shape, defined locally.

    @dataclass(frozen=True)
    class Block:  # type: ignore[no-redef]
        text: str
        cache: bool = False


__all__ = [
    "Block",
    "JurorMeasurement",
    "JurorStatement",
    "Standing",
    "Position",
    "SpokenTurn",
    "base_blocks",
    "persona_block",
    "system_for",
    "gut_prompt",
    "evidence_prompt",
    "argument_prompt",
    "speaker_prompt",
    "listener_prompt",
    "persuadability_note",
    "JUDGE_INSTRUCTION",
    "judge_instruction_text",
]

# ---------------------------------------------------------------------------
# Structured outputs
# ---------------------------------------------------------------------------

_REASON = (
    "In your own words and as the person you are: what matters most to you right now "
    "and why. At most 25 words."
)
_REFS = "Ids of the case materials you relied on (the ids shown in square brackets). Empty list if none."
_VERDICT = "The verdict you would vote for right now, given your reason: A, B or C."
# Field descriptions are module constants (the schema is shared by every case), so they
# stay generic; the case-specific anchors are in the rules block (_rules_text).
_LEANING = (
    "Choose the number that fits your reason and verdict: -100 = certain the defendant is "
    "not guilty, 0 = genuinely torn, +100 = certain the defendant is guilty of the most "
    "serious verdict (A). Use any whole number, not just round numbers."
)
_CONFIDENCE = "How sure you are of your position: 0 = not at all, 100 = completely. Whole number."

# Field order matters: structured output is written in schema (field) order, and with
# thinking off the model commits to each value as it writes it. Reason comes first so
# the numbers follow from it instead of defaulting to a round figure.


class JurorMeasurement(BaseModel):
    """Gut, evidence, argument and deliberation-listener calls."""

    reason: str = Field(description=_REASON)
    refs: list[str] = Field(description=_REFS)
    verdict: Literal["A", "B", "C"] = Field(description=_VERDICT)
    leaning: int = Field(description=_LEANING)
    confidence: int = Field(description=_CONFIDENCE)
    question: str | None = Field(
        description="One thing you still want to know to decide, or null if nothing."
    )
    q_target: str | None = Field(
        description="Id of the item your question is about, or null if no question or no id fits."
    )
    influenced_by_seat: int | None = Field(
        description=(
            "Deliberation only: seat number of the juror whose words changed your position "
            "this round. Null if nobody did, and always null outside deliberation."
        )
    )


class JurorStatement(BaseModel):
    """Deliberation speakers: what they say aloud, plus their updated position."""

    text: str = Field(
        description=(
            "What you say aloud to the other jurors: 40-110 words of natural speech. "
            "Refer to other jurors only as 'Juror' and their seat number."
        )
    )
    reason: str = Field(description=_REASON)
    refs: list[str] = Field(description=_REFS)
    verdict: Literal["A", "B", "C"] = Field(description=_VERDICT)
    leaning: int = Field(description=_LEANING)
    confidence: int = Field(description=_CONFIDENCE)


# ---------------------------------------------------------------------------
# Deliberation state passed in by the orchestrator
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Standing:
    """Where a juror currently stands, built by code from their latest measurement."""

    seat: int
    verdict: str
    leaning: int
    reason: str


@dataclass(frozen=True)
class Position:
    """A juror's own position before a call (their previous measurement), shown back to them."""

    verdict: str
    leaning: int
    confidence: int
    reason: str


@dataclass(frozen=True)
class SpokenTurn:
    turn_id: str
    round: int
    seat: int
    text: str


# ---------------------------------------------------------------------------
# System blocks
# ---------------------------------------------------------------------------


def _decision_rule_text(case: Case) -> str:
    if case.decision_rule == "unanimous":
        return f"The verdict must be unanimous: all {case.jury_size} jurors must agree."
    n = int(case.decision_rule.removeprefix("majority_"))
    return f"A verdict needs at least {n} of the {case.jury_size} jurors to agree."


def _options(case: Case) -> list[VerdictOption]:
    """Verdict options in code order; the first is the most serious."""
    return sorted(case.verdict_options, key=lambda v: v.code)


def _not_guilty_option(case: Case) -> VerdictOption:
    """The acquittal option: the one labelled "Not Guilty", else the last in code order."""
    opts = _options(case)
    matches = [v for v in opts if v.label.strip().lower().startswith("not guilty")]
    return matches[0] if len(matches) == 1 else opts[-1]


def _most_serious_anchor(case: Case) -> str:
    top = _options(case)[0]
    label = top.label.strip()
    if label.lower().startswith("guilty of "):
        return f"certain the defendant is guilty of {label[len('guilty of '):]} ({top.code})"
    return f"certain of {top.code} ({label})"


def _verdict_guide(case: Case) -> str:
    """Every option described the same way, from the case's codes, labels and elements."""
    blocks = []
    for v in _options(case):
        elements = "\n".join(f"      - {el}" for el in v.elements)
        blocks.append(f"  - {v.code} ({v.label}): choose this if you find that all of these are true:\n{elements}")
    return "\n".join(blocks)


def _agreement_text(case: Case) -> str:
    ng = _not_guilty_option(case)
    guilty = [v.code for v in _options(case) if v.code != ng.code]
    guilty_codes = " or ".join(guilty)
    return (
        f"  Your verdict and leaning should agree. A positive leaning goes with a guilty verdict "
        f"({guilty_codes}); the prosecution must prove every point of a guilty verdict beyond a "
        "reasonable doubt. A negative leaning, or a leaning near 0 when you find the prosecution "
        f"has not proven its case, goes with {ng.code} ({ng.label})."
    )


_DELIBERATION_RULE = (
    "- In deliberation, discuss the evidence with the other jurors with a view to reaching "
    "agreement, if you can do so without violating your individual judgment. Decide the case "
    "for yourself, but only after impartially considering the evidence with the other jurors. "
    "Do not hesitate to re-examine your own views and change your opinion if you are convinced "
    "it is wrong. But do not give up your honest belief about the evidence solely because of the "
    "opinion of the other jurors, or just to return a verdict."
)


def _rules_text(case: Case) -> str:
    return f"""\
# Your role

You are a juror in the {case.court}, in the case of {case.title}. The charge is {case.charge.lower()}. {_decision_rule_text(case)}

How to act as a juror:
- Decide only on what is presented to you in this trial. Do not use outside knowledge of real events, news reports or other cases.
- Follow the judge's instructions on the law exactly as they are given to you.
- Stay in character as the person described to you below. React to the case as that person genuinely would, with their own life experience, values and way of speaking.
- Be honest about your doubts. If something is unclear to you, say so.
{_DELIBERATION_RULE}
- You do not know the other jurors' names. Refer to them only as "Juror" and their seat number, for example "Juror 4".

# How you report your position

Each time you are asked, report these in this order. Think through your reason first; the verdict and numbers come from it.
- reason: in your own words and as the person you are, what matters most to you right now and why, at most 25 words.
- refs: the ids of the case materials you relied on. Items in the case materials carry an id in square brackets (a letter and a number); use only those ids, without the brackets. Use an empty list if you relied on none.
- verdict: the verdict you would vote for right now, by its letter. The options, and what must be true for each:
{_verdict_guide(case)}
- leaning: a whole number from -100 to +100 that fits your reason and verdict. Use any whole number, not just round numbers. As a guide:
  -100: certain the defendant is not guilty
  -60: fairly sure the defendant is not guilty
  -25: leaning toward not guilty, but unsure
  0: genuinely torn
  +25: leaning toward a guilty verdict, but unsure
  +60: fairly sure the defendant is guilty of something
  +100: {_most_serious_anchor(case)}
{_agreement_text(case)}
- confidence: a whole number from 0 to 100 for how sure you are of your position.
- question and q_target: one thing you still want to know, and the id it is about; null if there is nothing.

Your position should reflect your own life, values and reading of the evidence. Different jurors can reasonably reach very different numbers.

# The case summary

{case.neutral_packet}"""


def _trial_text(case: Case, wildcards_admitted: Sequence[str]) -> str:
    parts: list[str] = ["# The trial", "You have now heard the whole trial. This is what was presented to you."]

    parts.append("## The people")
    for p in case.people:
        lines = [f"{p.name}, {p.age} ({p.role}):"]
        lines += [f"- {b}" for b in p.background]  # excluded_from_jury is never shown
        parts.append("\n".join(lines))

    parts.append("## Agreed facts\nBoth sides agree on the following.\n" + "\n".join(f"- {f}" for f in case.agreed_facts))

    parts.append(
        "## Points in dispute\n"
        + "\n".join(
            f"[{f.id}] {f.point}\n  Prosecution: {f.prosecution}\n  Defense: {f.defense}"
            for f in case.disputed_facts
        )
    )

    parts.append("## Evidence\n" + "\n".join(f"[{e.id}] {e.name}: {e.description}" for e in case.evidence))

    parts.append(
        "## Witnesses\n"
        + "\n".join(
            f"[{w.id}] {w.name}, {w.role} (called by the {w.side}). Testimony: {w.testimony}"
            for w in case.witnesses
        )
    )

    extra = _admitted_wildcards(case, wildcards_admitted)
    if extra:
        parts.append("## Additional evidence\nThe judge has also admitted:\n" + "\n".join(extra))

    verdict_lines = []
    for v in sorted(case.verdict_options, key=lambda v: v.code):
        verdict_lines.append(f"Verdict {v.code}: {v.label}\n" + "\n".join(f"  - {el}" for el in v.elements))
    parts.append("## The judge's instructions: verdict options\n" + "\n".join(verdict_lines))

    parts.append("## The judge's instructions: legal rules\n" + "\n".join(f"- {r}" for r in case.legal_rules))
    return "\n\n".join(parts)


def _admitted_wildcards(case: Case, wildcards_admitted: Sequence[str]) -> list[str]:
    """Lines for admitted wildcards not already in evidence, in case order (stable)."""
    known = {w.id for w in case.wildcards}
    unknown = sorted(set(wildcards_admitted) - known)
    if unknown:
        raise KeyError(f"unknown wildcard ids: {unknown}")
    wanted = set(wildcards_admitted)
    return [f"[{w.id}] {w.fact}" for w in case.wildcards if w.id in wanted and not w.in_evidence]


def base_blocks(case: Case, *, include_trial: bool, wildcards_admitted: Sequence[str] = ()) -> list[Block]:
    """Shared, cached system prefix: rules + neutral packet, and the trial if heard.

    Byte-identical for the same arguments (no timestamps, no randomness, case order).
    `wildcards_admitted` only matters with include_trial=True: before the trial the
    jurors have heard no evidence, so admitted wildcards are not shown (ids are still
    validated). The last block carries the cache breakpoint.
    """
    rules = _rules_text(case)
    if not include_trial:
        _admitted_wildcards(case, wildcards_admitted)  # validate ids only
        return [Block(rules, cache=True)]
    return [Block(rules), Block(_trial_text(case, wildcards_admitted), cache=True)]


def persona_block(persona_text: str, seat: int) -> Block:
    return Block(f"# Who you are\n\nYou are Juror {seat}.\n\n{persona_text.strip()}", cache=True)


def system_for(
    case: Case,
    persona_text: str,
    seat: int,
    *,
    include_trial: bool,
    wildcards_admitted: Sequence[str] = (),
) -> list[Block]:
    return [
        *base_blocks(case, include_trial=include_trial, wildcards_admitted=wildcards_admitted),
        persona_block(persona_text, seat),
    ]


# ---------------------------------------------------------------------------
# User prompts
# ---------------------------------------------------------------------------

_REPORT_NO_DELIB = "Set influenced_by_seat to null."


def gut_prompt() -> str:
    return (
        "You have read only the short case summary. You have not heard any evidence yet.\n\n"
        "What is your first, gut reaction? Report your position now, as the person you are. "
        "First give your reason, then your verdict and leaning. "
        "Use an empty refs list, since you have no case materials with ids yet. "
        "If there is something you most want to find out at trial, put it in question "
        "(q_target null). " + _REPORT_NO_DELIB
    )


def evidence_prompt() -> str:
    return (
        "You have now heard the whole trial: the agreed facts, the points in dispute, the "
        "evidence, the witnesses and the judge's instructions on the law. The lawyers' "
        "closing arguments come next.\n\n"
        "Based on everything you have heard so far, report your current position. "
        "First give your reason, then your verdict and leaning. In refs, "
        "list the ids of the items that matter most to you. If there is something you still "
        "want to know, put it in question and its id in q_target. " + _REPORT_NO_DELIB
    )


# Per-call update guidance by persuadability band (engine.persona.band: the same bands
# as the persona text). Neutral about direction: it says how readily to move, not where.
_PERSUADABILITY_NOTE = {
    "low": (
        "You are hard to move. Change your verdict only if you heard something concrete that "
        "you had not already weighed; small shifts in your leaning are fine."
    ),
    "mid": "Change your position for a good reason, not because of pressure.",
    "high": "You are open to persuasion. If a point convinces you, let it move you.",
}


def persuadability_note(persuadability: int) -> str:
    return _PERSUADABILITY_NOTE[band(persuadability)]


def _fmt_leaning(x: int) -> str:
    return f"{x:+d}" if x else "0"


def _previous_text(previous: Position, before: str, changed: str, persuadability: int) -> str:
    """Closing text of an update call: the juror's own last position and how to update it.

    Always at the very end of the user prompt (after anything shared between jurors).
    """
    reason = f'"{previous.reason}"' if previous.reason.strip() else "(none given)"
    return (
        f"Your position before {before} was: verdict {previous.verdict}, leaning "
        f"{_fmt_leaning(previous.leaning)}, confidence {previous.confidence}. Your reason then: "
        f"{reason}\n"
        f"Has {changed} changed it? Report your updated position; it may stay the same. "
        + persuadability_note(persuadability)
    )


def argument_prompt(case: Case, heard: Sequence[str], *, previous: Position, persuadability: int) -> str:
    """Closing arguments heard so far, in order; the last one was just heard.

    `previous` is the juror's position before this argument (their latest measurement:
    the trial measurement for the first argument).
    """
    if not heard:
        raise ValueError("argument_prompt needs at least one argument id")
    if len(set(heard)) != len(heard):
        raise ValueError(f"duplicate argument ids in heard: {list(heard)}")
    args = [case.argument(i) for i in heard]  # KeyError on unknown id
    lines = [
        f'{n}. [{a.id}] {a.side.capitalize()}: "{a.title}"\n   {a.text}' for n, a in enumerate(args, 1)
    ]
    latest = args[-1]
    return (
        "The lawyers are making their closing arguments, one point at a time. "
        "Closing arguments are not evidence: they are each side's view of the evidence. "
        "These are the points you have heard so far, in the order you heard them:\n\n"
        + "\n\n".join(lines)
        + f'\n\nYou have just heard [{latest.id}] "{latest.title}" from the {latest.side}.\n\n'
        "Taking into account everything you have heard so far, report your position. "
        "First give your reason, then your verdict and leaning. In refs, list the ids (arguments, "
        "evidence, disputed points or witnesses) that matter most to your position now. If there "
        "is something you still want to know, put it in question and its id in q_target. "
        + _REPORT_NO_DELIB
        + "\n\n"
        + _previous_text(previous, "this argument", "this argument", persuadability)
    )


# The judge's supplemental ("Allen-type") instruction to a deadlocked jury, after the
# ABA standard wording: addressed to every juror, majority and minority alike, and
# balanced (re-examine your views, but keep an honest conviction). Case-agnostic.
JUDGE_INSTRUCTION = (
    "You have not yet reached a verdict. It is your duty as jurors to consult with one "
    "another and to deliberate with a view to reaching an agreement, if you can do so "
    "without violence to your individual judgment. Each of you must decide the case for "
    "yourself, but only after an impartial consideration of the evidence with your fellow "
    "jurors. In the course of your deliberations, do not hesitate to re-examine your own "
    "views and change your opinion if you are convinced it is wrong. But do not give up "
    "your honest conviction about the weight or effect of the evidence solely because of "
    "the opinion of your fellow jurors, or for the mere purpose of returning a verdict. "
    "This applies to each of you equally, whatever your present view and however many "
    "jurors share it. If you cannot agree, the case may have to be tried again before "
    "another jury."
)


def judge_instruction_text(after_round: int) -> str:
    """The closing paragraph of every deliberation prompt after the judge's instruction."""
    return (
        f"The judge's further instruction: after round {after_round}, because the jury had "
        "not reached a verdict, the judge called the jury back into the courtroom, gave "
        "this instruction to all jurors, and sent the jury back to keep deliberating:\n"
        f'"{JUDGE_INSTRUCTION}"'
    )


def _with_instruction(text: str, judge_instruction_after: int | None) -> str:
    if judge_instruction_after is None:
        return text
    return text + "\n\n" + judge_instruction_text(judge_instruction_after)


def _deliberation_context(
    round_: int, standings: Sequence[Standing], recent: Sequence[SpokenTurn], seat: int
) -> str:
    stand = "\n".join(
        f"Juror {s.seat}{' (you)' if s.seat == seat else ''}: verdict {s.verdict}, "
        f"leaning {_fmt_leaning(s.leaning)}. {s.reason}"
        for s in sorted(standings, key=lambda s: s.seat)
    )
    if recent:
        blocks: list[str] = []
        current: int | None = None
        for t in recent:
            if t.round != current:
                current = t.round
                blocks.append(f"Round {t.round}:")
            blocks.append(f"Juror {t.seat}: {t.text}")
        said = "\n".join(blocks)
    else:
        said = "Nobody has spoken yet."
    return (
        f"# Jury deliberation, round {round_}\n\n"
        "The jury is in the deliberation room. This is where each juror stood after their "
        "last report (seat, verdict, leaning, their reason):\n\n"
        f"{stand}\n\n"
        "What has been said recently in the room:\n\n"
        f"{said}"
    )


def speaker_prompt(
    round_: int,
    standings: Sequence[Standing],
    recent: Sequence[SpokenTurn],
    seat: int,
    *,
    previous: Position,
    persuadability: int,
    judge_instruction_after: int | None = None,
) -> str:
    """`judge_instruction_after`: the round after which the judge gave the instruction
    (None = not given yet); the instruction then closes the prompt."""
    return _with_instruction(
        _deliberation_context(round_, standings, recent, seat)
        + f"\n\nIt is your turn to speak, Juror {seat}. Say what you honestly think to the "
        "room, in natural spoken language, as the person you are: 40 to 110 words. Respond "
        "to specific jurors by seat where it is relevant (\"Juror 4, I hear you, but...\"). "
        "Talk about the evidence itself, not its ids; put the ids you relied on in refs. "
        "Then report your position after speaking. First give your reason, then your verdict "
        "and leaning, then your confidence.\n\n"
        + _previous_text(previous, "this round", "the discussion so far", persuadability),
        judge_instruction_after,
    )


def listener_prompt(
    round_: int,
    standings: Sequence[Standing],
    recent: Sequence[SpokenTurn],
    seat: int,
    speaker_seats: Sequence[int],
    *,
    previous: Position,
    persuadability: int,
    judge_instruction_after: int | None = None,
) -> str:
    """`judge_instruction_after` as for `speaker_prompt`."""
    who = ", ".join(f"Juror {s}" for s in speaker_seats) or "nobody"
    return _with_instruction(
        _deliberation_context(round_, standings, recent, seat)
        + f"\n\nYou are Juror {seat}. This round you listened; the jurors who spoke were: {who}.\n\n"
        "Report your position now. First give your reason, then your verdict and leaning. "
        "If what one of those speakers said actually changed your position this round, put "
        "their seat number in influenced_by_seat; otherwise set it to null. If there is "
        "something you still want to know, put it in question and its id in q_target.\n\n"
        + _previous_text(previous, "this round", "what you heard this round", persuadability),
        judge_instruction_after,
    )
