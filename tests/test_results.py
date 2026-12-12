import json
import re
from pathlib import Path

import pytest

from engine.results import (
    SCHEMA_VERSION,
    JurorRecord,
    Measurement,
    RunRecord,
    append_run,
    check_measurement,
    check_run,
    derived_deltas,
    mark_invalid,
    read_runs,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

OPTIONAL_MEASUREMENT_KEYS = {"pos", "round", "question", "q_target", "influenced_by", "valid", "error"}


def doc_example() -> dict:
    """The expanded record from RESULTS_SCHEMA.md, so the models stay tied to the doc."""
    text = (REPO_ROOT / "RESULTS_SCHEMA.md").read_text(encoding="utf-8")
    block = re.search(r"```json\n(.*?)```", text, re.S).group(1)
    return json.loads(block)


def m(phase, trigger, leaning, verdict, **kw) -> dict:
    return {"phase": phase, "trigger": trigger, "leaning": leaning, "confidence": kw.pop("confidence", 50),
            "verdict": verdict, "reason": "…", "refs": kw.pop("refs", []), **kw}


def valid_run() -> RunRecord:
    """The doc example expanded to a consistent 3-juror run: gut, trial, 2 arguments, 1 round.

    Jury agrees on B after round 1, so stop_reason is unanimous and final_verdict is B.
    """
    return RunRecord.model_validate({
        "run_id": "run-007", "seed": 7, "case_id": "night_knock", "mock": True,
        "jury_size": 3, "decision_rule": "unanimous",
        "argument_order": ["D3", "P2"], "arguments_removed": [], "wildcards": [],
        "speaker_rule": {"threshold": 60, "per_side": 1, "swing": 0},
        "max_rounds": 6, "rounds_used": 1, "stop_reason": "unanimous", "final_verdict": "B",
        "model_juror": "mock", "prompt_version": "v1",
        "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "duration_s": 0.0,
        "jurors": [
            {"resident_id": "BV-00417", "seat": 1, "foreperson": True, "persuadability": 35,
             "assertiveness": 70, "role": "speaker_guilty", "measurements": [
                 m("gut", "packet", 20, "B", confidence=40),
                 m("evidence", "trial", 30, "B", refs=["E2"]),
                 m("argument", "D3", 25, "B", pos=1),
                 m("argument", "P2", 65, "A", pos=2, refs=["E5"],
                   question="Was the porch light on?", q_target="F4"),
                 m("deliberation", "t-01", 40, "B", round=1, refs=["F5"]),
             ]},
            {"resident_id": "BV-08812", "seat": 2, "foreperson": False, "persuadability": 50,
             "assertiveness": 80, "role": "speaker_not_guilty", "measurements": [
                 m("gut", "packet", -10, "B"),
                 m("evidence", "trial", -30, "C"),
                 m("argument", "D3", -70, "C", pos=1),
                 m("argument", "P2", -62, "C", pos=2),
                 m("deliberation", "t-02", -5, "B", round=1),
             ]},
            {"resident_id": "BV-11111", "seat": 3, "foreperson": False, "persuadability": 60,
             "assertiveness": 30, "role": "listener", "measurements": [
                 m("gut", "packet", 0, "B"),
                 m("evidence", "trial", 10, "B"),
                 m("argument", "D3", -10, "B", pos=1),
                 m("argument", "P2", 5, "B", pos=2),
                 m("deliberation", "t-02", 0, "B", round=1, influenced_by="BV-08812"),
             ]},
        ],
        "turns": [
            {"turn_id": "t-01", "round": 1, "speaker_id": "BV-00417", "text": "…", "refs": ["P2"]},
            {"turn_id": "t-02", "round": 1, "speaker_id": "BV-08812", "text": "…", "refs": ["D1", "F5"]},
        ],
    })


def juror(run: RunRecord, resident_id: str) -> JurorRecord:
    return next(j for j in run.jurors if j.resident_id == resident_id)


def assert_problem(run: RunRecord, fragment: str) -> None:
    problems = check_run(run)
    assert any(fragment in p for p in problems), problems


# Serialisation

def test_doc_example_round_trips_exactly():
    data = doc_example()
    run = RunRecord.model_validate(data)
    assert json.loads(run.to_json_line()) == data
    assert list(json.loads(run.to_json_line())) == list(data)  # same key order as the doc


def test_schema_version_default():
    data = valid_run().model_dump()
    del data["schema_version"]
    assert RunRecord.model_validate(data).schema_version == SCHEMA_VERSION == "1.1"


def test_to_json_line_omits_unset_optionals_keeps_required():
    line = valid_run().to_json_line()
    assert "\n" not in line and "null" not in line
    data = json.loads(line)
    assert data["schema_version"] == "1.1"
    gut, evidence, d3, p2, delib = data["jurors"][0]["measurements"]
    assert not OPTIONAL_MEASUREMENT_KEYS & set(gut)
    assert set(gut) == {"phase", "trigger", "leaning", "confidence", "verdict", "reason", "refs"}
    assert gut["refs"] == []  # empty but required: kept
    assert d3["pos"] == 1 and "round" not in d3 and "question" not in d3
    assert p2["question"] == "Was the porch light on?" and p2["q_target"] == "F4"
    assert delib["round"] == 1 and "influenced_by" not in delib
    assert data["jurors"][2]["measurements"][-1]["influenced_by"] == "BV-08812"
    assert "excluded_reason" not in data["jurors"][0]
    for key in ("arguments_removed", "wildcards", "speaker_rule", "max_rounds", "rounds_used",
                "stop_reason", "final_verdict", "tokens_in", "cost_usd", "mock", "turns"):
        assert key in data


def test_append_and_read_round_trip(tmp_path):
    path = tmp_path / "nested" / "results" / "runs.jsonl"
    first = valid_run()
    second = valid_run()
    second.run_id = "run-008"
    append_run(path, first)
    append_run(path, second)
    raw = path.read_text(encoding="utf-8")
    assert raw.endswith("\n") and raw.count("\n") == 2
    assert "…" in raw  # written as UTF-8, not escaped
    assert read_runs(path) == [first, second]


def test_read_runs_reports_line_number(tmp_path):
    path = tmp_path / "runs.jsonl"
    append_run(path, valid_run())
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\n{not json\n")
    with pytest.raises(ValueError, match=r"runs\.jsonl:3: invalid JSON"):
        read_runs(path)


def test_read_runs_rejects_bad_record_and_old_version(tmp_path):
    path = tmp_path / "runs.jsonl"
    data = json.loads(valid_run().to_json_line())
    del data["run_id"]
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"(?s)runs\.jsonl:1: .*run_id"):
        read_runs(path)
    data = json.loads(valid_run().to_json_line())
    data["schema_version"] = "1.0"
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"runs\.jsonl:1: schema_version '1.0'"):
        read_runs(path)


def test_models_accept_out_of_range_llm_values():
    meas = Measurement.model_validate(m("gut", "packet", 150, "D", confidence=-5))
    assert meas.leaning == 150 and meas.verdict == "D"


def test_unknown_key_rejected():
    data = m("gut", "packet", 0, "B")
    data["leanign"] = 3
    with pytest.raises(ValueError):
        Measurement.model_validate(data)


# Checks

def test_valid_run_has_no_problems():
    assert check_run(valid_run()) == []


def test_check_measurement_ranges_and_codes():
    problems = check_measurement(Measurement.model_validate(m("gut", "packet", 150, "D", confidence=101)))
    assert any("leaning 150" in p for p in problems)
    assert any("confidence 101" in p for p in problems)
    assert any("'D'" in p for p in problems)
    assert check_measurement(Measurement.model_validate(m("gut", "packet", 85, "C")))  # +80 with C


def test_catches_leaning_out_of_range():
    run = valid_run()
    juror(run, "BV-11111").measurements[2].leaning = 150
    assert_problem(run, "juror BV-11111 measurement 2 (argument D3): leaning 150 out of range")


def test_catches_bad_verdict():
    run = valid_run()
    juror(run, "BV-11111").measurements[1].verdict = "D"
    assert_problem(run, "verdict 'D' not one of A/B/C")


def test_catches_missing_evidence():
    run = valid_run()
    del juror(run, "BV-11111").measurements[1]
    assert_problem(run, "second measurement is argument, expected evidence")


def test_catches_duplicate_argument_measurement():
    run = valid_run()
    ms = juror(run, "BV-11111").measurements
    ms.insert(4, ms[3].model_copy())
    assert_problem(run, "duplicate argument measurement for P2")


def test_catches_missing_argument_and_wrong_pos():
    run = valid_run()
    ms = juror(run, "BV-11111").measurements
    del ms[3]
    ms[2].pos = 2
    assert_problem(run, "juror BV-11111: no argument measurement for P2")
    assert_problem(run, "pos 2 but D3 is at position 1")


def test_catches_influenced_by_self():
    run = valid_run()
    juror(run, "BV-11111").measurements[-1].influenced_by = "BV-11111"
    assert_problem(run, "influenced_by is the juror themself")


def test_catches_influenced_by_non_speaker():
    run = valid_run()
    juror(run, "BV-00417").measurements[-1].influenced_by = "BV-11111"  # a listener
    assert_problem(run, "influenced_by 'BV-11111' is not a speaker")


def test_catches_wrong_final_verdict():
    run = valid_run()
    run.final_verdict = "A"
    assert_problem(run, "final_verdict 'A' but unanimous on last verdicts gives 'B'")


def test_catches_rounds_used_over_max():
    run = valid_run()
    run.max_rounds = 0
    assert_problem(run, "rounds_used 1 > max_rounds 0")


def test_catches_unanimous_stop_with_split_verdicts():
    run = valid_run()
    juror(run, "BV-11111").measurements[-1].verdict = "C"
    run.final_verdict = "hung"
    problems = check_run(run)
    assert any("stop_reason unanimous but last verdicts are split" in p for p in problems), problems
    assert not any("final_verdict" in p for p in problems)


def test_catches_turn_problems():
    run = valid_run()
    run.turns[1].turn_id = "t-01"
    run.turns[0].speaker_id = "BV-99999"
    assert_problem(run, "duplicate turn_id: t-01")
    assert_problem(run, "speaker_id 'BV-99999' is not a seated juror")


def test_majority_rule_final_verdict():
    run = valid_run()
    run.decision_rule = "majority_2"
    juror(run, "BV-11111").measurements[-1].verdict = "C"
    run.stop_reason = "max_rounds"
    run.max_rounds = 1
    assert check_run(run) == []  # two B votes meet majority_2


# mark_invalid

def test_mark_invalid_flags_and_keeps_row():
    run = valid_run()
    ms = juror(run, "BV-11111").measurements
    ms[2].leaning = 150
    out = mark_invalid(run)
    assert out is run
    assert len(ms) == 5 and ms[2].leaning == 150
    assert ms[2].valid is False and "leaning 150 out of range" in ms[2].error
    assert all(x.valid is None and x.error is None for i, x in enumerate(ms) if i != 2)
    data = json.loads(run.to_json_line())
    bad = data["jurors"][2]["measurements"][2]
    assert bad["valid"] is False and "error" in bad
    assert "valid" not in data["jurors"][2]["measurements"][1]


def test_mark_invalid_leaves_valid_run_untouched():
    run = valid_run()
    before = run.to_json_line()
    assert mark_invalid(run).to_json_line() == before


# derived_deltas

def test_derived_deltas():
    j = JurorRecord.model_validate({
        "resident_id": "BV-1", "seat": 1, "foreperson": False, "persuadability": 50,
        "assertiveness": 50, "role": "listener", "measurements": [
            m("gut", "packet", 20, "B"),
            m("evidence", "trial", 30, "B"),
            m("argument", "P2", 45, "B", pos=1),
            m("deliberation", "t-04", 30, "B", round=1),
        ]})
    assert derived_deltas(j) == [("trial", 10), ("P2", 15), ("t-04", -15)]


def test_derived_deltas_short():
    j = JurorRecord(resident_id="BV-1", seat=1, foreperson=False, persuadability=0,
                    assertiveness=0, role="listener", excluded_reason="limited_english")
    assert derived_deltas(j) == []
