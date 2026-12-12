"""Tests for the batch runner (engine/run.py). A stub run_jury stands in for engine.jury."""

import asyncio
import json
import os
import sys
import types
from dataclasses import dataclass

import pytest

from engine import run as run_mod
from engine.results import RunRecord, check_run, read_runs
from engine.settings import DeliberationSettings


def m(phase, trigger, leaning, verdict, **kw) -> dict:
    return {"phase": phase, "trigger": trigger, "leaning": leaning, "confidence": kw.pop("confidence", 50),
            "verdict": verdict, "reason": "…", "refs": kw.pop("refs", []), **kw}


def make_run(run_id: str = "run-0001", seed: int = 1, verdict: str = "B", *, cost: float = 0.01,
             tokens_in: int = 100, tokens_out: int = 20, max_rounds: int = 6) -> RunRecord:
    """A consistent 3-juror run (passes check_run) whose jury ends on `verdict`.

    `verdict` "hung" gives a split final vote that runs to max_rounds (stalemate off,
    since the verdicts after round 1 never change).
    """
    if verdict == "hung":
        last = ["A", "C", "B"]
        rounds_used, stop, stalemate = max_rounds, "max_rounds", 0
    else:
        last = [verdict] * 3
        rounds_used, stop, stalemate = 1, "unanimous", 2
    ids = ["BV-00001", "BV-00002", "BV-00003"]
    roles = ["speaker_guilty", "speaker_not_guilty", "listener"]
    jurors = []
    for i, (rid, role, v) in enumerate(zip(ids, roles, last)):
        trigger = "t-01" if i == 0 else "t-02"
        jurors.append({
            "resident_id": rid, "seat": i + 1, "foreperson": i == 0, "persuadability": 50,
            "assertiveness": 50, "role": role, "measurements": [
                m("gut", "packet", 0, "B"),
                m("evidence", "trial", 0, "B"),
                m("argument", "D3", 0, "B", pos=1),
                m("argument", "P2", 0, "B", pos=2),
                m("deliberation", trigger, 0, v, round=1),
            ]})
    run = RunRecord.model_validate({
        "run_id": run_id, "seed": seed, "case_id": "night_knock", "mock": True,
        "jury_size": 3, "decision_rule": "unanimous",
        "argument_order": ["D3", "P2"], "arguments_removed": [], "wildcards": [],
        "speaker_rule": {"threshold": 60, "per_side": 1, "swing": 0, "rotate": True},
        "max_rounds": max_rounds, "stalemate_rounds": stalemate, "rounds_used": rounds_used, "stop_reason": stop, "final_verdict": verdict,
        "model_juror": "fake", "prompt_version": "v1",
        "tokens_in": tokens_in, "tokens_out": tokens_out, "cost_usd": cost, "duration_s": 0.0,
        "jurors": jurors,
        "turns": [
            {"turn_id": "t-01", "round": 1, "speaker_id": ids[0], "text": "…", "refs": []},
            {"turn_id": "t-02", "round": 1, "speaker_id": ids[1], "text": "…", "refs": []},
        ],
    })
    assert check_run(run) == [], check_run(run)
    return run


@pytest.fixture(autouse=True)
def restore_environ():
    """main() loads .env and sets LLM_BACKEND from --backend: keep that out of other tests."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@dataclass(frozen=True)
class StubRunOptions:
    run_id: str
    seed: int
    arguments_removed: tuple[str, ...] = ()
    wildcards: tuple[str, ...] = ()


def install_stub(monkeypatch, run_jury) -> None:
    """Put a fake engine.jury module in place (whether or not the real one exists)."""
    mod = types.ModuleType("engine.jury")
    mod.PROMPT_VERSION = "v1"
    mod.RunOptions = StubRunOptions
    mod.run_jury = run_jury
    monkeypatch.setitem(sys.modules, "engine.jury", mod)


def simple_stub(calls: list | None = None, verdict_for=lambda seed: "B"):
    async def run_jury(case, residents, backend, settings, options):
        if calls is not None:
            calls.append(options)
        await asyncio.sleep(0)
        return make_run(options.run_id, options.seed, verdict_for(options.seed))
    return run_jury


def batch(out, n=3, seed=1, prefix="run", concurrency=2, **kw):
    return asyncio.run(run_mod.run_batch(
        n, seed, prefix=prefix, backend=None, case=None, residents=[],
        settings=DeliberationSettings(), out_path=out, jury_concurrency=concurrency, **kw))


# --------------------------------------------------------------------------- run_batch


def test_writes_one_line_per_run_with_consecutive_seeds(tmp_path, monkeypatch, capsys):
    calls = []
    install_stub(monkeypatch, simple_stub(calls))
    out = tmp_path / "sub" / "runs.jsonl"

    records = batch(out, n=3, seed=1, prefix="night", arguments_removed=("P4",), wildcards=("X6",))

    assert [r.run_id for r in records] == ["night-0001", "night-0002", "night-0003"]
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    back = read_runs(out)
    assert sorted(r.run_id for r in back) == ["night-0001", "night-0002", "night-0003"]
    assert sorted(r.seed for r in back) == [1, 2, 3]
    assert all(o.arguments_removed == ("P4",) and o.wildcards == ("X6",) for o in calls)
    printed = capsys.readouterr().out
    assert "night-0002  verdict=B  rounds=1/6  stop=unanimous" in printed
    assert "3 completed, 0 failed" in printed


def test_seed_offset_and_padding(tmp_path, monkeypatch):
    install_stub(monkeypatch, simple_stub())
    records = batch(tmp_path / "r.jsonl", n=2, seed=41, prefix="x")
    assert [(r.run_id, r.seed) for r in records] == [("x-0041", 41), ("x-0042", 42)]


def test_concurrency_limit_respected(tmp_path, monkeypatch):
    active = 0
    peak = 0

    async def run_jury(case, residents, backend, settings, options):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return make_run(options.run_id, options.seed)

    install_stub(monkeypatch, run_jury)
    records = batch(tmp_path / "runs.jsonl", n=10, concurrency=3)
    assert len(records) == 10
    assert peak == 3


def test_failing_jury_is_reported_and_skipped(tmp_path, monkeypatch, capsys):
    async def run_jury(case, residents, backend, settings, options):
        if options.seed == 2:
            raise RuntimeError("model exploded")
        return make_run(options.run_id, options.seed)

    install_stub(monkeypatch, run_jury)
    out = tmp_path / "runs.jsonl"
    records = batch(out, n=4)

    assert [r.seed for r in records] == [1, 3, 4]
    assert sorted(r.run_id for r in read_runs(out)) == ["run-0001", "run-0003", "run-0004"]
    printed = capsys.readouterr().out
    assert "run-0002  FAILED  RuntimeError: model exploded" in printed
    assert "3 completed, 1 failed" in printed


def test_check_problems_are_printed_and_flagged(tmp_path, monkeypatch, capsys):
    async def run_jury(case, residents, backend, settings, options):
        run = make_run(options.run_id, options.seed)
        run.jurors[2].measurements[0].leaning = 150  # out of range
        return run

    install_stub(monkeypatch, run_jury)
    out = tmp_path / "runs.jsonl"
    batch(out, n=1)
    printed = capsys.readouterr().out
    assert "CHECK: 1 problem(s)" in printed and "leaning 150 out of range" in printed
    assert "1 invalid measurements, 1 runs with check problems" in printed
    (saved,) = read_runs(out)
    assert saved.jurors[2].measurements[0].valid is False


def test_refuses_duplicate_run_id_before_writing(tmp_path, monkeypatch):
    calls = []
    install_stub(monkeypatch, simple_stub(calls))
    out = tmp_path / "runs.jsonl"
    out.write_text(make_run("run-0002", 2).to_json_line() + "\n", encoding="utf-8")
    before = out.read_text(encoding="utf-8")

    with pytest.raises(run_mod.RunIdConflict, match=r"run-0002.*--prefix or --seed"):
        batch(out, n=3)
    assert calls == []
    assert out.read_text(encoding="utf-8") == before

    # a different prefix is fine
    batch(out, n=3, prefix="other")
    assert len(out.read_text(encoding="utf-8").splitlines()) == 4


def test_existing_run_ids_tolerates_bad_lines(tmp_path):
    out = tmp_path / "runs.jsonl"
    out.write_text('{"run_id": "a-0001"}\n\nnot json\n[1, 2]\n{"run_id": "a-0002", "x": 1}\n', encoding="utf-8")
    assert run_mod.existing_run_ids(out) == {"a-0001", "a-0002"}
    assert run_mod.existing_run_ids(tmp_path / "missing.jsonl") == set()


# --------------------------------------------------------------------------- summary


def test_summary_numbers():
    records = [
        make_run("r-0001", 1, "A", cost=0.01, tokens_in=100, tokens_out=10),
        make_run("r-0002", 2, "A", cost=0.02, tokens_in=200, tokens_out=20),
        make_run("r-0003", 3, "B", cost=0.03, tokens_in=300, tokens_out=30),
        make_run("r-0004", 4, "hung", cost=0.04, tokens_in=400, tokens_out=40, max_rounds=4),
    ]
    records[0].jurors[0].measurements[0].valid = False
    records[3].jurors[1].measurements[2].valid = False
    s = run_mod.summarize(records, failures=[("r-0005", "RuntimeError: x")], wall_s=2.5)

    assert (s.completed, s.failed) == (4, 1)
    assert s.verdicts == {"A": 2, "B": 1, "C": 0, "hung": 1}
    assert s.verdict_pct("A") == 50.0 and s.verdict_pct("hung") == 25.0 and s.verdict_pct("C") == 0.0
    assert s.stop_reasons == {"unanimous": 3, "max_rounds": 1}
    assert s.avg_rounds == pytest.approx((1 + 1 + 1 + 4) / 4)
    assert s.invalid_measurements == 2
    assert s.runs_with_problems == 0
    assert s.total_cost_usd == pytest.approx(0.10)
    assert s.avg_cost_usd == pytest.approx(0.025)
    assert (s.total_tokens_in, s.total_tokens_out) == (1000, 100)
    assert s.avg_tokens == pytest.approx(275)

    text = run_mod.format_summary(s)
    assert "4 completed, 1 failed" in text
    assert "A=2 (50%)  B=1 (25%)  C=0 (0%)  hung=1 (25%)" in text
    assert "max_rounds=1  unanimous=3" in text
    assert "1.75 average" in text
    assert "$0.1000 total, $0.0250 per run" in text
    assert "FAILED       r-0005: RuntimeError: x" in text


def test_summary_judge_line():
    instructed = {"judge_instruction": True, "instruction_by_round": 4, "judge_instruction_round": 2}
    records = [
        make_run("r-0001", 1, "A").model_copy(update=instructed),
        make_run("r-0002", 2, "hung").model_copy(update=instructed),
        make_run("r-0003", 3, "B").model_copy(update={**instructed, "judge_instruction_round": None}),
        make_run("r-0004", 4, "C"),
    ]
    s = run_mod.summarize(records, problem_counts=[0] * 4)
    assert (s.judge_enabled, s.instructed, s.instructed_verdict) == (3, 2, 1)
    assert "judge:       2 instructed, 1 then reached a verdict" in run_mod.format_summary(s)
    # No line when no run had the instruction switched on.
    assert "judge:" not in run_mod.format_summary(run_mod.summarize(records[3:], problem_counts=[0]))


def test_summary_of_nothing():
    s = run_mod.summarize([], failures=[("r-0001", "boom")])
    assert s.completed == 0 and s.failed == 1 and s.avg_rounds == 0 and s.verdict_pct("A") == 0
    assert "0 completed, 1 failed" in run_mod.format_summary(s)


# --------------------------------------------------------------------------- CLI


def test_main_end_to_end_with_fake_backend(tmp_path, monkeypatch, capsys):
    calls = []
    install_stub(monkeypatch, simple_stub(calls))
    monkeypatch.setenv("LLM_BACKEND", "anthropic")  # --backend must override this
    out = tmp_path / "runs.jsonl"

    records = run_mod.main(["--n", "2", "--backend", "fake", "--out", str(out),
                            "--remove", "P4", "D2", "--wildcard", "X6", "--max-rounds", "3",
                            "--jury-concurrency", "1"])

    assert [r.run_id for r in records] == ["run-0001", "run-0002"]
    assert [json.loads(line)["run_id"] for line in out.read_text(encoding="utf-8").splitlines()] \
        == ["run-0001", "run-0002"]
    assert [o.arguments_removed for o in calls] == [("P4", "D2")] * 2
    assert [o.wildcards for o in calls] == [("X6",)] * 2
    printed = capsys.readouterr().out
    assert "backend=fake" in printed and "max_rounds=3" in printed and '"mock": true' in printed
    assert "cost estimate" not in printed


def test_main_passes_settings_override(tmp_path, monkeypatch):
    seen = []

    async def run_jury(case, residents, backend, settings, options):
        seen.append((settings.max_rounds, backend.name, case.case_id, len(residents)))
        return make_run(options.run_id, options.seed)

    install_stub(monkeypatch, run_jury)
    run_mod.main(["--backend", "fake", "--out", str(tmp_path / "r.jsonl"), "--max-rounds", "2"])
    ((max_rounds, backend_name, case_id, n_residents),) = seen
    assert (max_rounds, backend_name, case_id) == (2, "fake", "night_knock")
    assert n_residents > 1000


@pytest.mark.parametrize("argv, expected", [
    ([], (9, True, 6)),  # the config
    (["--max-rounds", "7"], (7, True, 6)),
    (["--max-rounds", "3"], (3, True, 2)),  # instruction_by_round must stay < max_rounds
    (["--max-rounds", "1"], (1, False, 6)),  # no round left after an instruction
    (["--no-judge-instruction"], (9, False, 6)),
    (["--no-judge-instruction", "--max-rounds", "3"], (3, False, 6)),
])
def test_main_judge_instruction_settings(tmp_path, monkeypatch, capsys, argv, expected):
    seen = []

    async def run_jury(case, residents, backend, settings, options):
        seen.append((settings.max_rounds, settings.judge_instruction, settings.instruction_by_round))
        return make_run(options.run_id, options.seed)

    install_stub(monkeypatch, run_jury)
    run_mod.main(["--backend", "fake", "--out", str(tmp_path / "r.jsonl"), *argv])
    assert seen == [expected]
    printed = capsys.readouterr().out
    if expected[1]:
        assert f"judge's instruction on stalemate or after round {expected[2]}" in printed
    else:
        assert "no judge's instruction" in printed


def test_main_refuses_duplicates_with_system_exit(tmp_path, monkeypatch):
    install_stub(monkeypatch, simple_stub())
    out = tmp_path / "runs.jsonl"
    out.write_text(make_run("run-0001", 1).to_json_line() + "\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="already in"):
        run_mod.main(["--backend", "fake", "--out", str(out)])
    assert len(out.read_text(encoding="utf-8").splitlines()) == 1


def test_main_rejects_unknown_ids(tmp_path, monkeypatch):
    install_stub(monkeypatch, simple_stub())
    with pytest.raises(SystemExit):
        run_mod.main(["--backend", "fake", "--out", str(tmp_path / "r.jsonl"), "--remove", "P99"])
    assert not (tmp_path / "r.jsonl").exists()


def test_main_prints_estimate_for_large_real_batch(tmp_path, monkeypatch, capsys):
    # Stub the backend factory and run_jury: no network, no key.
    class NoCallBackend:
        name = "anthropic"
        model = "claude-haiku-5-5"

    import engine.llm
    monkeypatch.setattr(engine.llm, "make_backend", lambda: NoCallBackend())
    install_stub(monkeypatch, simple_stub())
    run_mod.main(["--n", "6", "--backend", "anthropic", "--out", str(tmp_path / "r.jsonl")])
    printed = capsys.readouterr().out
    assert "cost estimate: up to ~$0.36" in printed and "mock" not in printed


def test_default_out_from_env_is_repo_relative(tmp_path, monkeypatch):
    install_stub(monkeypatch, simple_stub())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RESULTS_JSONL", str(tmp_path / "env_runs.jsonl"))
    monkeypatch.setenv("JURY_CONCURRENCY", "2")
    run_mod.main(["--backend", "fake"])
    assert len((tmp_path / "env_runs.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    assert run_mod._resolve_repo_path("data/x.jsonl") == run_mod.REPO_ROOT / "data/x.jsonl"


def test_summary_call_line():
    from engine.run import format_summary, summarize

    assert "calls:" not in format_summary(summarize([]))
    s = summarize([], call_stats={"calls": 1234, "avg_s": 2.25, "p90_s": 4.0, "retried_responses": 3})
    assert ("calls:       1,234 API calls, 2.2s average, 4.0s p90; "
            "3 rate-limit/overload/server errors retried") in format_summary(s)


def test_summary_call_line_by_status():
    from engine.run import format_summary, summarize

    s = summarize([], call_stats={"calls": 10, "avg_s": 2.0, "p90_s": 3.0, "retried_responses": 5,
                                  "retried_by_status": {529: 2, 429: 3}})
    assert "5 rate-limit/overload/server errors retried (429: 3, 529: 2)" in format_summary(s)
