"""analysis.web_story on small synthetic runs: picking rule, event mapping, jury.json (no API calls)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from analysis import web_story as WS
from engine.results import JurorRecord, Measurement, RunRecord, SpeakerRule, TurnRecord

CASE = json.loads((Path(__file__).resolve().parent.parent / "data/storm_lake/case/night_knock.json").read_text())
ARGS = ["P1", "D1"]
N = 12


def verdict_of(leaning: int) -> str:
    return "A" if leaning >= 60 else "B" if leaning >= 0 else "C"


def m(phase: str, trigger: str, leaning: int, **kw) -> Measurement:
    return Measurement(phase=phase, trigger=trigger, leaning=leaning, confidence=50,
                       verdict=kw.pop("verdict", verdict_of(leaning)), reason="because", **kw)


def make_run(run_id: str, *, final: str = "hung", rounds: int = 2, judge_round: int | None = None,
             movers: int = 0, hispanic_seats: int = 0, invalid: bool = False) -> RunRecord:
    """12 jurors, two arguments, `rounds` rounds with seats 1 and 2 speaking each round.

    Leanings: gut = 10*seat - 70, trial +5, P1 +10, D1 -10. In deliberation the first `movers`
    jurors (seats 3..) jump to +30 (verdict B) in round 1; everyone else stays put. Seat s speaks
    as the s-th turn of every round and moves +2 per turn.
    """
    jurors, turns = [], []
    for r in range(1, rounds + 1):
        for s in (1, 2):
            turns.append(TurnRecord(turn_id=f"t-{len(turns) + 1:02d}", round=r, speaker_id=f"R{s:02d}",
                                    text=f"round {r} seat {s}", refs=["E2", "P1"]))
    for seat in range(1, N + 1):
        rid = f"R{seat:02d}"
        gut = 10 * seat - 70
        ms = [m("gut", "packet", gut), m("evidence", "trial", gut + 5),
              m("argument", "P1", gut + 15, pos=1), m("argument", "D1", gut + 5, pos=2)]
        lean = gut + 5
        for r in range(1, rounds + 1):
            if seat in (1, 2):
                lean += 2
                trig = next(t.turn_id for t in turns if t.round == r and t.speaker_id == rid)
            else:
                if 3 <= seat < 3 + movers and r == 1:
                    lean = 30
                trig = next(t.turn_id for t in reversed(turns) if t.round == r)
            ms.append(m("deliberation", trig, lean, round=r))
        if invalid and seat == 1:
            ms[0].valid, ms[0].error = False, "test"
        jurors.append(JurorRecord(resident_id=rid, seat=seat, foreperson=seat == 1, persuadability=50,
                                  assertiveness=50, role="listener", measurements=ms))
    return RunRecord(run_id=run_id, seed=1, case_id="night_knock", mock=True, jury_size=N, decision_rule="unanimous",
                     argument_order=ARGS, speaker_rule=SpeakerRule(threshold=60, per_side=2, swing=1, rotate=True),
                     max_rounds=9, stalemate_rounds=3, judge_instruction=judge_round is not None,
                     instruction_by_round=6 if judge_round is not None else None,
                     judge_instruction_round=judge_round, rounds_used=rounds,
                     stop_reason="unanimous" if final != "hung" else "stalemate", final_verdict=final,
                     model_juror="test", prompt_version="v4", jurors=jurors, turns=turns)


@pytest.fixture
def residents(tmp_path: Path) -> pd.DataFrame:
    rows = []
    for k in range(1, N + 1):
        rows.append({
            "resident_id": f"R{k:02d}", "ethnicity": "hispanic" if k <= 3 else "white_nh",
            "sex": "female" if k % 2 else "male", "age": 20 + 5 * k, "community": "rural" if k <= 6 else "storm_lake",
            "occupation": "EAT-Cooks" if k % 3 else "", "employment_status": "Not in labor force",
            "works_in_meatpacking": "False", "educ": "bachelor", "party": "democrat", "ideology": "moderate",
            "religion": "catholic", "gun_in_home": "yes" if k <= 4 else "no", "lives_alone": "False",
            "children_in_household": "True", "born_in_state": "True", "born_in_us": "True", "birthplace": "Iowa/IA",
            "lot_10_acres_plus": "False", "veteran": "False", "homeowner": "True", "marital_status": "Married",
            "home_language": "English only", "afraid_at_night": "no", "police_force_ok": "yes",
            "immigration_level": "same",
        })
    path = tmp_path / "residents.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return WS.load_resident_frame(path)


# --- picking ---------------------------------------------------------------


def test_pick_prefers_judge_instruction_then_verdict():
    runs = [make_run("hung-many", movers=5), make_run("verdict", final="B", movers=1),
            make_run("judge-verdict", final="B", rounds=3, judge_round=1, movers=0),
            make_run("judge-hung", rounds=3, judge_round=1, movers=6)]
    idx, why = WS.pick_featured(runs)
    assert runs[idx].run_id == "judge-verdict" and "judge" in why


def test_pick_verdict_with_most_changes_then_hung():
    runs = [make_run("hung", movers=8), make_run("v1", final="B", movers=1), make_run("v3", final="B", movers=3)]
    assert runs[WS.pick_featured(runs)[0]].run_id == "v3"
    hung = [make_run("h1", movers=1), make_run("h4", movers=4), make_run("h2", movers=2)]
    assert hung[WS.pick_featured(hung)[0]].run_id == "h4"


def test_pick_avoids_invalid_and_honours_run_id():
    runs = [make_run("bad", final="B", movers=5, invalid=True), make_run("ok", final="B", movers=1)]
    assert runs[WS.pick_featured(runs)[0]].run_id == "ok"
    assert WS.pick_featured(runs, "bad")[0] == 0
    with pytest.raises(ValueError):
        WS.pick_featured(runs, "nope")


def test_verdict_changes_counts_from_pre_deliberation_verdict():
    # seats 3-5 lean -35/-25/-15 (C) after the arguments and jump to B in round 1; speakers stay C
    assert WS.verdict_changes(make_run("x", movers=3)) == 3
    assert WS.verdict_changes(make_run("y")) == 0


# --- run events ------------------------------------------------------------


def test_events_order_and_leanings_match_measurements():
    run = make_run("j", final="B", rounds=2, judge_round=1, movers=2)
    names = [f"Juror Name{k}" for k in range(1, N + 1)]
    out = WS.build_run(run, CASE, names)
    ev = out["events"]
    assert out["source"] == "engine" and out["argument_order"] == ARGS
    kinds = [(e["kind"], e.get("label") or e.get("argument") or e.get("seat")) for e in ev]
    assert kinds == [
        ("phase", "Gut reaction"), ("phase", "The trial"), ("argument", "P1"), ("argument", "D1"),
        ("phase", "Round 1"), ("turn", 1), ("turn", 2), ("phase", "Round 1: where everyone stands"),
        ("phase", "The judge's instruction"),
        ("phase", "Round 2"), ("turn", 1), ("turn", 2), ("phase", "Round 2: where everyone stands"),
        ("phase", "Verdict: involuntary manslaughter"),
    ]
    assert [e["i"] for e in ev] == list(range(len(ev)))
    assert all(len(e["leanings"]) == N for e in ev)
    by_seat = {j.seat: j.measurements for j in run.jurors}
    assert ev[0]["leanings"] == [by_seat[s][0].leaning for s in range(1, N + 1)]
    assert ev[1]["leanings"] == [by_seat[s][1].leaning for s in range(1, N + 1)]
    assert ev[3]["leanings"] == [by_seat[s][3].leaning for s in range(1, N + 1)]
    # a turn moves only its speaker
    assert ev[5]["shifts"] == [{"seat": 1, "delta": 2}] and ev[5]["speaker"] == "Juror Name1"
    assert ev[5]["cites"] == ["E2", "P1"] and ev[5]["text"] == "round 1 seat 1"
    # the argument carries the case's title, side and relies_on
    p1 = next(a for a in CASE["arguments"] if a["id"] == "P1")
    assert ev[2]["title"] == p1["title"] and ev[2]["side"] == "prosecution" and ev[2]["cites"] == p1["relies_on"]
    # the round-end event holds everyone's round-1 measurement, and its votes are their verdicts
    r1 = {s: next(x for x in by_seat[s] if x.round == 1) for s in by_seat}
    assert ev[7]["leanings"] == [r1[s].leaning for s in range(1, N + 1)]
    assert ev[7]["votes"] == {str(s): r1[s].verdict for s in range(1, N + 1)}
    assert {x["seat"] for x in ev[7]["shifts"]} == {3, 4}
    # shifts are always the difference from the previous event
    for prev, cur in zip(ev, ev[1:]):
        want = [{"seat": s + 1, "delta": b - a} for s, (a, b) in enumerate(zip(prev["leanings"], cur["leanings"])) if a != b]
        assert cur["shifts"] == want
    # final event: last measurement of every juror
    assert ev[-1]["leanings"] == [by_seat[s][-1].leaning for s in range(1, N + 1)]
    assert ev[-1]["votes"] == {str(s): by_seat[s][-1].verdict for s in range(1, N + 1)}
    assert out["outcome"]["verdict"] == "Involuntary manslaughter"


def test_hung_outcome_split_and_no_judge_event():
    out = WS.build_run(make_run("h"), CASE, [f"N{k}" for k in range(N)])
    assert not any(e.get("label") == "The judge's instruction" for e in out["events"])
    assert out["outcome"]["verdict"] == "Hung jury" and out["events"][-1]["label"] == "Hung jury"
    votes = list(out["events"][-1]["votes"].values())
    assert out["outcome"]["split"] == WS.split_text(votes)
    assert sum(int(part.split(" ")[0]) for part in out["outcome"]["split"].split(", ")) == N


# --- jury.json -------------------------------------------------------------


def test_jury_json_keeps_pool_fields_and_rebuilds_jurors(residents: pd.DataFrame):
    runs = [make_run("a"), make_run("b", final="B", movers=2), make_run("c")]
    existing = {"venue": "Storm Lake, Iowa", "seed": 42, "pool_size": 999, "juries_drawn": 10000, "jury_size": 12,
                "pool_share": {"hispanic": 0.2}, "per_jury": {}, "typical_jury_index": 5, "jurors": [], "note": "old"}
    out = WS.build_jury_json(existing, runs, 1, residents)
    assert out["venue"] == "Storm Lake, Iowa" and out["pool_size"] == 999 and out["pool_share"] == {"hispanic": 0.2}
    assert out["juries_drawn"] == 3 and out["typical_jury_index"] == 1 and out["note"] != "old"
    js = out["jurors"]
    assert [j["seat"] for j in js] == list(range(1, N + 1))
    assert [j["resident_id"] for j in js] == [f"R{k:02d}" for k in range(1, N + 1)]
    assert [j["gut_leaning"] for j in js] == [10 * s - 70 for s in range(1, N + 1)]
    assert len({j["name"] for j in js}) == N and all(j["bio"].endswith(".") for j in js)
    for stats in out["per_jury"].values():
        assert len(stats["hist"]) == N + 1
        assert sum(b["juries"] for b in stats["hist"]) == len(runs)
    assert out["per_jury"]["hispanic"]["mean"] == 3 and out["per_jury"]["hispanic"]["pct_zero"] == 0
    assert out["per_jury"]["hispanic"]["hist"][3]["juries"] == 3


def test_main_writes_both_files(tmp_path: Path, residents: pd.DataFrame, monkeypatch: pytest.MonkeyPatch):
    runs_path = tmp_path / "runs.jsonl"
    runs_path.write_text("\n".join(r.to_json_line() for r in [make_run("a"), make_run("b", final="B")]) + "\n")
    monkeypatch.setattr(WS, "load_resident_frame", lambda: residents)
    out = tmp_path / "web"
    out.mkdir()
    (out / "jury.json").write_text(json.dumps({"venue": "V", "seed": 1, "jury_size": 12}))
    assert WS.main(["--runs", str(runs_path), "--out-dir", str(out)]) == 0
    jury = json.loads((out / "jury.json").read_text())
    run = json.loads((out / "runs" / "featured.json").read_text())
    assert jury["venue"] == "V" and jury["typical_jury_index"] == 1 and run["run_id"] == "b"
    assert run["source"] == "engine"
