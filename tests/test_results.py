import json
import re
from pathlib import Path

import pytest

from engine.results import (
    SCHEMA_VERSION,
    SCHEMA_VERSIONS,
    JurorRecord,
    Measurement,
    RunRecord,
    append_run,
    check_measurement,
    check_run,
    derived_deltas,
    mark_invalid,
    read_runs,
    verdict_history,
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
        "speaker_rule": {"threshold": 60, "per_side": 1, "swing": 0, "rotate": True},
        "max_rounds": 6, "stalemate_rounds": 2, "rounds_used": 1, "stop_reason": "unanimous",
        "final_verdict": "B", "model_juror": "mock", "prompt_version": "v2",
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
    assert RunRecord.model_validate(data).schema_version == SCHEMA_VERSION == "1.3"
    assert SCHEMA_VERSIONS == ("1.2", "1.3")


def test_to_json_line_omits_unset_optionals_keeps_required():
    line = valid_run().to_json_line()
    assert "\n" not in line and "null" not in line
    data = json.loads(line)
    assert data["schema_version"] == "1.3"
    # No judge's instruction: none of the 1.3 keys are written (same keys as 1.2).
    assert not {"judge_instruction", "instruction_by_round", "judge_instruction_round"} & set(data)
    gut, evidence, d3, p2, delib = data["jurors"][0]["measurements"]
    assert not OPTIONAL_MEASUREMENT_KEYS & set(gut)
    assert set(gut) == {"phase", "trigger", "leaning", "confidence", "verdict", "reason", "refs"}
    assert gut["refs"] == []  # empty but required: kept
    assert d3["pos"] == 1 and "round" not in d3 and "question" not in d3
    assert p2["question"] == "Was the porch light on?" and p2["q_target"] == "F4"
    assert delib["round"] == 1 and "influenced_by" not in delib
    assert data["jurors"][2]["measurements"][-1]["influenced_by"] == "BV-08812"
    assert "excluded_reason" not in data["jurors"][0]
    assert data["speaker_rule"]["rotate"] is True
    for key in ("arguments_removed", "wildcards", "speaker_rule", "max_rounds", "stalemate_rounds", "rounds_used",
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
    for old in ("1.0", "1.1"):
        data = json.loads(valid_run().to_json_line())
        data["schema_version"] = old
        path.write_text(json.dumps(data) + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match=rf"runs\.jsonl:1: schema_version '{old}'"):
            read_runs(path)


def test_new_fields_required():
    for key in ("stalemate_rounds",):
        data = json.loads(valid_run().to_json_line())
        del data[key]
        with pytest.raises(ValueError):
            RunRecord.model_validate(data)
    data = json.loads(valid_run().to_json_line())
    del data["speaker_rule"]["rotate"]
    with pytest.raises(ValueError):
        RunRecord.model_validate(data)
    data = json.loads(valid_run().to_json_line())
    data["stop_reason"] = "bored"
    with pytest.raises(ValueError):
        RunRecord.model_validate(data)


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
    assert_problem(run, "influenced_by 'BV-11111' has no turn in round 1")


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


def test_round1_listener_may_speak_later():
    # v1.1 flagged a turn by a "listener"; roles are round-1 only now.
    run = valid_run()
    juror(run, "BV-08812").role = "listener"
    assert check_run(run) == []


# Rotation and stalemate (v1.2)

IDS = ["BV-00417", "BV-08812", "BV-11111"]


def multi_round_run(rounds: list[list[str]], speakers: list[list[int]], *, stop_reason: str,
                    max_rounds: int = 6, stalemate_rounds: int = 2, final: str = "hung", **judge) -> RunRecord:
    """A 3-juror run with one deliberation measurement per juror per round.

    rounds[r] = the three verdicts after round r+1 (round 0 is B, B, C);
    speakers[r] = indexes of the jurors who have a turn in round r+1, in order.
    Each juror's role is their round-1 role.
    """
    turns, trigger_for = [], {}
    for r, idxs in enumerate(speakers, start=1):
        for i in idxs:
            tid = f"t-{len(turns) + 1:02d}"
            turns.append({"turn_id": tid, "round": r, "speaker_id": IDS[i], "text": "…", "refs": []})
            trigger_for[(r, i)] = tid
    jurors = []
    for i, rid in enumerate(IDS):
        pre = "C" if i == 2 else "B"
        role = "listener"
        if i in speakers[0]:
            role = "speaker_not_guilty" if pre == "C" else "speaker_guilty"
        ms = [m("gut", "packet", 0, "B"), m("evidence", "trial", 0, "B"),
              m("argument", "D3", 0, "B", pos=1), m("argument", "P2", 0, pre, pos=2)]
        for r, verdicts in enumerate(rounds, start=1):
            last_tid = [t["turn_id"] for t in turns if t["round"] == r][-1]
            ms.append(m("deliberation", trigger_for.get((r, i), last_tid), 0, verdicts[i], round=r))
        jurors.append({"resident_id": rid, "seat": i + 1, "foreperson": False, "persuadability": 50,
                       "assertiveness": 50, "role": role, "measurements": ms})
    return RunRecord.model_validate({
        "run_id": "run-100", "seed": 1, "case_id": "night_knock", "mock": True,
        "jury_size": 3, "decision_rule": "unanimous", "argument_order": ["D3", "P2"],
        "speaker_rule": {"threshold": 60, "per_side": 1, "swing": 0, "rotate": True},
        "max_rounds": max_rounds, "stalemate_rounds": stalemate_rounds, "rounds_used": len(rounds),
        "stop_reason": stop_reason, "final_verdict": final,
        "model_juror": "mock", "prompt_version": "v2", "jurors": jurors, "turns": turns, **judge,
    })


ROTATING = [[0, 2], [1, 2], [0, 1]]  # a different pair speaks each round


def test_valid_stalemate_run():
    run = multi_round_run([["B", "B", "C"], ["B", "B", "C"]], ROTATING[:2], stop_reason="stalemate")
    assert check_run(run) == []
    assert verdict_history(run) == [{"BV-00417": "B", "BV-08812": "B", "BV-11111": "C"}] * 3


def test_valid_rotating_max_rounds_run():
    # Verdicts keep changing, so no stalemate; a round-1 listener speaks later.
    rounds = [["A", "B", "C"], ["B", "B", "C"], ["A", "B", "C"]]
    run = multi_round_run(rounds, ROTATING, stop_reason="max_rounds", max_rounds=3)
    assert check_run(run) == []
    assert juror(run, "BV-08812").role == "listener"
    assert any(t.speaker_id == "BV-08812" for t in run.turns)


def test_valid_stalemate_after_change():
    rounds = [["A", "B", "C"], ["A", "B", "C"], ["A", "B", "C"]]  # change in round 1, then stuck
    run = multi_round_run(rounds, ROTATING, stop_reason="stalemate")
    assert check_run(run) == []


def test_influenced_by_speaker_of_same_round_ok():
    run = multi_round_run([["A", "B", "C"], ["B", "B", "C"]], ROTATING[:2], stop_reason="max_rounds", max_rounds=2)
    juror(run, "BV-08812").measurements[4].influenced_by = "BV-00417"  # spoke in round 1
    juror(run, "BV-00417").measurements[5].influenced_by = "BV-08812"  # spoke in round 2
    assert check_run(run) == []


def test_catches_influenced_by_speaker_of_other_round():
    run = multi_round_run([["A", "B", "C"], ["B", "B", "C"]], ROTATING[:2], stop_reason="max_rounds", max_rounds=2)
    # BV-08812 speaks in round 2 only; pointing at them from round 1 is wrong.
    juror(run, "BV-00417").measurements[4].influenced_by = "BV-08812"
    assert_problem(run, "influenced_by 'BV-08812' has no turn in round 1")
    mark_invalid(run)
    assert juror(run, "BV-00417").measurements[4].valid is False


def test_catches_bogus_stalemate():
    rounds = [["A", "B", "C"], ["B", "B", "C"]]  # a verdict changed in each round
    run = multi_round_run(rounds, ROTATING[:2], stop_reason="stalemate")
    assert_problem(run, "stop_reason stalemate but verdicts did not stay unchanged")


def test_catches_stalemate_too_early():
    run = multi_round_run([["B", "B", "C"]], ROTATING[:1], stop_reason="stalemate")
    assert_problem(run, "stop_reason stalemate but verdicts did not stay unchanged")


def test_catches_stalemate_when_disabled():
    run = multi_round_run([["B", "B", "C"], ["B", "B", "C"]], ROTATING[:2], stop_reason="stalemate",
                          stalemate_rounds=0)
    assert_problem(run, "stop_reason stalemate")


def test_catches_run_past_stalemate():
    rounds = [["B", "B", "C"], ["B", "B", "C"], ["A", "B", "C"]]
    run = multi_round_run(rounds, ROTATING, stop_reason="max_rounds", max_rounds=3)
    assert_problem(run, "stalemate after round 2 (stalemate_rounds 2) but deliberation went on to round 3")


def test_catches_max_rounds_when_stalemate_has_priority():
    run = multi_round_run([["B", "B", "C"], ["B", "B", "C"]], ROTATING[:2], stop_reason="max_rounds", max_rounds=2)
    assert_problem(run, "stop_reason max_rounds but stalemate also held after round 2")


def test_stalemate_rounds_zero_allows_max_rounds():
    run = multi_round_run([["B", "B", "C"], ["B", "B", "C"]], ROTATING[:2], stop_reason="max_rounds",
                          max_rounds=2, stalemate_rounds=0)
    assert check_run(run) == []


def test_catches_max_rounds_before_limit():
    rounds = [["A", "B", "C"], ["B", "B", "C"]]
    run = multi_round_run(rounds, ROTATING[:2], stop_reason="max_rounds", max_rounds=6)
    assert_problem(run, "stop_reason max_rounds but rounds_used 2 != max_rounds 6")


# 1.3: the judge's instruction

SPLIT3 = ["B", "B", "C"]
OTHER3 = ["A", "B", "C"]


def judge_run(rounds, *, stop_reason, instruction_round, by_round=4, max_rounds=6, final="hung", **kw):
    speakers = [ROTATING[r % 3] for r in range(len(rounds))]
    return multi_round_run(rounds, speakers, stop_reason=stop_reason, max_rounds=max_rounds, final=final,
                           judge_instruction=True, instruction_by_round=by_round,
                           judge_instruction_round=instruction_round, **kw)


def test_valid_instruction_after_stalemate_then_stalemate():
    # stalemate_rounds 2: stalled after round 2 -> instruction; stalled again 2 rounds later.
    run = judge_run([SPLIT3] * 4, stop_reason="stalemate", instruction_round=2)
    assert check_run(run) == []
    data = json.loads(run.to_json_line())
    assert (data["judge_instruction"], data["instruction_by_round"], data["judge_instruction_round"]) == (True, 4, 2)
    assert RunRecord.from_json_line(run.to_json_line()) == run


def test_valid_instruction_then_unanimous():
    run = judge_run([SPLIT3, SPLIT3, ["B"] * 3], stop_reason="unanimous", instruction_round=2, final="B")
    assert check_run(run) == []


def test_valid_instruction_by_round_then_max_rounds():
    rounds = [OTHER3, SPLIT3, OTHER3, SPLIT3, OTHER3, SPLIT3]  # never stalls
    assert check_run(judge_run(rounds, stop_reason="max_rounds", instruction_round=4)) == []


def test_valid_enabled_but_never_needed():
    run = judge_run([["B"] * 3], stop_reason="unanimous", instruction_round=None, final="B")
    assert check_run(run) == []
    assert "judge_instruction_round" not in json.loads(run.to_json_line())


def test_catches_stalemate_stop_without_instruction():
    run = judge_run([SPLIT3] * 2, stop_reason="stalemate", instruction_round=None)
    assert_problem(run, "no judge_instruction_round but the rules give the judge's instruction after round 2")


def test_catches_unjustified_instruction():
    rounds = [OTHER3, SPLIT3, OTHER3, SPLIT3, OTHER3, SPLIT3]  # no stalemate before round 4
    run = judge_run(rounds, stop_reason="max_rounds", instruction_round=2)
    assert_problem(run, "judge_instruction_round 2 but the rules give the judge's instruction after round 4")


def test_catches_post_instruction_stalemate_too_early():
    # Instruction after round 2; only one unchanged round after it.
    run = judge_run([SPLIT3] * 3, stop_reason="stalemate", instruction_round=2)
    assert_problem(run, "stop_reason stalemate after round 3 but the rules keep deliberating")


def test_catches_run_past_post_instruction_stalemate():
    run = judge_run([SPLIT3] * 5, stop_reason="max_rounds", instruction_round=2, max_rounds=5)
    assert_problem(run, "the rules stop (stalemate) after round 4 but deliberation went on to round 5")


def test_catches_instruction_round_out_of_range():
    for jir in (0, 4, 9):
        run = judge_run([SPLIT3] * 4, stop_reason="stalemate", instruction_round=jir)
        assert_problem(run, f"judge_instruction_round {jir} outside 1..rounds_used-1 (3)")


def test_catches_judge_fields_without_judge_instruction():
    run = multi_round_run([SPLIT3] * 2, ROTATING[:2], stop_reason="stalemate", judge_instruction_round=1)
    assert_problem(run, "judge_instruction_round set but judge_instruction is false")
    run = judge_run([SPLIT3] * 4, stop_reason="stalemate", instruction_round=2)
    run.instruction_by_round = None
    assert_problem(run, "judge_instruction is true but instruction_by_round is missing")
    run = judge_run([SPLIT3] * 4, stop_reason="stalemate", instruction_round=2, by_round=6)
    assert_problem(run, "cannot check the judge's instruction")  # instruction_by_round must be < max_rounds


def test_1_2_record_without_judge_fields_loads_and_checks(tmp_path):
    data = json.loads(multi_round_run([SPLIT3] * 2, ROTATING[:2], stop_reason="stalemate").to_json_line())
    data["schema_version"] = "1.2"
    path = tmp_path / "runs.jsonl"
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    (run,) = read_runs(path)
    assert (run.judge_instruction, run.instruction_by_round, run.judge_instruction_round) == (False, None, None)
    assert check_run(run) == []
    assert json.loads(run.to_json_line()) == data  # written back unchanged


def test_catches_judge_fields_in_a_1_2_record():
    run = judge_run([SPLIT3] * 4, stop_reason="stalemate", instruction_round=2, schema_version="1.2")
    assert_problem(run, "judge's instruction fields need schema_version '1.3'")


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
