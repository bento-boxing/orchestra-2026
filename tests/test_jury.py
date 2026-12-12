"""End-to-end jury runs on the real case and residents, with fake backends (no network)."""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from pathlib import Path

import pytest
from pydantic import BaseModel

from engine.case import load_case
from engine.jury import PROMPT_VERSION, RunOptions, run_jury
from engine.llm import FakeBackend, LLMResult, Usage
from engine.persona import excluded_reason, load_residents
from engine.prompts import JurorMeasurement, JurorStatement
from engine.results import check_run
from engine.settings import DeliberationSettings, load_settings

ROOT = Path(__file__).resolve().parent.parent
CASE_JSON = ROOT / "data" / "storm_lake" / "case" / "night_knock.json"
SEAT_RE = re.compile(r"You are Juror (\d+)\.")


@pytest.fixture(scope="module")
def case():
    return load_case(CASE_JSON)


@pytest.fixture(scope="module")
def residents():
    return load_residents()


@pytest.fixture(scope="module")
def settings():
    return load_settings()


def run(case, residents, backend, settings, **opts):
    opts.setdefault("run_id", "run-test")
    opts.setdefault("seed", 7)
    return asyncio.run(run_jury(case, residents, backend, settings, RunOptions(**opts)))


# --------------------------------------------------------------------------- test backends


class ConsistentFake(FakeBackend):
    """FakeBackend whose verdict always agrees with its leaning, so check_run sees no
    LLM-value contradictions and only structural problems remain."""

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        res = await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)
        if res.output is not None:
            lean = res.output.leaning
            res.output.verdict = "A" if lean > 30 else "C" if lean < -30 else "B"
        return res


class CountingFake(ConsistentFake):
    """Counts calls by output model and tracks the most calls in flight at once."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: Counter[str] = Counter()
        self.in_flight = 0
        self.max_in_flight = 0

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        self.calls[output_model.__name__] += 1
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        await asyncio.sleep(0)  # yield so concurrent calls overlap
        try:
            return await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)
        finally:
            self.in_flight -= 1


class ScriptedBackend:
    """Answers every call with a fixed position chosen by `position(seat)`."""

    name = "fake"
    model = "scripted"

    def __init__(self, position) -> None:
        self.position = position

    async def structured(self, system, user, output_model: type[BaseModel], *, max_tokens=800, seed_key=""):
        seat = int(SEAT_RE.search(system[-1].text).group(1))
        verdict, leaning = self.position(seat)
        common = dict(leaning=leaning, confidence=70, verdict=verdict, reason="scripted", refs=["E1", "zzz"])
        if output_model is JurorStatement:
            out = JurorStatement(text=f"Juror {seat} speaking.", **common)
        else:
            out = JurorMeasurement(question=None, q_target=None, influenced_by_seat=None, **common)
        return LLMResult(output=out, usage=Usage(calls=1, input_tokens=10, output_tokens=5))


class FailingSpeakers(ConsistentFake):
    """Every speaker (JurorStatement) call is refused."""

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        if output_model is JurorStatement:
            return LLMResult(output=None, usage=Usage(calls=1, refusals=1), error="refusal")
        return await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)


# --------------------------------------------------------------------------- tests


def test_full_run_structure(case, residents, settings):
    r = run(case, residents, ConsistentFake(), settings)
    by_id = {x.resident_id: x for x in residents}

    assert check_run(r) == []
    assert r.schema_version == "1.1"
    assert r.mock is True
    assert r.prompt_version == PROMPT_VERSION
    assert r.case_id == case.case_id
    assert r.speaker_rule.model_dump() == settings.speaker_rule()
    assert sorted(r.argument_order) == sorted(a.id for a in case.arguments)
    assert 1 <= r.rounds_used <= r.max_rounds == settings.max_rounds
    assert r.tokens_in > 0 and r.tokens_out > 0

    assert len(r.jurors) == 12
    assert [j.seat for j in r.jurors] == list(range(1, 13))
    assert len({j.resident_id for j in r.jurors}) == 12
    for j in r.jurors:
        assert excluded_reason(by_id[j.resident_id]) is None
        assert j.foreperson is False
        ms = j.measurements
        assert [m.phase for m in ms[:2]] == ["gut", "evidence"]
        assert (ms[0].trigger, ms[1].trigger) == ("packet", "trial")
        args = ms[2:17]
        assert [m.phase for m in args] == ["argument"] * 15
        assert [m.trigger for m in args] == r.argument_order
        assert [m.pos for m in args] == list(range(1, 16))
        delib = ms[17:]
        assert delib and all(m.phase == "deliberation" for m in delib)
        assert len(delib) == r.rounds_used  # one per round, speaker or listener
        assert [m.round for m in delib] == list(range(1, r.rounds_used + 1))
        assert all(m.valid is None for m in ms)

    turn_ids = [t.turn_id for t in r.turns]
    assert len(turn_ids) == len(set(turn_ids))
    assert turn_ids == [f"t-{i:02d}" for i in range(1, len(turn_ids) + 1)]
    speakers = {j.resident_id for j in r.jurors if j.role != "listener"}
    assert {t.speaker_id for t in r.turns} == speakers
    for j in r.jurors:
        for m in j.measurements:
            if m.influenced_by is not None:
                assert m.influenced_by in speakers and m.influenced_by != j.resident_id


def test_plain_fake_only_flags_llm_values(case, residents, settings):
    """The plain FakeBackend picks verdicts at random, so some contradict the leaning.
    Those must be flagged on the row; nothing structural may be wrong."""
    for seed in range(5):
        r = run(case, residents, FakeBackend(), settings, seed=seed)
        for p in check_run(r):
            assert "contradicts leaning" in p, p
        for j in r.jurors:
            for m in j.measurements:
                if m.valid is False:
                    assert "contradicts leaning" in m.error


def test_deterministic(case, residents, settings):
    a = run(case, residents, FakeBackend(), settings, seed=11).model_dump()
    b = run(case, residents, FakeBackend(), settings, seed=11).model_dump()
    a.pop("duration_s"), b.pop("duration_s")
    assert a == b

    c = run(case, residents, FakeBackend(), settings, seed=12)
    assert {j["resident_id"] for j in a["jurors"]} != {j.resident_id for j in c.jurors}


def test_removed_argument_and_wildcard(case, residents, settings):
    r = run(case, residents, ConsistentFake(), settings, arguments_removed=("P4",), wildcards=("X6",))
    assert "P4" not in r.argument_order
    assert len(r.argument_order) == 14
    assert r.arguments_removed == ["P4"]
    assert r.wildcards == ["X6"]
    for j in r.jurors:
        assert all(m.trigger != "P4" for m in j.measurements)
        assert sum(m.phase == "argument" for m in j.measurements) == 14
    assert check_run(r) == []


def test_unknown_ids_rejected(case, residents, settings):
    with pytest.raises(ValueError):
        run(case, residents, FakeBackend(), settings, arguments_removed=("P99",))
    with pytest.raises(ValueError):
        run(case, residents, FakeBackend(), settings, wildcards=("X99",))


def test_early_stop_unanimous(case, residents, settings):
    r = run(case, residents, ScriptedBackend(lambda seat: ("C", -60)), settings)
    assert r.stop_reason == "unanimous"
    assert r.rounds_used == 1
    assert r.final_verdict == "C"
    assert check_run(r) == []
    # unknown refs are dropped, case ids kept
    assert all(m.refs == ["E1"] for j in r.jurors for m in j.measurements)
    assert all(t.refs == ["E1"] for t in r.turns)


def test_no_agreement_hangs(case, residents, settings):
    r = run(case, residents, ScriptedBackend(lambda seat: ("A", 60) if seat % 2 else ("C", -60)), settings)
    assert r.stop_reason == "max_rounds"
    assert r.rounds_used == r.max_rounds == settings.max_rounds
    assert r.final_verdict == "hung"
    assert check_run(r) == []


def test_failed_speaker_calls(case, residents, settings):
    r = run(case, residents, FailingSpeakers(), settings)  # must not raise
    assert r.turns == []
    speakers = [j for j in r.jurors if j.role != "listener"]
    assert speakers
    for j in speakers:
        delib = [m for m in j.measurements if m.phase == "deliberation"]
        assert len(delib) == r.rounds_used
        for m in delib:
            assert m.valid is False
            assert m.error.startswith("refusal")
            assert m.trigger == "none"
        last_arg = [m for m in j.measurements if m.phase == "argument"][-1]
        assert (delib[0].leaning, delib[0].verdict) == (last_arg.leaning, last_arg.verdict)
    # Listeners have no turn to point at either: flagged by mark_invalid, not raised.
    for j in r.jurors:
        for m in j.measurements:
            if m.phase == "deliberation":
                assert m.valid is False
    # Only measurement-level problems (deliberation triggers); the run itself is consistent.
    problems = check_run(r)
    assert problems and all("(deliberation none)" in p for p in problems)


def test_call_count_and_concurrency(case, residents, settings):
    backend = CountingFake()
    r = run(case, residents, backend, settings)
    total = sum(backend.calls.values())
    assert total == 12 + 12 + 12 * 15 + 12 * r.rounds_used
    assert backend.calls["JurorStatement"] == len(r.turns)
    # The 180 argument calls are issued together.
    assert backend.max_in_flight >= 12 * 15


def test_small_majority_jury(case, residents):
    s = DeliberationSettings(jury_size=6, decision_rule="majority_5", max_rounds=2)
    r = run(case, residents, ConsistentFake(), s)
    assert len(r.jurors) == 6
    assert r.rounds_used <= 2
    assert check_run(r) == []
