import json
import re
from pathlib import Path

import pytest

from engine.case import Case, load_case
from engine.prompts import (
    Block,
    JurorMeasurement,
    JurorStatement,
    SpokenTurn,
    Standing,
    argument_prompt,
    base_blocks,
    evidence_prompt,
    gut_prompt,
    listener_prompt,
    persona_block,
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
    text = argument_prompt(case, ["D3", "P2"])
    assert text.index("[D3]") < text.index("[P2]")
    assert case.argument("D3").text in text and case.argument("P2").text in text
    assert 'just heard [P2]' in text
    found = set(re.findall(r"\b[PD]\d+\b", text))
    assert found == {"D3", "P2"}


def test_argument_prompt_rejects_bad_input(case):
    with pytest.raises(ValueError):
        argument_prompt(case, [])
    with pytest.raises(KeyError):
        argument_prompt(case, ["P99"])


def test_speaker_prompt_has_context(case):
    text = speaker_prompt(2, STANDINGS, RECENT, seat=9)
    for s in STANDINGS:
        assert f"Juror {s.seat}" in text and s.reason in text
    assert "leaning +70" in text and "leaning -60" in text
    for t in RECENT:
        assert f"Juror {t.seat}: {t.text}" in text
    assert "round 2" in text.lower()
    assert "Juror 9 (you)" in text


def test_listener_prompt_lists_speakers(case):
    text = listener_prompt(2, STANDINGS, RECENT, seat=1, speaker_seats=[4, 9])
    for s in STANDINGS:
        assert s.reason in text
    for t in RECENT:
        assert f"Juror {t.seat}: {t.text}" in text
    assert "Juror 4, Juror 9" in text
    assert "influenced_by_seat" in text


def test_empty_recent_turns():
    text = speaker_prompt(1, STANDINGS, [], seat=4)
    assert "Nobody has spoken yet" in text


def _all_prompt_text(case: Case) -> str:
    return "\n".join(
        [
            _text(base_blocks(case, include_trial=False)),
            _text(base_blocks(case, include_trial=True, wildcards_admitted=["X6"])),
            gut_prompt(),
            evidence_prompt(),
            argument_prompt(case, [a.id for a in case.arguments]),
            speaker_prompt(1, STANDINGS, RECENT, seat=4),
            listener_prompt(1, STANDINGS, RECENT, seat=1, speaker_seats=[4]),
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
        "-100: certain he is not guilty",
        "-60: fairly sure he is not guilty",
        "-25: leaning toward not guilty, but unsure",
        "0: genuinely torn",
        "+25: leaning toward a guilty verdict, but unsure",
        "+60: fairly sure he is guilty of something",
        "+100: certain he is guilty of murder in the second degree",
    ):
        assert anchor in section, anchor
    assert "not just round numbers" in section
    assert "recklessness but not of malice would choose B with a moderate positive leaning" in section
    assert "C goes with a negative leaning" in section
    assert (
        "Your position should reflect your own life, values and reading of the evidence. "
        "Different jurors can reasonably reach very different numbers."
    ) in section


def test_report_rules_in_trial_prefix_too(case):
    blocks = base_blocks(case, include_trial=True)
    assert _report_section(case) in blocks[0].text


def test_position_prompts_ask_reason_first(case):
    for text in (
        gut_prompt(),
        evidence_prompt(),
        argument_prompt(case, ["P1"]),
        speaker_prompt(1, STANDINGS, RECENT, seat=4),
        listener_prompt(1, STANDINGS, RECENT, seat=1, speaker_seats=[4]),
    ):
        assert "First give your reason, then your verdict" in text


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
