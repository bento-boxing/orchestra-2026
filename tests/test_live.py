"""Terminal formatting of live events (engine/live.py) and `engine.run --live` (fake backend only)."""

from __future__ import annotations

import io
import json
import os

import pytest

from engine import run as run_mod
from engine.events import (
    JudgeInstruction,
    JuryDrawn,
    MeasurementTaken,
    PhaseStarted,
    RoundEnded,
    RoundStarted,
    RunStopped,
    SeatInfo,
    SpeakerStatement,
)
from engine.live import LiveView, Style, format_event, signed, terminal_style, wanted

PLAIN = Style(colour=False, width=100)
RID = "v3test-0001"


@pytest.fixture(autouse=True)
def restore_environ():
    """main() loads .env and sets LLM_BACKEND: keep that out of other tests."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


def measurement(**kw) -> MeasurementTaken:
    base = dict(
        run_id=RID, seat=4, resident_id="BV-00004", phase="gut", trigger="packet", pos=None, round=None,
        role=None, verdict="C", leaning=-20, confidence=60, reason="I'd want to know why he fired without looking.",
        prev_verdict=None, prev_leaning=None, leaning_delta=None, verdict_changed=False,
    )
    base.update(kw)
    return MeasurementTaken(**base)


def one(event, style=PLAIN) -> str:
    lines = format_event(event, style)
    assert len(lines) == 1, lines
    return lines[0]


# --------------------------------------------------------------------------- formatter


def test_signed_uses_real_minus():
    assert (signed(20), signed(-20), signed(0)) == ("+20", "−20", "0")


def test_jury_drawn():
    seats = tuple(SeatInfo(i, f"BV-0123{i}", "54M, white, farmer, rural", 35, 70) for i in (1, 2))
    lines = format_event(JuryDrawn(run_id=RID, seats=seats, argument_order=("P2", "D1")), PLAIN)
    assert lines[0] == f"[{RID}] jury drawn: 2 jurors, arguments in order P2 D1"
    assert lines[1] == f"[{RID}]   seat  1 BV-01231  (54M, white, farmer, rural; persuadable 35, assertive 70)"
    assert len(lines) == 3


def test_phase_started():
    assert "gut reaction" in one(PhaseStarted(run_id=RID, phase="gut", trigger="packet"))
    assert "trial" in one(PhaseStarted(run_id=RID, phase="evidence", trigger="trial"))
    line = one(PhaseStarted(run_id=RID, phase="argument", trigger="D2", pos=3, of=15, title="Fear", side="defense"))
    assert line == f"[{RID}] ── argument 3/15 D2 (defense): Fear ──"


def test_gut_measurement():
    line = one(measurement())
    assert line.startswith(f"[{RID}] gut        J4  C    −20")
    assert line.endswith('"I\'d want to know why he fired without looking."')


def test_argument_measurement_with_change():
    line = one(measurement(phase="argument", trigger="D2", pos=3, verdict="B", leaning=20, prev_verdict="C",
                           prev_leaning=-20, leaning_delta=40, verdict_changed=True))
    assert f"[{RID}] arg D2     J4  C→B  +20 (▲+40)" in line


def test_listener_moved_by_and_long_reason_truncated():
    line = one(measurement(phase="deliberation", trigger="t-03", round=2, role="listener", verdict="C",
                           leaning=-35, prev_verdict="C", prev_leaning=-30, leaning_delta=-5,
                           influenced_by="BV-00007", influenced_by_seat=7, reason="word " * 100))
    assert line.startswith(f"[{RID}] round 2    J4  C    −35 (▼−5)")
    assert "moved by J7" in line
    assert len(line) <= PLAIN.width and line.endswith('…"')


def test_speaker_measurement_hidden_unless_failed():
    ok = measurement(phase="deliberation", trigger="t-01", round=1, role="speaker")
    assert format_event(ok, PLAIN) == []
    bad = measurement(phase="deliberation", trigger="none", round=1, role="speaker", valid=False, error="refusal")
    line = one(bad)
    assert "speaker call failed" in line and "refusal" in line
    assert "call failed" in one(measurement(valid=False, error="exception: boom"))


def test_round_started_marks_swing_in_order():
    line = one(RoundStarted(run_id=RID, round=2, speakers=(7, 2, 9, 11), swing=(9,)))
    assert line == f"[{RID}] round 2    ── speakers in order: J7, J2, J9 (swing), J11 ──"


def test_statement_wrapped_in_full():
    text = "Juror 4, I hear you, but he called 911 before he ever touched that gun. " * 4
    lines = format_event(SpeakerStatement(run_id=RID, round=2, turn_id="t-05", seat=7, resident_id="BV-7",
                                          text=text, verdict="C", leaning=-40, confidence=70, prev_verdict="C",
                                          leaning_delta=-5), PLAIN)
    assert lines[0] == f"[{RID}] round 2    J7 says (C −40, ▼−5):"
    assert len(lines) > 2
    body = [ln[len(f"[{RID}] ") + 13:] for ln in lines[1:]]
    assert all(ln.startswith(f"[{RID}]") and len(ln) <= PLAIN.width for ln in lines[1:])
    assert " ".join(body) == " ".join(text.split())  # nothing cut


def test_round_ended_and_stop():
    t = {"A": 1, "B": 10, "C": 1}
    assert one(RoundEnded(run_id=RID, round=2, tally=t, verdict_changes=1)) == (
        f"[{RID}] round 2    tally A 1 · B 10 · C 1  (1 verdict change)"
    )
    assert one(RunStopped(run_id=RID, stop_reason="stalemate", rounds_used=4, final_verdict="hung", tally=t)) == (
        f"[{RID}] STOP stalemate after round 4 — hung (A 1 · B 10 · C 1)"
    )


def test_judge_instruction_line():
    ev = JudgeInstruction(run_id=RID, after_round=4, tally={"A": 1, "B": 6, "C": 5})
    assert one(ev) == (
        f"[{RID}] ⚖ judge's instruction after round 4 (A 1 · B 6 · C 5): "
        "the jury is sent back to keep deliberating"
    )
    assert wanted(ev, "all") and wanted(ev, "deliberation")


def test_colour_only_when_asked():
    coloured = Style(colour=True, width=100)
    ev = measurement(verdict="B", prev_verdict="C", verdict_changed=True, leaning_delta=5, prev_leaning=-25)
    assert "\x1b[" in one(ev, coloured)
    assert "\x1b[" not in one(ev, PLAIN)


def test_terminal_style(monkeypatch):
    class FakeTTY(io.StringIO):
        def isatty(self):
            return True

    assert terminal_style(io.StringIO()).colour is False
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert terminal_style(FakeTTY()).colour is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert terminal_style(FakeTTY()).colour is False


def test_deliberation_mode_filter():
    assert wanted(measurement(), "all")
    assert not wanted(measurement(), "deliberation")
    assert not wanted(PhaseStarted(run_id=RID, phase="gut", trigger="packet"), "deliberation")
    assert wanted(measurement(phase="deliberation", round=1, role="listener", trigger="t-01"), "deliberation")
    assert wanted(RoundStarted(run_id=RID, round=1, speakers=(1,), swing=()), "deliberation")
    assert wanted(RunStopped(run_id=RID, stop_reason="unanimous", rounds_used=1, final_verdict="B",
                             tally={"A": 0, "B": 12, "C": 0}), "deliberation")


def test_live_view_filters_run_and_writes_jsonl(tmp_path):
    out = io.StringIO()
    path = tmp_path / "events.jsonl"
    view = LiveView("all", run_id=RID, out=out, style=PLAIN, jsonl_path=path)
    view(measurement())
    view(measurement(run_id="other-0002"))
    view.close()
    assert out.getvalue().count("\n") == 1 and RID in out.getvalue()
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [(r["kind"], r["run_id"], r["seat"]) for r in rows] == [("measurement", RID, 4)]
    with pytest.raises(ValueError):
        LiveView("everything")


# --------------------------------------------------------------------------- CLI


def test_cli_live_with_fake_backend(tmp_path, capsys):
    out = tmp_path / "runs.jsonl"
    events = tmp_path / "events.jsonl"
    records = run_mod.main(["--n", "2", "--backend", "fake", "--out", str(out), "--max-rounds", "2",
                            "--prefix", "live", "--live", "--live-jsonl", str(events)])
    printed = capsys.readouterr().out
    assert "\x1b[" not in printed  # not a TTY
    for rid in ("live-0001", "live-0002"):
        assert f"[{rid}] jury drawn: 12 jurors" in printed
        assert f"[{rid}] gut " in printed and f"[{rid}] arg " in printed
        assert f"[{rid}] round 1    ── speakers in order:" in printed
        assert f"[{rid}] STOP " in printed
    # runs.jsonl still holds exactly the finished runs; events go to their own file.
    assert [json.loads(line)["run_id"] for line in out.read_text().splitlines()] == [r.run_id for r in records]
    kinds = {json.loads(line)["kind"] for line in events.read_text().splitlines()}
    assert {"jury_drawn", "measurement", "statement", "round_ended", "stopped"} <= kinds
    # --max-rounds 2 moves the config's judge's instruction to round 1.
    assert all(r.instruction_by_round == 1 for r in records)
    for r in records:
        if r.judge_instruction_round is not None:
            assert f"[{r.run_id}] ⚖ judge's instruction after round 1 (" in printed
    judge = [json.loads(line) for line in events.read_text().splitlines() if '"judge_instruction"' in line]
    assert [(e["run_id"], e["after_round"]) for e in judge] == [
        (r.run_id, 1) for r in records if r.judge_instruction_round is not None
    ]


def test_cli_live_deliberation_one_run(tmp_path, capsys):
    out = tmp_path / "runs.jsonl"
    run_mod.main(["--n", "2", "--backend", "fake", "--out", str(out), "--max-rounds", "2",
                  "--live=deliberation", "--live-run", "run-0002"])
    printed = capsys.readouterr().out
    assert "[run-0001]" not in printed
    assert "[run-0002] round 1" in printed and "[run-0002] STOP" in printed
    assert "jury drawn" not in printed and "[run-0002] gut" not in printed and "[run-0002] arg" not in printed


def test_cli_live_flag_errors(tmp_path):
    out = tmp_path / "runs.jsonl"
    with pytest.raises(SystemExit):
        run_mod.main(["--backend", "fake", "--out", str(out), "--live-run", "run-0001"])
    with pytest.raises(SystemExit):
        run_mod.main(["--backend", "fake", "--out", str(out), "--live-jsonl", str(out)])
    with pytest.raises(SystemExit):
        run_mod.main(["--backend", "fake", "--out", str(out), "--live=loud"])
    assert not out.exists()
