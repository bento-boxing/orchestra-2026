"""Mock runs meet the results contract, and graph/validate.py catches runs that don't."""

import copy
import json

import pandas as pd
import pytest

from engine.case import load_case
from engine.rules import final_verdict
from graph.mock_runs import generate_runs, listener_rows, write_runs
from graph.mock_runs import main as mock_main
from graph.validate import CASE_PATH, RESIDENTS_PATH, errors, validate_file, validate_run


@pytest.fixture(scope="module")
def case():
    return load_case(CASE_PATH)


@pytest.fixture(scope="module")
def residents():
    return pd.read_csv(RESIDENTS_PATH, dtype=str, keep_default_na=False).set_index("resident_id")


@pytest.fixture(scope="module")
def runs():
    return generate_runs(20)


def _last_verdicts(run):
    return [j["measurements"][-1]["verdict"] for j in run["jurors"]]


# mock runs

def test_mock_runs_are_valid(runs, case, residents):
    assert len(runs) == 20
    for run in runs:
        assert run["mock"] is True
        assert validate_run(run, case, set(residents.index)) == []


def test_final_verdict_matches_rules(runs):
    for run in runs:
        assert run["final_verdict"] == final_verdict(
            _last_verdicts(run), run["decision_rule"], run["jury_size"])


def test_mix_has_hung_and_unanimous_juries(runs):
    assert any(r["final_verdict"] == "hung" for r in runs)
    assert any(r["final_verdict"] != "hung" for r in runs)


def test_limited_english_is_never_drawn(runs, residents):
    drawn = {j["resident_id"] for r in runs for j in r["jurors"]}
    assert not set(residents.loc[sorted(drawn), "english_ability"]) & {"Not well", "Not at all"}


def test_question_and_influence_rates(runs, case):
    ms = [m for r in runs for j in r["jurors"] for m in j["measurements"]]
    questions = [m for m in ms if "question" in m]
    assert 0.12 < len(questions) / len(ms) < 0.18
    targets = {x.id for x in [*case.arguments, *case.disputed_facts, *case.evidence]}
    assert all(m["q_target"] in targets for m in questions)
    listening = listener_rows(runs)
    assert sum("influenced_by" in m for m in listening) / len(listening) > 0.5


def test_runs_are_deterministic_and_independent(runs):
    assert generate_runs(3) == runs[:3]
    assert generate_runs(1, seed=6)[0]["jurors"] == runs[6]["jurors"]  # both use seed 7


def test_cli_writes_identical_bytes(tmp_path, case, capsys):
    a, b = tmp_path / "mock" / "a.jsonl", tmp_path / "b.jsonl"
    for path in (a, b):
        assert mock_main(["--runs", "3", "--out", str(path)]) == 0
    assert a.read_bytes() == b.read_bytes()
    assert validate_file(a, case) == (3, [])


def test_write_refuses_to_replace_real_runs(tmp_path, runs):
    path = tmp_path / "runs.jsonl"
    path.write_text(json.dumps({**runs[0], "mock": False}) + "\n", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(FileExistsError, match="real"):
        write_runs(runs, path)
    assert path.read_bytes() == before


# validator: the contract is engine.results' job (tests/test_results.py); these check that its
# findings are passed on with the right location, plus the graph's own checks

@pytest.fixture
def run(runs):
    return copy.deepcopy(next(r for r in runs if r["final_verdict"] == "hung"))


def _row(run, step):
    return run["jurors"][0]["measurements"][step]


@pytest.mark.parametrize("edit, check", [
    (lambda r: _row(r, 3).update(leaning=101), "measurement"),
    (lambda r: _row(r, 3).update(verdict="hung"), "measurement"),
    (lambda r: _row(r, 2).update(pos=9), "measurement"),
    (lambda r: _row(r, -1).update(influenced_by=r["jurors"][0]["resident_id"]), "measurement"),
    (lambda r: r.update(final_verdict="A"), "run"),
    (lambda r: r.update(stop_reason="unanimous"), "run"),
    (lambda r: r["jurors"][0]["measurements"].pop(5), "run"),
    (lambda r: r.update(schema_version="1.1"), "run"),
    (lambda r: r.pop("seed"), "structure"),
    (lambda r: _row(r, 3).update(leaning=None), "structure"),
    (lambda r: r.update(case_id="other"), "case_id"),
    (lambda r: r["arguments_removed"].append("P99"), "arguments_removed"),
    (lambda r: r["jurors"][0].update(resident_id="BV-99999"), "resident_id"),
])
def test_validator_catches(run, case, residents, edit, check):
    edit(run)
    assert check in {i.check for i in errors(validate_run(run, case, set(residents.index)))}


def test_issue_points_at_the_measurement(run, case):
    _row(run, 3)["leaning"] = 140
    [issue] = validate_run(run, case)
    assert (issue.run_id, issue.resident_id, issue.step) == (
        run["run_id"], run["jurors"][0]["resident_id"], 3)


def test_rows_already_marked_invalid_are_not_errors(run, case):
    _row(run, 3).update(leaning=140, valid=False, error="leaning 140 out of range")
    assert validate_run(run, case) == []


@pytest.mark.parametrize("values, check", [
    ({"refs": ["E99"]}, "refs"),
    ({"question": "Why?", "q_target": "the porch"}, "refs"),
    ({"reason": "word " * 26}, "reason_length"),
])
def test_suspicious_llm_output_is_only_a_warning(run, case, values, check):
    _row(run, 3).pop("question", None), _row(run, 3).pop("q_target", None)
    _row(run, 3).update(values)
    issues = validate_run(run, case)
    assert [i.check for i in issues] == [check]
    assert errors(issues) == []


def test_file_checks(tmp_path, runs, case):
    path = tmp_path / "runs.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in (runs[0], {**runs[0], "mock": False})),
                    encoding="utf-8")
    n, issues = validate_file(path, case)
    assert n == 2
    assert {i.check for i in issues} == {"run_id", "mock"}
