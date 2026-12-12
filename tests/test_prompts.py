import json
import re
from pathlib import Path

import pytest

from engine.case import Case, load_case
from engine.persona import BAND_LOW_MAX, BAND_MID_MAX
from engine.prompts import (
    JUDGE_INSTRUCTION,
    Block,
    JurorMeasurement,
    JurorStatement,
    Position,
    SpokenTurn,
    Standing,
    argument_prompt,
    base_blocks,
    evidence_prompt,
    gut_prompt,
    judge_instruction_text,
    listener_prompt,
    persona_block,
    persuadability_note,
    speaker_prompt,
    system_for,
)

ROOT = Path(__file__).resolve().parent.parent
CASE_JSON = ROOT / "data" / "storm_lake" / "case" / "night_knock.json"
MIN_CACHE_TOKENS = 1100  # rough len//4 estimate; see task notes on per-model minimums


@pytest.fixture(scope="module")
def case() -> Case:
    return load_case(CASE_JSON)


def _text(blocks: list[Block]) -> str:
    return "\n".join(b.text for b in blocks)


STANDINGS = [
    Standing(seat=1, verdict="C", leaning=-60, reason="He fired through a door at a sound."),
    Standing(seat=4, verdict="A", leaning=70, reason="He said he would do it and he did."),
    Standing(seat=9, verdict="B", leaning=10, reason="Reckless, but I can't see malice."),
]
RECENT = [
    SpokenTurn(turn_id="t-01", round=1, seat=4, text="Look, he told the whole cafe what he'd do."),
    SpokenTurn(turn_id="t-02", round=1, seat=1, text="Juror 4, coffee talk isn't a plan."),
    SpokenTurn(turn_id="t-03", round=2, seat=9, text="I keep coming back to the locked door."),
]
PREV = Position(verdict="B", leaning=35, confidence=62, reason="Reckless, but I can't see malice.")
UPD = dict(previous=PREV, persuadability=50)


# --- base blocks -----------------------------------------------------------


@pytest.mark.parametrize("include_trial", [False, True])
def test_base_blocks_stable_and_cached(case, include_trial):
    a = base_blocks(case, include_trial=include_trial)
    b = base_blocks(load_case(CASE_JSON), include_trial=include_trial)
    assert a == b
    assert [x.text.encode() for x in a] == [x.text.encode() for x in b]
    assert a[-1].cache is True
    assert all(not x.cache for x in a[:-1])


def test_wildcard_order_does_not_change_prefix(case):
    a = base_blocks(case, include_trial=True, wildcards_admitted=["X6", "X1"])
    b = base_blocks(case, include_trial=True, wildcards_admitted=["X1", "X6"])
    assert a == b


def test_no_trial_has_packet_but_no_evidence(case):
    text = _text(base_blocks(case, include_trial=False))
    assert case.neutral_packet in text
    assert "E2" not in text
    assert "trajectory" not in text.lower()
    assert not re.search(r"\[[EFWPDX]\d+\]", text)
    for v in case.verdict_options:
        assert v.label in text


def test_trial_contains_all_ids_and_labels(case):
    text = _text(base_blocks(case, include_trial=True))
    for item in [*case.evidence, *case.disputed_facts, *case.witnesses]:
        assert f"[{item.id}]" in text, item.id
    for v in case.verdict_options:
        assert v.label in text
    for rule in case.legal_rules:
        assert rule in text
    # closing arguments are not part of the trial prefix
    assert not re.search(r"\[[PD]\d+\]", text)


def test_excluded_prior_only_when_admitted(case):
    plain = _text(base_blocks(case, include_trial=True)).lower()
    assert "disorderly" not in plain
    assert "X6" not in plain.upper()
    admitted = _text(base_blocks(case, include_trial=True, wildcards_admitted=["X6"]))
    assert "disorderly conduct" in admitted
    assert "The judge has also admitted" in admitted
    assert "[X6]" in admitted


def test_in_evidence_wildcards_need_no_extra_text(case):
    plain = base_blocks(case, include_trial=True)
    with_x1 = base_blocks(case, include_trial=True, wildcards_admitted=["X1", "X2"])
    assert plain == with_x1


def test_unknown_wildcard_rejected(case):
    with pytest.raises(KeyError):
        base_blocks(case, include_trial=True, wildcards_admitted=["X99"])


def test_prefix_long_enough_to_cache(case):
    tokens = len(_text(base_blocks(case, include_trial=True))) // 4
    print(f"\ninclude_trial=True prefix ~{tokens} tokens")
    assert tokens >= MIN_CACHE_TOKENS


def test_persona_and_system_for(case):
    p = persona_block("You are 52 and work at the plant.", 7)
    assert p.cache is True
    assert "You are Juror 7." in p.text
    sys_blocks = system_for(case, "You are 52 and work at the plant.", 7, include_trial=True)
    assert sys_blocks == [*base_blocks(case, include_trial=True), p]


# --- user prompts ----------------------------------------------------------


def test_argument_prompt_order_and_scope(case):
    text = argument_prompt(case, ["D3", "P2"], **UPD)
    assert text.index("[D3]") < text.index("[P2]")
    assert case.argument("D3").text in text and case.argument("P2").text in text
    assert 'just heard [P2]' in text
    found = set(re.findall(r"\b[PD]\d+\b", text))
    assert found == {"D3", "P2"}


def test_argument_prompt_rejects_bad_input(case):
    with pytest.raises(ValueError):
        argument_prompt(case, [], **UPD)
    with pytest.raises(KeyError):
        argument_prompt(case, ["P99"], **UPD)


def test_speaker_prompt_has_context(case):
    text = speaker_prompt(2, STANDINGS, RECENT, seat=9, **UPD)
    for s in STANDINGS:
        assert f"Juror {s.seat}" in text and s.reason in text
    assert "leaning +70" in text and "leaning -60" in text
    for t in RECENT:
        assert f"Juror {t.seat}: {t.text}" in text
    assert "round 2" in text.lower()
    assert "Juror 9 (you)" in text


def test_listener_prompt_lists_speakers(case):
    text = listener_prompt(2, STANDINGS, RECENT, seat=1, speaker_seats=[4, 9], **UPD)
    for s in STANDINGS:
        assert s.reason in text
    for t in RECENT:
        assert f"Juror {t.seat}: {t.text}" in text
    assert "Juror 4, Juror 9" in text
    assert "influenced_by_seat" in text


def test_empty_recent_turns():
    text = speaker_prompt(1, STANDINGS, [], seat=4, **UPD)
    assert "Nobody has spoken yet" in text


def _all_prompt_text(case: Case) -> str:
    return "\n".join(
        [
            _text(base_blocks(case, include_trial=False)),
            _text(base_blocks(case, include_trial=True, wildcards_admitted=["X6"])),
            gut_prompt(),
            evidence_prompt(),
            argument_prompt(case, [a.id for a in case.arguments], **UPD),
            speaker_prompt(1, STANDINGS, RECENT, seat=4, **UPD),
            listener_prompt(1, STANDINGS, RECENT, seat=1, speaker_seats=[4], **UPD),
            speaker_prompt(5, STANDINGS, RECENT, seat=4, judge_instruction_after=3, **UPD),
            listener_prompt(5, STANDINGS, RECENT, seat=1, speaker_seats=[4], judge_instruction_after=3, **UPD),
        ]
    )


FORBIDDEN = [
    "you should vote",
    "you must vote",
    "vote guilty",
    "vote not guilty",
    "find him guilty",
    "find him not guilty",
    "find dale",
    "should acquit",
    "must acquit",
    "should convict",
    "must convict",
    "the right verdict",
    "the correct verdict",
    "the right answer",
]


def test_no_verdict_steering(case):
    text = _all_prompt_text(case).lower()
    for phrase in FORBIDDEN:
        assert phrase not in text, phrase


def test_no_volatile_content(case):
    text = _all_prompt_text(case)
    assert not re.search(r"\d{4}-\d{2}-\d{2}T", text)  # no timestamps


# --- schemas ----------------------------------------------------------------


@pytest.mark.parametrize("model", [JurorMeasurement, JurorStatement])
def test_schema_has_no_numeric_bounds(model):
    dumped = json.dumps(model.model_json_schema())
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        assert f'"{key}"' not in dumped


def test_measurement_field_order_reason_first():
    props = list(JurorMeasurement.model_json_schema()["properties"])
    assert props == [
        "reason",
        "refs",
        "verdict",
        "leaning",
        "confidence",
        "question",
        "q_target",
        "influenced_by_seat",
    ]


def test_statement_field_order_reason_first():
    props = list(JurorStatement.model_json_schema()["properties"])
    assert props == ["text", "reason", "refs", "verdict", "leaning", "confidence"]


def test_field_descriptions_guide_reasoning_and_spread():
    for model in (JurorMeasurement, JurorStatement):
        props = model.model_json_schema()["properties"]
        assert "as the person you are" in props["reason"]["description"]
        assert "what matters most to you right now and why" in props["reason"]["description"]
        assert "25 words" in props["reason"]["description"]
        assert "fits your reason and verdict" in props["leaning"]["description"]
        assert "not just round numbers" in props["leaning"]["description"]


# --- reporting rules --------------------------------------------------------


def _report_section(case: Case) -> str:
    text = base_blocks(case, include_trial=False)[0].text
    start = text.index("# How you report your position")
    return text[start : text.index("# The case summary")]


def test_report_rules_list_fields_in_schema_order(case):
    section = _report_section(case)
    positions = [section.index(f"- {f}:") for f in ("reason", "refs", "verdict", "leaning", "confidence")]
    assert positions == sorted(positions)
    assert section.index("- confidence:") < section.index("- question and q_target:")


def test_report_rules_have_anchors(case):
    section = _report_section(case)
    for anchor in (
        "-100: certain the defendant is not guilty",
        "-60: fairly sure the defendant is not guilty",
        "-25: leaning toward not guilty, but unsure",
        "0: genuinely torn",
        "+25: leaning toward a guilty verdict, but unsure",
        "+60: fairly sure the defendant is guilty of something",
        "+100: certain the defendant is guilty of Murder in the Second Degree (A)",
    ):
        assert anchor in section, anchor
    assert "not just round numbers" in section
    assert (
        "Your verdict and leaning should agree. A positive leaning goes with a guilty verdict (A or B)"
    ) in section
    assert (
        "A negative leaning, or a leaning near 0 when you find the prosecution has not proven its "
        "case, goes with C (Not Guilty)."
    ) in section
    assert (
        "Your position should reflect your own life, values and reading of the evidence. "
        "Different jurors can reasonably reach very different numbers."
    ) in section


def test_report_rules_have_no_worked_example_for_one_verdict(case):
    section = _report_section(case)
    for v in case.verdict_options:  # element text is case data; check only the template
        for el in v.elements:
            section = section.replace(el, "")
    section = section.lower()
    assert "recklessness but not of malice" not in section
    assert "would choose" not in section
    assert "moderate positive leaning" not in section
    assert " he " not in section and "certain he" not in section


def test_every_verdict_option_described_the_same_way(case):
    section = _report_section(case)
    intros = []
    for v in case.verdict_options:
        intro = f"  - {v.code} ({v.label}): choose this if you find that all of these are true:\n"
        assert section.count(intro) == 1, v.code
        body = section[section.index(intro) + len(intro) :]
        for el in v.elements:
            assert body.startswith(f"      - {el}\n"), (v.code, el)
            body = body[len(f"      - {el}\n") :]
        # the same template with code and label swapped out
        intros.append(intro.replace(v.code, "<code>", 1).replace(v.label, "<label>", 1))
    assert len(set(intros)) == 1
    codes = [section.index(f"  - {v.code} (") for v in sorted(case.verdict_options, key=lambda v: v.code)]
    assert codes == sorted(codes)


def test_rules_block_follows_the_case(case):
    data = case.model_dump()
    data.update(
        court="Superior Court of Elsewhere",
        title="People v. Riley Quinn",
        charge="Arson",
        neutral_packet="A barn burned down one night.",
    )
    data["verdict_options"] = [
        {"code": "A", "label": "Guilty of Arson in the First Degree", "elements": ["Riley set the fire.", "The barn was occupied."]},
        {"code": "B", "label": "Guilty of Reckless Burning", "elements": ["Riley recklessly started a fire."]},
        {"code": "C", "label": "Not Guilty", "elements": ["Riley did not start the fire."]},
    ]
    other = Case.model_validate(data)
    text = base_blocks(other, include_trial=False)[0].text
    assert "You are a juror in the Superior Court of Elsewhere, in the case of People v. Riley Quinn." in text
    assert "The charge is arson." in text
    for v in other.verdict_options:
        assert f"{v.code} ({v.label}): choose this if" in text
        for el in v.elements:
            assert el in text
    assert "+100: certain the defendant is guilty of Arson in the First Degree (A)" in text
    assert "goes with C (Not Guilty)" in text
    for gone in ("Storm Lake", "Murder", "Buena Vista", "Manslaughter", "Dale", "Iowa District"):
        assert gone not in text, gone
    assert base_blocks(other, include_trial=False) == base_blocks(Case.model_validate(data), include_trial=False)


def test_prompts_source_has_no_case_specific_text():
    src = (ROOT / "engine" / "prompts.py").read_text(encoding="utf-8")
    for word in ("Storm Lake", "Iowa", "Buena Vista", "Dale", "Mateo", "Hendricks", "Reyes"):
        assert word not in src, word
    assert not re.search(r"murder|manslaughter", src, re.IGNORECASE)
    assert not re.search(r"\b(he|him|his)\b", src, re.IGNORECASE)
    assert not re.search(r"\bthe State\b", src)


def test_deliberation_rule_is_balanced(case):
    text = base_blocks(case, include_trial=False)[0].text
    assert "listen with an open mind" not in text
    assert "Never give up an honest conviction" not in text
    for phrase in (
        "with a view to reaching agreement, if you can do so without violating your individual judgment",
        "Decide the case for yourself, but only after impartially considering the evidence with the other jurors",
        "Do not hesitate to re-examine your own views and change your opinion if you are convinced it is wrong",
        "do not give up your honest belief about the evidence solely because of the opinion of the other jurors, "
        "or just to return a verdict",
    ):
        assert phrase in text, phrase


def test_report_rules_in_trial_prefix_too(case):
    blocks = base_blocks(case, include_trial=True)
    assert _report_section(case) in blocks[0].text


def test_position_prompts_ask_reason_first(case):
    for text in (
        gut_prompt(),
        evidence_prompt(),
        argument_prompt(case, ["P1"], **UPD),
        speaker_prompt(1, STANDINGS, RECENT, seat=4, **UPD),
        listener_prompt(1, STANDINGS, RECENT, seat=1, speaker_seats=[4], **UPD),
    ):
        assert "First give your reason, then your verdict" in text


def test_update_prompts_end_with_previous_position(case):
    for text, before in (
        (argument_prompt(case, ["D3", "P2"], **UPD), "this argument"),
        (speaker_prompt(2, STANDINGS, RECENT, seat=9, **UPD), "this round"),
        (listener_prompt(2, STANDINGS, RECENT, seat=1, speaker_seats=[4], **UPD), "this round"),
    ):
        tail = (
            f"Your position before {before} was: verdict B, leaning +35, confidence 62. "
            'Your reason then: "Reckless, but I can\'t see malice."\n'
        )
        assert tail in text
        assert "Report your updated position; it may stay the same." in text
        assert text.endswith(persuadability_note(50))
        # the per-juror part comes last, after everything shared between jurors
        assert text.index(tail) > text.index("First give your reason")
    arg = argument_prompt(case, ["D3", "P2"], **UPD)
    assert "Has this argument changed it?" in arg
    assert arg.index("[P2]") < arg.index("Your position before this argument")


def test_previous_position_values_vary(case):
    text = argument_prompt(
        case, ["P1"], previous=Position(verdict="C", leaning=-7, confidence=3, reason=""), persuadability=50
    )
    assert "verdict C, leaning -7, confidence 3. Your reason then: (none given)" in text
    zero = argument_prompt(case, ["P1"], previous=Position("A", 0, 50, "x"), persuadability=50)
    assert "leaning 0," in zero


def test_persuadability_line_by_band(case):
    low, mid, high = (persuadability_note(x) for x in (0, 50, 100))
    assert len({low, mid, high}) == 3
    assert persuadability_note(BAND_LOW_MAX) == low and persuadability_note(BAND_LOW_MAX + 1) == mid
    assert persuadability_note(BAND_MID_MAX) == mid and persuadability_note(BAND_MID_MAX + 1) == high
    assert "hard to move" in low and "something concrete" in low and "small shifts" in low
    assert "good reason, not because of pressure" in mid
    assert "open to persuasion" in high
    for note in (low, mid, high):  # neutral about direction
        assert not re.search(r"guilty|acquit|convict|prosecution|defense", note, re.IGNORECASE)
    for p, note in ((10, low), (50, mid), (90, high)):
        assert argument_prompt(case, ["P1"], previous=PREV, persuadability=p).endswith(note)
        assert speaker_prompt(1, STANDINGS, RECENT, seat=4, previous=PREV, persuadability=p).endswith(note)
        assert listener_prompt(1, STANDINGS, RECENT, seat=1, speaker_seats=[4], previous=PREV, persuadability=p).endswith(note)


def test_persuadability_not_in_base_or_persona(case):
    text = _text(system_for(case, "You are 52.", 3, include_trial=True))
    for p in (10, 50, 90):
        assert persuadability_note(p) not in text


# --- the judge's instruction --------------------------------------------------


def test_judge_instruction_closes_deliberation_prompts_after_it():
    tail = "\n\n" + judge_instruction_text(3)
    for before, after in (
        (speaker_prompt(5, STANDINGS, RECENT, seat=4, **UPD),
         speaker_prompt(5, STANDINGS, RECENT, seat=4, judge_instruction_after=3, **UPD)),
        (listener_prompt(5, STANDINGS, RECENT, seat=1, speaker_seats=[4], **UPD),
         listener_prompt(5, STANDINGS, RECENT, seat=1, speaker_seats=[4], judge_instruction_after=3, **UPD)),
    ):
        assert JUDGE_INSTRUCTION not in before
        assert after == before + tail  # only appended: everything before it is unchanged
        assert "after round 3" in tail and JUDGE_INSTRUCTION in tail


def test_judge_instruction_is_balanced_and_addressed_to_all():
    text = JUDGE_INSTRUCTION
    for phrase in (
        "You have not yet reached a verdict",
        "deliberate with a view to reaching an agreement, if you can do so without violence to your individual judgment",
        "Each of you must decide the case for yourself, but only after an impartial consideration of the evidence",
        "re-examine your own views and change your opinion if you are convinced it is wrong",
        "do not give up your honest conviction about the weight or effect of the evidence solely because of the "
        "opinion of your fellow jurors, or for the mere purpose of returning a verdict",
        "This applies to each of you equally, whatever your present view",
        "the case may have to be tried again before another jury",
    ):
        assert phrase in text, phrase
    # Not aimed at one side: no majority/minority targeting, no verdict names or codes.
    words = set(re.findall(r"[a-z]+", text.lower()))
    for word in ("minority", "majority", "guilty", "acquit", "convict"):
        assert word not in words, word
    assert not re.search(r"\b[ABC]\b", text)  # no verdict codes


def test_judge_instruction_not_in_system_blocks(case):
    for include_trial in (False, True):
        assert JUDGE_INSTRUCTION not in _text(system_for(case, "You are 52.", 3, include_trial=include_trial))


def test_models_parse():
    m = JurorMeasurement.model_validate_json(
        '{"leaning": 20, "confidence": 40, "verdict": "B", "reason": "r", "refs": ["E2"],'
        ' "question": null, "q_target": null, "influenced_by_seat": 4}'
    )
    assert m.influenced_by_seat == 4
    s = JurorStatement.model_validate_json(
        '{"text": "t", "refs": [], "leaning": -5, "confidence": 50, "verdict": "C", "reason": "r"}'
    )
    assert s.verdict == "C"
