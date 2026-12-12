"""Live events from run_jury (engine/events.py), with fake backends only (no network)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest

from engine.case import load_case
from engine.events import (
    JudgeInstruction,
    JuryDrawn,
    MeasurementTaken,
    PhaseStarted,
    RoundEnded,
    RoundStarted,
    RunStopped,
    SpeakerStatement,
    describe_resident,
    tally,
)
from engine.jury import RunOptions, run_jury
from engine.llm import FakeBackend, LLMResult, Usage
from engine.persona import load_residents
from engine.prompts import JurorStatement
from engine.results import last_verdicts, verdict_history
from engine.settings import load_settings

ROOT = Path(__file__).resolve().parent.parent
CASE_JSON = ROOT / "data" / "storm_lake" / "case" / "night_knock.json"
PHASE_ORDER = {"gut": 0, "evidence": 1, "argument": 2, "deliberation": 3}


@pytest.fixture(scope="module")
def case():
    return load_case(CASE_JSON)


@pytest.fixture(scope="module")
def residents():
    return load_residents()


@pytest.fixture(scope="module")
def settings():
    return load_settings()


class Interleaving(FakeBackend):
    """FakeBackend that yields once per call, so parallel jurors really interleave."""

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        await asyncio.sleep(0)
        return await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)


class FailingSome(Interleaving):
    """Refuses every speaker call and every juror's call for argument P1."""

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        if output_model is JurorStatement or ":argument:P1:" in seed_key:
            return LLMResult(output=None, usage=Usage(calls=1, refusals=1), error="refusal")
        return await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)


def run(case, residents, settings, backend=None, on_event=None, **opts):
    opts.setdefault("run_id", "ev-test")
    opts.setdefault("seed", 11)
    return asyncio.run(
        run_jury(case, residents, backend or Interleaving(), settings, RunOptions(**opts), on_event=on_event)
    )


def collect(case, residents, settings, backend=None, **opts):
    events = []
    record = run(case, residents, settings, backend, on_event=events.append, **opts)
    return record, events


# --------------------------------------------------------------------------- order


def test_event_order(case, residents, settings):
    record, events = collect(case, residents, settings)
    assert all(e.run_id == "ev-test" for e in events)
    assert isinstance(events[0], JuryDrawn)
    assert isinstance(events[-1], RunStopped)
    assert sum(isinstance(e, (JuryDrawn, RunStopped)) for e in events) == 2

    # Phases never go backwards, and each phase is announced before its measurements.
    rank = -1
    announced: set[tuple[str, str]] = set()
    for e in events:
        if isinstance(e, PhaseStarted):
            announced.add((e.phase, e.trigger))
        if isinstance(e, (PhaseStarted, MeasurementTaken)):
            assert PHASE_ORDER[e.phase] >= rank, e
            rank = PHASE_ORDER[e.phase]
        if isinstance(e, MeasurementTaken) and e.phase != "deliberation":
            assert (e.phase, e.trigger) in announced, e
        if isinstance(e, (RoundStarted, SpeakerStatement, RoundEnded)):
            rank = PHASE_ORDER["deliberation"]

    starts = [e for e in events if isinstance(e, PhaseStarted)]
    assert [(s.phase, s.trigger) for s in starts[:2]] == [("gut", "packet"), ("evidence", "trial")]
    args = starts[2:]
    assert [s.trigger for s in args] == record.argument_order
    assert [s.pos for s in args] == list(range(1, len(record.argument_order) + 1))
    assert {s.of for s in args} == {len(record.argument_order)}
    titles = {a.id: (a.title, a.side) for a in case.arguments}
    assert all((s.title, s.side) == titles[s.trigger] for s in args)

    # Rounds: started, then statements/measurements of that round, then ended.
    current = None
    rounds_seen = []
    for e in events:
        if isinstance(e, RoundStarted):
            assert current is None
            current = e.round
            rounds_seen.append(e.round)
        elif isinstance(e, RoundEnded):
            assert e.round == current
            current = None
        elif isinstance(e, SpeakerStatement) or (isinstance(e, MeasurementTaken) and e.phase == "deliberation"):
            assert e.round == current
    assert rounds_seen == list(range(1, record.rounds_used + 1))

    # Within a round every speaker comes before every listener.
    for r in rounds_seen:
        roles = [e.role for e in events if isinstance(e, MeasurementTaken) and e.round == r]
        assert roles == sorted(roles, key=lambda x: x != "speaker")


def test_jury_drawn_matches_record(case, residents, settings):
    record, events = collect(case, residents, settings)
    drawn = events[0]
    by_id = {r.resident_id: r for r in residents}
    assert [s.seat for s in drawn.seats] == [j.seat for j in record.jurors]
    for s, j in zip(drawn.seats, record.jurors):
        assert (s.resident_id, s.persuadability, s.assertiveness) == (j.resident_id, j.persuadability, j.assertiveness)
        assert s.description == describe_resident(by_id[j.resident_id])
    assert list(drawn.argument_order) == record.argument_order


# --------------------------------------------------------------------------- values


def _check_measurements_match(record, events):
    ms = [e for e in events if isinstance(e, MeasurementTaken)]
    assert len(ms) == sum(len(j.measurements) for j in record.jurors)
    seat_of = {j.resident_id: j.seat for j in record.jurors}
    for j in record.jurors:
        mine = [e for e in ms if e.resident_id == j.resident_id]
        assert len(mine) == len(j.measurements)
        prev = None
        for e, m in zip(mine, j.measurements):
            assert e.seat == j.seat
            assert (e.phase, e.trigger, e.pos, e.round) == (m.phase, m.trigger, m.pos, m.round)
            assert (e.verdict, e.leaning, e.confidence, e.reason) == (m.verdict, m.leaning, m.confidence, m.reason)
            assert (e.influenced_by, e.question) == (m.influenced_by, m.question)
            assert e.influenced_by_seat == (seat_of[m.influenced_by] if m.influenced_by else None)
            if not e.valid:
                assert m.valid is False and m.error.startswith(e.error)
            if prev is None:
                assert (e.prev_verdict, e.prev_leaning, e.leaning_delta, e.verdict_changed) == (None, None, None, False)
            else:
                assert (e.prev_verdict, e.prev_leaning) == (prev.verdict, prev.leaning)
                assert e.leaning_delta == m.leaning - prev.leaning
                assert e.verdict_changed == (m.verdict != prev.verdict)
            assert (e.role is not None) == (m.phase == "deliberation")
            prev = m


def test_every_measurement_has_one_matching_event(case, residents, settings):
    record, events = collect(case, residents, settings)
    _check_measurements_match(record, events)
    assert any(e.influenced_by for e in events if isinstance(e, MeasurementTaken))


def test_statements_rounds_and_stop_match_record(case, residents, settings):
    record, events = collect(case, residents, settings)
    statements = [e for e in events if isinstance(e, SpeakerStatement)]
    assert [(s.turn_id, s.round, s.resident_id, s.text) for s in statements] == [
        (t.turn_id, t.round, t.speaker_id, t.text) for t in record.turns
    ]
    seat_of = {j.resident_id: j.seat for j in record.jurors}
    spoken = {(t.speaker_id, t.turn_id) for t in record.turns}
    by_turn = {m.trigger: m for j in record.jurors for m in j.measurements if (j.resident_id, m.trigger) in spoken}
    for s in statements:
        assert s.seat == seat_of[s.resident_id]
        m = by_turn[s.turn_id]
        assert (s.verdict, s.leaning, s.confidence) == (m.verdict, m.leaning, m.confidence)

    starts = {e.round: e for e in events if isinstance(e, RoundStarted)}
    for r, st in starts.items():
        assert set(st.swing) <= set(st.speakers)
        assert len(set(st.speakers)) == len(st.speakers)
        spoke = [seat_of[t.speaker_id] for t in record.turns if t.round == r]
        assert spoke == list(st.speakers)  # every call worked, so everyone picked spoke, in order

    history = verdict_history(record)
    ends = [e for e in events if isinstance(e, RoundEnded)]
    for e in ends:
        assert e.tally == tally(list(history[e.round].values()))
        before, after = history[e.round - 1], history[e.round]
        assert e.verdict_changes == sum(before[k] != after[k] for k in after)

    judge = [e for e in events if isinstance(e, JudgeInstruction)]
    assert record.judge_instruction_round is not None  # this seed's jury deadlocks
    assert [(e.after_round, e.tally) for e in judge] == [
        (record.judge_instruction_round, tally(list(history[record.judge_instruction_round].values())))
    ]
    # Right after that round's RoundEnded, before the next round starts.
    i = events.index(judge[0])
    assert isinstance(events[i - 1], RoundEnded) and events[i - 1].round == judge[0].after_round
    assert isinstance(events[i + 1], RoundStarted) and events[i + 1].round == judge[0].after_round + 1

    stop = events[-1]
    assert (stop.stop_reason, stop.rounds_used, stop.final_verdict) == (
        record.stop_reason, record.rounds_used, record.final_verdict
    )
    assert stop.tally == tally(last_verdicts(record))


def test_failed_calls_are_reported(case, residents, settings):
    record, events = collect(case, residents, settings, FailingSome())
    _check_measurements_match(record, events)
    assert not any(isinstance(e, SpeakerStatement) for e in events)
    assert record.turns == []
    failed = [e for e in events if isinstance(e, MeasurementTaken) and e.role == "speaker"]
    assert failed and all(not e.valid and e.error == "refusal" for e in failed)
    assert all(e.verdict_changed is False and e.leaning_delta == 0 for e in failed)  # carried forward
    p1 = [e for e in events if isinstance(e, MeasurementTaken) and e.trigger == "P1"]
    assert len(p1) == 12 and all(not e.valid and e.error == "refusal" for e in p1)


# --------------------------------------------------------------------------- safety


def _comparable(record):
    record.duration_s = 0.0
    return record.to_json_line()


def test_records_identical_with_and_without_on_event(case, residents, settings):
    plain = run(case, residents, settings)
    with_events, _ = collect(case, residents, settings)
    assert _comparable(plain) == _comparable(with_events)
    plain = run(case, residents, settings, FailingSome())
    with_events, _ = collect(case, residents, settings, FailingSome())
    assert _comparable(plain) == _comparable(with_events)


def test_raising_callback_does_not_break_the_run(case, residents, settings, caplog):
    calls = []

    def bad(event):
        calls.append(event)
        raise RuntimeError("dashboard down")

    with caplog.at_level(logging.WARNING, logger="engine.events"):
        record = run(case, residents, settings, on_event=bad)
    plain = run(case, residents, settings)
    assert _comparable(record) == _comparable(plain)
    assert isinstance(calls[-1], RunStopped)  # still called for every event
    warnings = [r for r in caplog.records if r.name == "engine.events"]
    assert len(warnings) == 1 and "dashboard down" in warnings[0].getMessage()


def test_async_callback_is_awaited_before_return(case, residents, settings, caplog):
    seen = []

    async def slow(event):
        await asyncio.sleep(0)
        seen.append(event)
        if isinstance(event, RoundEnded):
            raise ValueError("async boom")

    with caplog.at_level(logging.WARNING, logger="engine.events"):
        record = run(case, residents, settings, on_event=slow)
    assert isinstance(seen[0], JuryDrawn) and isinstance(seen[-1], RunStopped)
    _check_measurements_match(record, seen)
    assert len([r for r in caplog.records if r.name == "engine.events"]) == 1


def test_to_dict_is_json_ready(case, residents, settings):
    import json

    record, events = collect(case, residents, settings)
    kinds = set()
    for e in events:
        d = e.to_dict()
        kinds.add(d["kind"])
        assert d["run_id"] == "ev-test"
        json.dumps(d)
    assert kinds == {"jury_drawn", "phase_started", "measurement", "round_started", "statement", "round_ended",
                     "judge_instruction", "stopped"}
    assert record.judge_instruction_round is not None
