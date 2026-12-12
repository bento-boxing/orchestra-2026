"""Trial playbook: facts on small synthetic runs, the request shape, and rendering (no real API calls)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from analysis import facts as F
from analysis import playbook as PB
from engine.case import load_case
from engine.results import JurorRecord, Measurement, RunRecord, SpeakerRule, TurnRecord

CASE = load_case(Path(__file__).resolve().parent.parent / "data/storm_lake/case/night_knock.json")
ARGS = ["P1", "P2", "D1"]


def m(phase: str, trigger: str, leaning: int, verdict: str, **kw) -> Measurement:
    return Measurement(phase=phase, trigger=trigger, leaning=leaning, confidence=50, verdict=verdict,
                       reason=kw.pop("reason", "because"), **kw)


def verdict_of(leaning: int) -> str:
    return "A" if leaning >= 60 else "B" if leaning >= 0 else "C"


def make_juror(rid: str, seat: int, base: int, deltas: dict[str, int], delib: list[Measurement]) -> JurorRecord:
    ms = [m("gut", "packet", base - 10, verdict_of(base - 10)), m("evidence", "trial", base, verdict_of(base))]
    lean = base
    for pos, arg in enumerate(ARGS, start=1):
        lean += deltas[arg]
        ms.append(m("argument", arg, lean, verdict_of(lean), pos=pos))
    return JurorRecord(resident_id=rid, seat=seat, foreperson=seat == 1, persuadability=50,
                       assertiveness=50, role="listener", measurements=ms + delib)


def make_run(run_id: str, jurors: list[JurorRecord], final: str, turns: list[TurnRecord] | None = None,
             rounds: int = 0, **extra) -> RunRecord:
    return RunRecord(schema_version=extra.pop("schema_version", "1.2"), run_id=run_id, seed=1,
                     case_id="night_knock", mock=False, jury_size=len(jurors), decision_rule="unanimous",
                     argument_order=ARGS, speaker_rule=SpeakerRule(threshold=60, per_side=2, swing=1, rotate=True),
                     max_rounds=6, stalemate_rounds=3, rounds_used=rounds,
                     stop_reason="unanimous" if final != "hung" else "stalemate", final_verdict=final,
                     model_juror="fake", prompt_version="v2", jurors=jurors, turns=turns or [], **extra)


def simple_runs(n_runs: int = 6, per_jury: int = 12, final: str = "B") -> list[RunRecord]:
    """P1 always +20 (clear, guilty), D1 always +10 (defense backfire), P2 +/-5 alternating (unclear)."""
    runs = []
    for r in range(n_runs):
        jurors = []
        for s in range(per_jury):
            i = r * per_jury + s
            deltas = {"P1": 20, "P2": 5 if i % 2 else -5, "D1": 10}
            jurors.append(make_juror(f"R{i:04d}", s + 1, 10, deltas, []))
        runs.append(make_run(f"run-{r}", jurors, final))
    return runs


def residents_csv(tmp_path: Path, ids: list[str]) -> Path:
    rows = []
    for k, rid in enumerate(ids):
        row = {"resident_id": rid, "educ": "bachelor" if k % 3 == 0 else "high_school"}
        for c in F.SEGMENT_COLUMNS:
            if c != "educ_group":
                row[c] = ("True" if k % 2 else "False") if c in ("lives_alone", "homeowner", "veteran") else ("yes" if k % 2 else "no")
        for c in F.PROTECTED_COLUMNS:
            row[c] = f"SECRET_{c}"
        rows.append(row)
    path = tmp_path / "residents.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def ids_of(runs: list[RunRecord]) -> list[str]:
    return [j.resident_id for r in runs for j in r.jurors]


# --------------------------------------------------------------------------- facts


def test_argument_effects_clear_unclear_and_backfire():
    runs = simple_runs()
    facts = F.compute_facts(runs, CASE, {})
    by_id = {a["id"]: a for a in facts["arguments"]}
    p1, p2, d1 = by_id["P1"], by_id["P2"], by_id["D1"]
    assert p1["mean_delta"] == 20 and p1["ci"] == [20, 20] and p1["clear"] and not p1["backfire"]
    assert p1["direction"] == "toward_guilty" and p1["title"] == "The locked door"
    assert p1["share_moved_toward_guilty"] == 1.0 and p1["n"] == 72 and p1["juries"] == 6
    assert not p2["clear"] and p2["direction"] == "unclear" and not p2["backfire"]
    assert d1["clear"] and d1["backfire"] and d1["effect_for_own_side"] == -10
    # P1 takes leaning 10 -> 30 (B stays B); no verdict change counted there.
    assert p1["verdict_changes"] == {"toward_guilty": 0, "toward_not_guilty": 0}


def test_verdicts_and_trial_effect():
    runs = simple_runs(n_runs=4) + [make_run("hung-1", simple_runs(1)[0].jurors, "hung")]
    facts = F.compute_facts(runs, CASE, {})
    v = facts["verdicts"]
    assert v["juries"] == 5 and v["hang_rate"]["n"] == 1 and v["hang_rate"]["share"] == 0.2
    lo, hi = v["hang_rate"]["ci"]
    assert lo < 0.2 < hi
    stages = facts["trial_effect"]["stages"]
    assert stages["gut"]["mean_leaning"] == 0 and stages["after_trial"]["mean_leaning"] == 10
    assert stages["after_arguments"]["mean_leaning"] == 40
    assert facts["judge_instruction"]["present"] is False


def test_protected_columns_never_reach_segment_facts(tmp_path):
    runs = simple_runs()
    path = residents_csv(tmp_path, ids_of(runs))
    segments = F.load_segments(path)
    assert all(set(s) <= set(F.SEGMENT_COLUMNS) for s in segments.values())
    facts = F.compute_facts(runs, CASE, segments)
    dumped = json.dumps(facts)
    assert "SECRET_" not in dumped
    for c in F.PROTECTED_COLUMNS:
        for section in ("argument_segments", "juror_segments", "holdouts"):
            assert f'"{c}"' not in json.dumps(facts[section])
    # Groups of 36 vs 36 are tested; bools are "yes"/"no", two-level columns tested once.
    seg = facts["juror_segments"]
    assert seg["all"] and {x["level"] for x in seg["all"] if x["column"] == "lives_alone"} == {"yes"}
    assert {x["level"] for x in seg["all"] if x["column"] == "educ_group"} == {"bachelor_or_higher"}


def test_argument_segment_contrast_found(tmp_path):
    runs = simple_runs()
    # Odd-indexed jurors (gun_in_home == "yes" in the fixture) get P2 +5, even ones -5: a clear contrast.
    segments = F.load_segments(residents_csv(tmp_path, ids_of(runs)))
    facts = F.compute_facts(runs, CASE, segments)
    found = [c for c in facts["argument_segments"]["contrasts"] if c["argument"] == "P2" and c["column"] == "gun_in_home"]
    assert found and found[0]["level"] == "yes" and found[0]["diff"] == 10 and found[0]["ci"] == [10, 10]
    assert found[0]["n"] >= F.MIN_GROUP and found[0]["n_rest"] >= F.MIN_GROUP


def test_small_groups_are_not_reported(tmp_path):
    runs = simple_runs(n_runs=2, per_jury=12)  # 24 jurors -> 12 per level, below MIN_GROUP
    segments = F.load_segments(residents_csv(tmp_path, ids_of(runs)))
    facts = F.compute_facts(runs, CASE, segments)
    assert facts["argument_segments"]["tests"] == 0 and facts["juror_segments"]["all"] == []


def _deliberation_run() -> RunRecord:
    turns = [
        TurnRecord(turn_id="t-01", round=1, speaker_id="S1", text="Round one words from S1.", refs=["E1"]),
        TurnRecord(turn_id="t-02", round=1, speaker_id="S2", text="Round one words from S2.", refs=[]),
        TurnRecord(turn_id="t-03", round=2, speaker_id="S2", text="He never looked. Round two from S2.", refs=["F4"]),
    ]
    zero = {a: 0 for a in ARGS}
    s1 = make_juror("S1", 1, 30, zero, [m("deliberation", "t-01", 30, "B", round=1),
                                         m("deliberation", "t-01", 30, "B", round=2)])
    s2 = make_juror("S2", 2, 70, zero, [m("deliberation", "t-02", 70, "A", round=1),
                                         m("deliberation", "t-03", 70, "A", round=2)])
    listener = make_juror("L1", 3, 30, zero, [
        m("deliberation", "t-02", 32, "B", round=1, influenced_by="S2"),             # +2: too small
        m("deliberation", "t-03", 65, "A", round=2, influenced_by="S2", reason="convinced")])  # +33, B->A
    holdout = make_juror("H1", 4, -40, zero, [m("deliberation", "t-01", -40, "C", round=1),
                                               m("deliberation", "t-03", -40, "C", round=2, refs=["F1"])])
    others = [make_juror(f"O{k}", 5 + k, 30, zero, [m("deliberation", "t-01", 30, "B", round=1),
                                                       m("deliberation", "t-03", 30, "B", round=2)]) for k in range(4)]
    return make_run("delib-1", [s1, s2, listener, holdout, *others], "hung", turns=turns, rounds=2)


def test_persuasive_moment_joins_speaker_turn_in_same_round():
    facts = F.compute_facts([_deliberation_run(), *simple_runs(1)], CASE, {})
    pm = facts["persuasive_moments"]
    assert pm["toward_not_guilty"]["n"] == 0
    top = pm["toward_guilty"]["top"]
    assert len(top) == 1
    moment = top[0]
    assert moment["turn_id"] == "t-03" and moment["quote"] == "He never looked. Round two from S2."
    assert moment["delta"] == 33 and moment["verdict_changed"] and moment["speaker_verdict"] == "A"
    assert moment["listener_before"]["verdict"] == "B" and moment["listener_after"]["verdict"] == "A"


def test_holdouts_in_hung_juries():
    facts = F.compute_facts([_deliberation_run(), *simple_runs(1)], CASE, {})
    h = facts["holdouts"]
    # Final votes: S2 A, L1 A, H1 C, S1 + 4 others B -> majority B; holdouts S2, L1 (A) and H1 (C).
    assert h["holdouts"] == 3 and h["by_verdict"] == {"A": 2, "C": 1}
    assert facts["verdicts"]["hung_juries"]["majority_verdict"] == {"B": 1}
    h1 = next(x for x in h["jurors"] if x["holdout_verdict"] == "C")
    assert h1["refs"] == ["F1"] and h1["final_leaning"] == -40


def test_compare_differences():
    base = [make_run(f"b-{i}", r.jurors, "hung") for i, r in enumerate(simple_runs(6))]
    other = simple_runs(6, final="B")
    out = F.compute_facts(base, CASE, {}, compare_runs=other, compare_label="Without D2")["compare"]
    d = out["difference_vs_baseline"]
    assert out["label"] == "Without D2" and out["juries"] == 6
    assert d["jury_share_hung"]["diff"] == -1.0 and d["jury_share_hung"]["clear"]
    assert d["jury_share_B"]["diff"] == 1.0
    assert d["mean_final_leaning"]["diff"] == 0 and not d["mean_final_leaning"]["clear"]


@pytest.mark.skipif("judge_instruction_round" not in RunRecord.model_fields, reason="engine without schema 1.3")
def test_schema_13_judge_instruction():
    zero = {a: 0 for a in ARGS}
    turns = [TurnRecord(turn_id="t-01", round=1, speaker_id="J0", text="x"),
             TurnRecord(turn_id="t-02", round=2, speaker_id="J0", text="y")]
    jurors = [make_juror(f"J{k}", k + 1, 30, zero, [m("deliberation", "t-01", 30, "B" if k else "C", round=1),
                                                       m("deliberation", "t-02", 30, "B", round=2)]) for k in range(4)]
    new = make_run("j-1", jurors, "B", turns=turns, rounds=2, schema_version="1.3",
                   judge_instruction=True, instruction_by_round=6, judge_instruction_round=1)
    old = simple_runs(1)[0]
    facts = F.compute_facts([new, old], CASE, {})
    ji = facts["judge_instruction"]
    assert ji["present"] and ji["juries_enabled"] == 1 and ji["juries_given"] == 1
    assert ji["reached_verdict_after_instruction"] == 1
    assert ji["juror_verdict_changes_after_instruction"] == {"jurors": 4, "toward_guilty": 1}
    assert sorted(facts["meta"]["schema_version"]) == ["1.2", "1.3"]
    assert any("judge_instruction" in w for w in facts["meta"]["warnings"])


def test_open_questions_and_mover_refs():
    runs = simple_runs(2)
    j = runs[0].jurors[0]
    j.measurements[2] = j.measurements[2].model_copy(update={"question": "Could he see?", "q_target": "F4"})
    facts = F.compute_facts(runs, CASE, {})
    q = facts["open_questions"]
    assert q["questions"] == 1 and q["targets"][0]["id"] == "F4"
    assert q["targets"][0]["label"] == "Could Dale see who it was?" and q["targets"][0]["examples"] == ["Could he see?"]
    assert facts["evidence_cited_by_movers"]["jurors"]["toward_guilty"] == 24


# --------------------------------------------------------------------------- the request and the call


def _playbook() -> PB.Playbook:
    p = PB.Point(point="Lead with P1.", evidence="arguments[P1].mean_delta = 20, CI [20, 20]")
    side = PB.SidePlaybook(
        realistic_goal=p,
        arguments=[PB.ArgumentCall(argument_id="P1", action="lead", rationale="Clear.", evidence="20")],
        gaps_to_close=[p], evidence_to_emphasize=[p],
        phrasing_that_moved_jurors=[PB.SimulatedQuote(run_id="delib-1", turn_id="t-03", quote="He never looked. …",
                                                      why_it_worked="Simple.", evidence="delta 33")],
        jury_selection=[p], watch_for_from_other_side=[p])
    return PB.Playbook(headline="Juries hang.", prosecution=side, defense=side,
                       cross_cutting_risks=[p], caveats=["Simulated jurors."])


def test_build_request_shape():
    facts = F.compute_facts(simple_runs(2), CASE, {})
    req = PB.build_request(facts, CASE)
    assert req["model"] == "claude-opus-5-5"
    assert req["thinking"] == {"type": "adaptive"}
    assert req["output_config"]["effort"] == "high"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert "prosecution" in req["output_config"]["format"]["schema"]["properties"]
    for k in ("temperature", "top_p", "top_k", "budget_tokens"):
        assert k not in req and k not in json.dumps(req["thinking"])
    assert [msg["role"] for msg in req["messages"]] == ["user"]  # no assistant prefill
    assert req["betas"] == ["server-side-fallback-2026-07-01"] and req["fallbacks"] == "default"
    assert "<facts>" in req["messages"][0]["content"] and "Batson" in req["system"]
    assert "fallbacks" not in PB.build_request(facts, CASE, fallback=False)


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


class FakeClient:
    def __init__(self, message):
        self.calls = []
        msgs = SimpleNamespace(stream=lambda **kw: self.calls.append(kw) or FakeStream(message))
        self.beta = SimpleNamespace(messages=msgs)
        self.messages = msgs


def _message(stop_reason="end_turn", text=None):
    content = [SimpleNamespace(type="thinking", thinking=""),
               SimpleNamespace(type="text", text=text if text is not None else _playbook().model_dump_json())]
    return SimpleNamespace(model="claude-opus-5-5", stop_reason=stop_reason, content=content,
                           usage=SimpleNamespace(input_tokens=30000, output_tokens=10000),
                           stop_details=SimpleNamespace(category="cyber", explanation="no"))


def test_call_claude_parses_and_costs():
    client = FakeClient(_message())
    req = PB.build_request(F.compute_facts(simple_runs(2), CASE, {}), CASE)
    playbook, info = PB.call_claude(req, client)
    assert playbook.prosecution.arguments[0].argument_id == "P1"
    assert info["usage"]["cost_usd"] == pytest.approx(30000 * 4e-6 + 10000 * 20e-6)
    assert client.calls[0]["fallbacks"] == "default"


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_call_claude_stop_reasons(stop):
    req = PB.build_request(F.compute_facts(simple_runs(2), CASE, {}), CASE)
    with pytest.raises(PB.PlaybookError):
        PB.call_claude(req, FakeClient(_message(stop)))


def test_call_claude_rejects_bad_json():
    req = PB.build_request(F.compute_facts(simple_runs(2), CASE, {}), CASE)
    with pytest.raises(PB.PlaybookError):
        PB.call_claude(req, FakeClient(_message(text="{}")))


# --------------------------------------------------------------------------- checks and markdown


def test_checks_and_markdown():
    facts = F.compute_facts([_deliberation_run(), *simple_runs(1)], CASE, {})
    pb = _playbook()
    checks = PB.check_playbook(pb, facts, CASE)
    assert checks["quotes_not_found"] == [] and checks["unknown_argument_ids"] == []
    assert checks["numbers_not_in_facts"] == []
    bad = pb.model_copy(deep=True)
    bad.prosecution.realistic_goal.evidence = "hang rate 87.3%"
    assert "87.3" in PB.check_playbook(bad, facts, CASE)["numbers_not_in_facts"]
    md = PB.render_markdown(pb, facts, CASE, {"served_model": "claude-opus-5-5"}, checks)
    for heading in ("# Trial playbook: State of Iowa v. Dale Hendricks", "## Prosecution", "## Defense",
                    "### Phrasing that moved jurors (simulated)", "## Cross-cutting risks", "## Caveats"):
        assert heading in md
    assert "| **LEAD** | P1 The locked door |" in md
    assert "simulated juror, delib-1 t-03" in md and "not a prediction or legal advice" in md


def test_dry_run_writes_facts_without_calling(tmp_path, monkeypatch):
    runs = simple_runs(2)
    path = tmp_path / "runs.jsonl"
    path.write_text("".join(r.to_json_line() + "\n" for r in runs), encoding="utf-8")
    monkeypatch.setattr(PB, "call_claude", lambda *a, **k: pytest.fail("API called in dry run"))
    monkeypatch.setenv("RESIDENTS_CSV", str(residents_csv(tmp_path, ids_of(runs))))
    out = tmp_path / "out"
    assert PB.main(["--runs", str(path), "--out-dir", str(out), "--dry-run"]) == 0
    facts = json.loads((out / PB.FACTS_FILE).read_text())
    assert facts["meta"]["runs_sha256"] == F.sha256_file(path) and facts["meta"]["juries"] == 2
    assert not (out / PB.PLAYBOOK_MD).exists()
