import random
from collections import Counter

import pytest

from engine.rules import (
    CONTINUE,
    GIVE_INSTRUCTION,
    STOP,
    SpeakerPick,
    Step,
    assign_roles,
    deliberation_step,
    final_verdict,
    is_stalemate,
    is_unanimous,
    parse_rule,
    pick_speakers,
    round1_role,
    stop_reason_after_round,
)
from engine.settings import DeliberationSettings, load_settings

SETTINGS = DeliberationSettings(stalemate_rounds=2)  # 12 jurors, unanimous, 6 rounds, stalemate 2 (default is 3), threshold 60, 2/side, 1 swing


# parse_rule

def test_parse_rule_unanimous():
    assert parse_rule("unanimous", 12) == 12


def test_parse_rule_majority():
    assert parse_rule("majority_10", 12) == 10


@pytest.mark.parametrize("rule", ["", "majority", "majority_", "majority_x", "Unanimous", "supermajority_10", "majority_-1"])
def test_parse_rule_invalid_strings(rule):
    with pytest.raises(ValueError):
        parse_rule(rule, 12)


@pytest.mark.parametrize("rule", ["majority_13", "majority_0"])
def test_parse_rule_out_of_range(rule):
    with pytest.raises(ValueError):
        parse_rule(rule, 12)


# final_verdict

def test_final_verdict_unanimous_a():
    assert final_verdict(["A"] * 12, "unanimous", 12) == "A"


def test_final_verdict_11_1_unanimous_is_hung():
    assert final_verdict(["C"] * 11 + ["B"], "unanimous", 12) == "hung"


def test_final_verdict_10_2_majority_10():
    assert final_verdict(["B"] * 10 + ["A", "C"], "majority_10", 12) == "B"


def test_final_verdict_9_3_majority_10_is_hung():
    assert final_verdict(["B"] * 9 + ["A"] * 3, "majority_10", 12) == "hung"


@pytest.mark.parametrize("bad", ["D", "a", "hung", "", None])
def test_final_verdict_invalid_code_raises(bad):
    with pytest.raises(ValueError):
        final_verdict(["A"] * 11 + [bad], "unanimous", 12)


def test_is_unanimous():
    assert is_unanimous(["C", "C"])
    assert not is_unanimous(["C", "B"])
    assert not is_unanimous([])


# stop_reason_after_round

SPLIT = ["C"] * 11 + ["A"]


def changing(rounds: int) -> list[list[str]]:
    """History rounds 0..rounds where juror 0 flips every round, so it never stalls."""
    return [["A" if r % 2 else "C"] + ["C"] * 10 + ["A"] for r in range(rounds + 1)]


def test_stop_unanimous_early():
    assert stop_reason_after_round(2, [SPLIT, SPLIT, ["C"] * 12], SETTINGS) == "unanimous"


def test_stop_unanimous_at_round_1():
    assert stop_reason_after_round(1, [SPLIT, ["C"] * 12], SETTINGS) == "unanimous"


def test_stop_max_rounds():
    assert stop_reason_after_round(6, changing(6), SETTINGS) == "max_rounds"


def test_stop_none_when_split_and_changing_before_max():
    assert stop_reason_after_round(3, changing(3), SETTINGS) is None


def test_stop_unanimous_has_priority_over_stalemate_and_max():
    history = [["A"] * 12] * 7
    assert stop_reason_after_round(6, history, SETTINGS) == "unanimous"
    assert stop_reason_after_round(2, history[:3], SETTINGS) == "unanimous"


def test_stop_when_unanimous_false_ignores_unanimity():
    s = DeliberationSettings(stop_when_unanimous=False, stalemate_rounds=0)
    assert stop_reason_after_round(2, [SPLIT, ["A"] * 12, ["A"] * 12], s) is None
    assert stop_reason_after_round(6, [SPLIT] + [["A"] * 12] * 6, s) == "max_rounds"


def test_stalemate_after_two_unchanged_rounds():
    assert stop_reason_after_round(2, [SPLIT] * 3, SETTINGS) == "stalemate"


def test_stalemate_needs_round_at_least_stalemate_rounds():
    # One round with no change is not enough for stalemate_rounds = 2.
    assert stop_reason_after_round(1, [SPLIT, SPLIT], SETTINGS) is None


def test_stalemate_resets_after_a_change():
    other = ["B"] + SPLIT[1:]
    history = [SPLIT, SPLIT, other, other]  # changed in round 2, unchanged in round 3
    assert stop_reason_after_round(2, history, SETTINGS) is None
    assert stop_reason_after_round(3, history, SETTINGS) is None
    assert stop_reason_after_round(4, history + [other], SETTINGS) == "stalemate"


def test_stalemate_has_priority_over_max_rounds():
    s = DeliberationSettings(max_rounds=2, stalemate_rounds=2)
    assert stop_reason_after_round(2, [SPLIT] * 3, s) == "stalemate"


def test_stalemate_rounds_zero_disables():
    s = DeliberationSettings(stalemate_rounds=0)
    assert stop_reason_after_round(3, [SPLIT] * 4, s) is None
    assert stop_reason_after_round(6, [SPLIT] * 7, s) == "max_rounds"


def test_stalemate_with_mapping_history():
    a = {"j1": "A", "j2": "C"}
    assert is_stalemate(2, [a, dict(a), dict(reversed(list(a.items())))], 2)
    assert not is_stalemate(2, [a, a, {"j1": "C", "j2": "C"}], 2)


# deliberation_step (the judge's instruction)

JUDGE = DeliberationSettings(max_rounds=9, stalemate_rounds=3, judge_instruction=True, instruction_by_round=6)
SPLIT_B = ["A"] * 7 + ["C"] * 4 + ["B"]  # a different split, to make a verdict change


def steps(history, settings=JUDGE):
    """Run deliberation_step round by round, as run_jury does: (instruction round, stop round, reason)."""
    instruction = None
    for r in range(1, len(history)):
        step = deliberation_step(r, history, settings, instruction)
        if step.action == GIVE_INSTRUCTION:
            instruction = r
        elif step.action == STOP:
            return instruction, r, step.stop_reason
    return instruction, None, None


def test_step_stalemate_gives_instruction_then_continues():
    history = [SPLIT] * 4
    assert deliberation_step(3, history, JUDGE, None) == Step(GIVE_INSTRUCTION)
    assert deliberation_step(3, history, JUDGE, None).stop_reason is None
    # Unchanged since the instruction, but not yet for stalemate_rounds rounds after it.
    assert deliberation_step(4, [SPLIT] * 5, JUDGE, 3) == Step(CONTINUE)


def test_step_post_instruction_stalemate_needs_stalemate_rounds_after_it():
    history = [SPLIT] * 10
    assert deliberation_step(5, history, JUDGE, 3) == Step(CONTINUE)
    assert deliberation_step(6, history, JUDGE, 3) == Step(STOP, "stalemate")
    assert steps([SPLIT] * 10) == (3, 6, "stalemate")
    # A change after the instruction restarts the count.
    history = [SPLIT] * 4 + [SPLIT_B] * 6
    assert steps(history) == (3, 7, "stalemate")


def test_step_instruction_by_round_without_stalemate():
    history = changing(9)  # never stalls
    assert deliberation_step(5, history, JUDGE, None) == Step(CONTINUE)
    assert deliberation_step(6, history, JUDGE, None) == Step(GIVE_INSTRUCTION)
    assert steps(history) == (6, 9, "max_rounds")


def test_step_unanimity_wins():
    assert deliberation_step(3, [SPLIT, ["B"] * 12, ["B"] * 12, ["B"] * 12], JUDGE, None) == Step(STOP, "unanimous")
    assert deliberation_step(6, changing(5) + [["C"] * 12], JUDGE, None) == Step(STOP, "unanimous")
    # After the instruction too.
    assert steps([SPLIT] * 4 + [["C"] * 12]) == (3, 4, "unanimous")


def test_step_max_rounds_is_a_hard_stop():
    s = DeliberationSettings(max_rounds=7, stalemate_rounds=3, judge_instruction=True, instruction_by_round=6)
    assert steps(changing(7), s) == (6, 7, "max_rounds")
    # Stalemate after round 5 -> instruction; another would need round 8, past max_rounds.
    history = changing(2) + [changing(2)[2]] * 5
    assert steps(history, s) == (5, 7, "max_rounds")
    # Never an instruction at the last round, even if the caller skipped it before.
    assert deliberation_step(7, [SPLIT] * 8, s, None) == Step(STOP, "stalemate")


def test_step_instruction_only_once():
    with pytest.raises(ValueError):
        deliberation_step(3, [SPLIT] * 4, JUDGE, 3)
    with pytest.raises(ValueError):
        deliberation_step(3, [SPLIT] * 4, JUDGE, 0)
    # Given already: a stalemate counted from the instruction stops, no second instruction.
    assert deliberation_step(9, [SPLIT] * 10, JUDGE, 6) == Step(STOP, "stalemate")


def test_step_disabled_is_the_old_stop_logic():
    old = DeliberationSettings(max_rounds=9, stalemate_rounds=3)
    histories = [[SPLIT] * 10, changing(9), [SPLIT] * 3 + [["C"] * 12], changing(2) + [SPLIT] * 8]
    for history in histories:
        for r in range(1, len(history)):
            reason = stop_reason_after_round(r, history, old)
            expected = Step(STOP, reason) if reason else Step(CONTINUE)
            assert deliberation_step(r, history, old, None) == expected
    assert steps([SPLIT] * 10, old) == (None, 3, "stalemate")


def test_step_no_instruction_when_the_rule_gives_a_verdict():
    s = DeliberationSettings(decision_rule="majority_10", max_rounds=9, judge_instruction=True,
                             instruction_by_round=6)
    ten_two = ["B"] * 10 + ["C"] * 2
    assert steps([ten_two] * 10, s) == (None, 3, "stalemate")
    seven_five = ["A"] * 7 + ["C"] * 5  # hung under majority_10
    assert steps([seven_five] * 10, s) == (3, 6, "stalemate")


def test_step_stalemate_off_uses_instruction_by_round():
    s = DeliberationSettings(max_rounds=9, stalemate_rounds=0, judge_instruction=True, instruction_by_round=6)
    assert steps([SPLIT] * 10, s) == (6, 9, "max_rounds")


def test_stop_reason_needs_full_history():
    with pytest.raises(ValueError):
        stop_reason_after_round(3, [SPLIT, SPLIT], SETTINGS)


# pick_speakers

def standings_7_5() -> dict[str, tuple[int, int, str]]:
    """j01..j07 vote A, j08..j12 vote C; j06 is the least sure."""
    out = {f"j{i:02d}": (70, 60 + i, "A") for i in range(1, 8)}
    out.update({f"j{i:02d}": (-70, 60 + i, "C") for i in range(8, 13)})
    out["j06"] = (35, 20, "A")
    return out


ASSERT_12 = {f"j{i:02d}": 50 for i in range(1, 13)}


def pick(standings, turns=None, last=frozenset(), assertiveness=None, settings=SETTINGS, seed=1):
    return pick_speakers(standings, turns or {}, set(last), assertiveness or ASSERT_12, settings, random.Random(seed))


def test_pick_speakers_returns_pick():
    p = pick(standings_7_5())
    assert isinstance(p, SpeakerPick)
    assert len(p.speakers) == 5  # 2 x per_side + 1 swing
    assert len(set(p.speakers)) == 5
    assert p.swing == {"j06"}  # lowest confidence of the rest
    verdicts = Counter(standings_7_5()[j][2] for j in p.speakers if j not in p.swing)
    assert verdicts == {"A": 2, "C": 2}


def test_pick_speakers_rotates_over_rounds():
    standings = standings_7_5()
    turns: Counter[str] = Counter()
    last: frozenset[str] = frozenset()
    rng = random.Random(5)
    rounds = []
    for _ in range(3):
        p = pick_speakers(standings, turns, set(last), ASSERT_12, SETTINGS, rng)
        assert len(p.speakers) == len(set(p.speakers))  # nobody twice in a round
        assert any(standings[j][2] == "C" for j in p.speakers)  # the minority is heard
        group_picks = [j for j in p.speakers if j not in p.swing]
        assert not set(group_picks) & set(last)  # group speakers rotate out
        rounds.append(set(p.speakers))
        turns.update(p.speakers)
        last = frozenset(p.speakers)
    assert rounds[0] != rounds[1] != rounds[2]
    # Everybody in the 5-strong C group has spoken by round 3 (2 per round).
    assert {f"j{i:02d}" for i in range(8, 13)} <= set(turns)


def test_pick_speakers_minority_always_heard():
    rng = random.Random(3)
    for _ in range(200):
        n = rng.randint(1, 12)
        standings = {f"j{i:02d}": (rng.randint(-100, 100), rng.randint(0, 100), rng.choice("ABC")) for i in range(n)}
        p = pick(standings, seed=rng.random())
        assert len(p.speakers) == len(set(p.speakers)) == min(n, 5)
        present = {v for _, _, v in standings.values()}
        assert present <= {standings[j][2] for j in p.speakers if j not in p.swing}


def test_pick_speakers_three_groups():
    standings = {f"a{i}": (80, 70, "A") for i in range(7)}
    standings |= {"b0": (20, 70, "B")}
    standings |= {f"c{i}": (-80, 70, "C") for i in range(4)}
    p = pick(standings, assertiveness={})
    groups = Counter(standings[j][2] for j in p.speakers if j not in p.swing)
    # Each group once (B, C, A), then the 4th slot goes to the smallest group with
    # candidates left: B has none, so C.
    assert groups == {"A": 1, "B": 1, "C": 2}


def test_pick_speakers_candidate_order():
    standings = {j: (80, 70, "A") for j in ("x", "y", "z", "w")}
    standings["m"] = (-80, 70, "C")
    s = DeliberationSettings(speakers_per_side=1, swing_speakers=0)
    # Fewest turns wins first.
    assert "w" in pick(standings, {"x": 1, "y": 1, "z": 1}, settings=s, assertiveness={}).speakers
    # Then: did not speak last round.
    p = pick(standings, {"x": 1, "y": 1, "z": 1, "w": 1}, last={"x", "y", "w"}, settings=s, assertiveness={})
    assert "z" in p.speakers
    # Then: higher assertiveness.
    p = pick(standings, settings=s, assertiveness={"x": 10, "y": 90, "z": 50, "w": 50})
    assert "y" in p.speakers


def test_pick_speakers_swing_order():
    standings = {"a": (80, 90, "A"), "c": (-80, 90, "C"),
                 "s1": (40, 30, "A"), "s2": (-10, 30, "C"), "s3": (5, 30, "A"), "s4": (0, 30, "C")}
    s = DeliberationSettings(speakers_per_side=1, swing_speakers=1)
    turns = {"s1": 1, "s2": 1, "s3": 1, "s4": 1}
    # Lowest confidence ties; leaning closest to 0 wins.
    assert pick(standings, turns, settings=s).swing == {"s4"}
    # Same confidence and |leaning|: the one who did not speak last round.
    standings["s3"] = (0, 30, "A")
    assert pick(standings, turns, last={"s4"}, settings=s).swing == {"s3"}
    # Lowest confidence beats closeness to 0.
    standings["s1"] = (40, 10, "A")
    assert pick(standings, turns, settings=s).swing == {"s1"}
    # Least-heard comes first: once s1 has spoken more, a surer juror with fewer turns wins.
    assert pick(standings, {**turns, "s1": 2}, last={"s3"}, settings=s).swing == {"s4"}


def test_pick_speakers_speaking_order():
    standings = standings_7_5()
    p = pick(standings, assertiveness={f"j{i:02d}": i * 5 for i in range(1, 13)})
    assertive = [int(j[1:]) * 5 for j in p.speakers]
    assert assertive == sorted(assertive, reverse=True)
    # Equal assertiveness: fewest turns, then id.
    same = {j: 50 for j in standings}
    p = pick(standings, assertiveness=same)
    assert list(p.speakers) == sorted(p.speakers)


def test_pick_speakers_deterministic_and_order_independent():
    standings = {f"j{i:02d}": (0, 50, "AC"[i % 2]) for i in range(12)}  # pure rng ties
    a = pick(standings, seed=7)
    b = pick(dict(reversed(list(standings.items()))), seed=7)
    assert a == b
    assert any(pick(standings, seed=s) != a for s in range(8, 20))


def test_pick_speakers_small_and_one_sided():
    assert pick({"a": (80, 50, "A"), "b": (70, 50, "A")}).speakers in (("a", "b"), ("b", "a"))
    assert pick({}).speakers == ()
    one_sided = {f"j{i:02d}": (-60, 50 + i, "C") for i in range(12)}
    p = pick(one_sided)
    assert len(p.speakers) == 5 and len(p.swing) == 1
    none = pick(one_sided, settings=DeliberationSettings(speakers_per_side=0, swing_speakers=0))
    assert none.speakers == ()


def test_round1_role():
    standings = {"g": (70, 50, "A"), "b": (20, 50, "B"), "n": (-70, 50, "C"), "s": (0, 10, "C"), "l": (5, 60, "A")}
    p = SpeakerPick(speakers=("g", "b", "n", "s"), swing=frozenset({"s"}))
    assert [round1_role(j, p, standings) for j in "gbnsl"] == [
        "speaker_guilty", "speaker_guilty", "speaker_not_guilty", "swing", "listener"]


# assign_roles

MIXED = {
    "j01": (90, 80),
    "j02": (75, 70),
    "j03": (65, 60),
    "j04": (40, 50),
    "j05": (10, 40),
    "j06": (-3, 20),  # closest to 0 -> swing
    "j07": (-20, 50),
    "j08": (-45, 60),
    "j09": (-62, 70),
    "j10": (-80, 75),
    "j11": (-95, 90),
    "j12": (30, 30),
}


def _count(roles, role):
    return sorted(j for j, r in roles.items() if r == role)


def test_assign_roles_mixed_jury():
    roles = assign_roles(MIXED, SETTINGS, random.Random(1))
    assert _count(roles, "speaker_guilty") == ["j01", "j02"]
    assert _count(roles, "speaker_not_guilty") == ["j10", "j11"]
    assert _count(roles, "swing") == ["j06"]
    assert len(_count(roles, "listener")) == 7


def test_assign_roles_one_sided_jury_fills_other_side():
    # Everyone leans not guilty; nobody reaches +60.
    jury = {f"j{i:02d}": (-90 + i * 5, 50) for i in range(12)}  # -90 .. -35
    roles = assign_roles(jury, SETTINGS, random.Random(1))
    assert _count(roles, "speaker_not_guilty") == ["j00", "j01"]
    # Least not-guilty juror (-35) speaks for the guilty side.
    assert _count(roles, "speaker_guilty") == ["j11"]
    # Swing is the closest-to-zero juror still unused (-40).
    assert _count(roles, "swing") == ["j10"]
    assert len(_count(roles, "listener")) == 8


def test_assign_roles_tiny_jury_no_double_roles():
    jury = {"a": (80, 50), "b": (70, 50)}
    roles = assign_roles(jury, SETTINGS, random.Random(0))
    assert roles == {"a": "speaker_guilty", "b": "speaker_guilty"}


def test_assign_roles_deterministic_with_ties():
    jury = {f"j{i:02d}": (0, 50) for i in range(12)}  # all identical: pure rng ties
    a = assign_roles(jury, SETTINGS, random.Random(7))
    b = assign_roles(dict(reversed(list(jury.items()))), SETTINGS, random.Random(7))
    assert a == b
    assert len(_count(a, "speaker_guilty")) == 1
    assert len(_count(a, "speaker_not_guilty")) == 1
    assert len(_count(a, "swing")) == 1
    # Different seeds should (for this seed pair) pick differently.
    assert any(assign_roles(jury, SETTINGS, random.Random(s)) != a for s in range(8, 20))


def test_assign_roles_one_role_each():
    rng = random.Random(3)
    for _ in range(200):
        jury = {f"j{i:02d}": (rng.randint(-100, 100), rng.randint(0, 100)) for i in range(12)}
        roles = assign_roles(jury, SETTINGS, random.Random(rng.random()))
        assert set(roles) == set(jury)
        assert len(_count(roles, "swing")) == 1
        assert 1 <= len(_count(roles, "speaker_guilty")) <= 2
        assert 1 <= len(_count(roles, "speaker_not_guilty")) <= 2


# settings

def test_load_settings_real_config(monkeypatch):
    monkeypatch.delenv("JURY_CONFIG", raising=False)
    s = load_settings()
    assert s.jury_size == 12
    assert s.max_rounds == 9
    assert (s.judge_instruction, s.instruction_by_round) == (True, 6)
    assert s.stop_when_unanimous is True
    assert s.decision_rule == "unanimous"
    assert s.stalemate_rounds == 3
    assert s.speaker_rule() == {"threshold": 60, "per_side": 2, "swing": 1, "rotate": True}


def test_load_settings_env_override(monkeypatch, tmp_path):
    cfg = tmp_path / "venue.toml"
    cfg.write_text(
        "[jury]\njury_size = 6\n\n[deliberation]\nmax_rounds = 3\nstop_when_unanimous = false\n"
        "decision_rule = \"majority_5\"\nspeaker_threshold = 50\nspeakers_per_side = 1\nswing_speakers = 0\n"
        "stalemate_rounds = 0\n"
    )
    monkeypatch.setenv("JURY_CONFIG", str(cfg))
    s = load_settings()
    assert (s.jury_size, s.max_rounds, s.stop_when_unanimous, s.decision_rule) == (6, 3, False, "majority_5")
    assert s.stalemate_rounds == 0
    assert s.speaker_rule() == {"threshold": 50, "per_side": 1, "swing": 0, "rotate": True}


def test_load_settings_stalemate_default(tmp_path):
    cfg = tmp_path / "venue.toml"
    cfg.write_text("[deliberation]\nmax_rounds = 4\n")
    assert load_settings(cfg).stalemate_rounds == 3
    assert load_settings(cfg).judge_instruction is False  # off unless the config turns it on


def test_settings_defaults_unchanged():
    s = DeliberationSettings()
    assert (s.max_rounds, s.stalemate_rounds, s.judge_instruction) == (6, 3, False)


@pytest.mark.parametrize("by_round, max_rounds", [(6, 6), (7, 6), (0, 6), (1, 1)])
def test_settings_validate_instruction_by_round(by_round, max_rounds):
    with pytest.raises(ValueError, match="instruction_by_round"):
        DeliberationSettings(max_rounds=max_rounds, judge_instruction=True, instruction_by_round=by_round)
    # Only checked when the instruction is on.
    DeliberationSettings(max_rounds=max_rounds, judge_instruction=False, instruction_by_round=by_round)


@pytest.mark.parametrize(
    "kwargs",
    [{"max_rounds": 0}, {"speaker_threshold": 101}, {"speaker_threshold": -1},
     {"speakers_per_side": -1}, {"swing_speakers": -1}, {"decision_rule": "majority_13"},
     {"stalemate_rounds": -1}],
)
def test_settings_validation(kwargs):
    with pytest.raises(ValueError):
        DeliberationSettings(**kwargs)
