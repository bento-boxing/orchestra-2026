import random

import pytest

from engine.rules import (
    assign_roles,
    final_verdict,
    is_unanimous,
    parse_rule,
    stop_reason_after_round,
)
from engine.settings import DeliberationSettings, load_settings

SETTINGS = DeliberationSettings()  # 12 jurors, unanimous, 6 rounds, threshold 60, 2/side, 1 swing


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

def test_stop_unanimous_early():
    assert stop_reason_after_round(2, ["C"] * 12, SETTINGS) == "unanimous"


def test_stop_max_rounds():
    assert stop_reason_after_round(6, ["C"] * 11 + ["A"], SETTINGS) == "max_rounds"


def test_stop_none_when_split_before_max():
    assert stop_reason_after_round(3, ["C"] * 11 + ["A"], SETTINGS) is None


def test_stop_unanimous_has_priority_at_max():
    assert stop_reason_after_round(6, ["A"] * 12, SETTINGS) == "unanimous"


def test_stop_when_unanimous_false_ignores_unanimity():
    s = DeliberationSettings(stop_when_unanimous=False)
    assert stop_reason_after_round(2, ["A"] * 12, s) is None
    assert stop_reason_after_round(6, ["A"] * 12, s) == "max_rounds"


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
    assert s.max_rounds == 6
    assert s.stop_when_unanimous is True
    assert s.decision_rule == "unanimous"
    assert s.speaker_rule() == {"threshold": 60, "per_side": 2, "swing": 1}


def test_load_settings_env_override(monkeypatch, tmp_path):
    cfg = tmp_path / "venue.toml"
    cfg.write_text(
        "[jury]\njury_size = 6\n\n[deliberation]\nmax_rounds = 3\nstop_when_unanimous = false\n"
        "decision_rule = \"majority_5\"\nspeaker_threshold = 50\nspeakers_per_side = 1\nswing_speakers = 0\n"
    )
    monkeypatch.setenv("JURY_CONFIG", str(cfg))
    s = load_settings()
    assert (s.jury_size, s.max_rounds, s.stop_when_unanimous, s.decision_rule) == (6, 3, False, "majority_5")
    assert s.speaker_rule() == {"threshold": 50, "per_side": 1, "swing": 0}


@pytest.mark.parametrize(
    "kwargs",
    [{"max_rounds": 0}, {"speaker_threshold": 101}, {"speaker_threshold": -1},
     {"speakers_per_side": -1}, {"swing_speakers": -1}, {"decision_rule": "majority_13"}],
)
def test_settings_validation(kwargs):
    with pytest.raises(ValueError):
        DeliberationSettings(**kwargs)
