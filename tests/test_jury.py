"""End-to-end jury runs on the real case and residents, with fake backends (no network)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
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
ROUND_RE = re.compile(r":round(\d+)$")  # engine seed_key suffix; 0 before deliberation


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
    """Counts calls by output model and tracks the most calls (and argument calls) in flight at once."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: Counter[str] = Counter()
        self.in_flight = 0
        self.max_in_flight = 0
        self.max_in_flight_args = 0
        self.in_flight_args = 0

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        self.calls[output_model.__name__] += 1
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        is_arg = ":argument:" in seed_key
        self.in_flight_args += is_arg
        self.max_in_flight_args = max(self.max_in_flight_args, self.in_flight_args)
        await asyncio.sleep(0)  # yield so concurrent calls overlap
        try:
            return await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)
        finally:
            self.in_flight -= 1
            self.in_flight_args -= is_arg


class ScriptedBackend:
    """Answers every call with a fixed position chosen by `position(seat)`, or by
    `position(seat, round_)` when `by_round` (round_ 0 = before deliberation)."""

    name = "fake"
    model = "scripted"

    def __init__(self, position, *, by_round: bool = False) -> None:
        self.position = position
        self.by_round = by_round

    async def structured(self, system, user, output_model: type[BaseModel], *, max_tokens=800, seed_key=""):
        seat = int(SEAT_RE.search(system[-1].text).group(1))
        if self.by_round:
            verdict, leaning = self.position(seat, int(ROUND_RE.search(seed_key).group(1)))
        else:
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
    assert r.schema_version == "1.3"
    assert r.mock is True
    assert r.prompt_version == PROMPT_VERSION == "v4"
    assert (r.judge_instruction, r.instruction_by_round) == (True, settings.instruction_by_round) == (True, 6)
    assert r.case_id == case.case_id
    assert r.speaker_rule.model_dump() == settings.speaker_rule()
    assert r.speaker_rule.rotate is True
    assert r.stalemate_rounds == settings.stalemate_rounds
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
    # role = what the juror did in round 1.
    round1 = {j.resident_id for j in r.jurors if j.role != "listener"}
    assert {t.speaker_id for t in r.turns if t.round == 1} == round1
    assert sum(j.role == "swing" for j in r.jurors) == settings.swing_speakers
    spoke_in = {rd: [t.speaker_id for t in r.turns if t.round == rd] for rd in range(1, r.rounds_used + 1)}
    for rd, ids in spoke_in.items():
        assert len(ids) == len(set(ids))  # nobody twice in a round
    for j in r.jurors:
        for m in j.measurements:
            if m.influenced_by is not None:
                assert m.influenced_by in spoke_in[m.round] and m.influenced_by != j.resident_id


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


def test_unanimous_beats_stalemate_at_round_1(case, residents):
    # Already unanimous before deliberation and unchanged: unanimous still wins.
    s = DeliberationSettings(stalemate_rounds=1)
    r = run(case, residents, ScriptedBackend(lambda seat: ("A", 70)), s)
    assert (r.stop_reason, r.rounds_used, r.final_verdict) == ("unanimous", 1, "A")
    assert check_run(r) == []


def seven_five(seat: int):
    return ("A", 60) if seat <= 7 else ("C", -60)


def test_stalemate_7_5(case, residents, settings):
    """The real-run failure: 7 A / 5 C every round. Stalled after round 3, so the judge
    gives the instruction; stalled for 3 more rounds after it, so a stalemate at round 6."""
    r = run(case, residents, ScriptedBackend(seven_five), settings)
    assert settings.stalemate_rounds == 3 and settings.judge_instruction
    assert r.judge_instruction_round == 3
    assert r.stop_reason == "stalemate"
    assert r.rounds_used == 6
    assert r.final_verdict == "hung"
    assert check_run(r) == []
    # Different jurors speak each round, and the C minority is heard every time.
    seat = {j.resident_id: j.seat for j in r.jurors}
    by_round = {rd: [seat[t.speaker_id] for t in r.turns if t.round == rd] for rd in (1, 2, 3)}
    assert set(by_round[1]) != set(by_round[2]) != set(by_round[3])
    # The swing slot rotates too: nobody speaks in all three rounds.
    assert not set(by_round[1]) & set(by_round[2]) & set(by_round[3])
    for seats in by_round.values():
        assert len(seats) == len(set(seats)) == 5
        assert sum(s > 7 for s in seats) >= 2


def test_stalemate_7_5_without_judge_instruction(case, residents, settings):
    """judge_instruction off: today's behaviour, and the record has no 1.3 keys."""
    s = dataclasses.replace(settings, judge_instruction=False)
    r = run(case, residents, ScriptedBackend(seven_five), s)
    assert (r.stop_reason, r.rounds_used, r.judge_instruction_round) == ("stalemate", 3, None)
    assert check_run(r) == []
    data = json.loads(r.to_json_line())
    assert not {"judge_instruction", "instruction_by_round", "judge_instruction_round"} & set(data)


def converges_after(instruction_round: int):
    """7 A / 5 C until the judge's instruction, then everyone moves to B."""
    def position(seat: int, round_: int):
        return ("B", 20) if round_ > instruction_round else seven_five(seat)
    return position


def test_judge_instruction_then_unanimous(case, residents, settings):
    r = run(case, residents, ScriptedBackend(converges_after(3), by_round=True), settings)
    assert (r.judge_instruction_round, r.stop_reason, r.rounds_used, r.final_verdict) == (3, "unanimous", 4, "B")
    assert check_run(r) == []


def test_judge_instruction_by_round_when_verdicts_keep_changing(case, residents, settings):
    r = run(case, residents, ScriptedBackend(flipping, by_round=True), settings)
    assert (r.judge_instruction_round, r.stop_reason, r.rounds_used) == (6, "max_rounds", 9)
    assert check_run(r) == []


class PromptRecorder(ScriptedBackend):
    def __init__(self, position, **kw) -> None:
        super().__init__(position, **kw)
        self.delib: list[tuple[int, str]] = []  # (round, user prompt)

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        if ":deliberation:" in seed_key:
            self.delib.append((int(ROUND_RE.search(seed_key).group(1)), user))
        return await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)


def test_prompts_carry_the_instruction_only_after_it(case, residents, settings):
    from engine.prompts import JUDGE_INSTRUCTION, judge_instruction_text

    backend = PromptRecorder(seven_five)
    r = run(case, residents, backend, settings)
    assert r.judge_instruction_round == 3
    assert len(backend.delib) == 12 * r.rounds_used
    for round_, user in backend.delib:
        if round_ <= 3:
            assert JUDGE_INSTRUCTION not in user and "judge's further instruction" not in user
        else:
            assert user.endswith(judge_instruction_text(3))
            assert "after round 3" in user


def test_stalemate_disabled_runs_to_max(case, residents, settings):
    s = DeliberationSettings(stalemate_rounds=0)
    r = run(case, residents, ScriptedBackend(lambda seat: ("A", 60) if seat % 2 else ("C", -60)), s)
    assert r.stop_reason == "max_rounds"
    assert r.rounds_used == r.max_rounds == 6
    assert r.final_verdict == "hung"
    assert check_run(r) == []


def flipping(seat: int, round_: int):
    """Juror 1 changes verdict every round, everyone else stays split: never stalls."""
    if seat == 1:
        return ("A", 60) if round_ % 2 else ("C", -60)
    return ("A", 60) if seat % 2 else ("C", -60)


def test_max_rounds_when_verdicts_keep_changing(case, residents, settings):
    r = run(case, residents, ScriptedBackend(flipping, by_round=True), settings)
    assert r.stop_reason == "max_rounds"
    assert r.rounds_used == r.max_rounds == settings.max_rounds
    assert r.final_verdict == "hung"
    assert check_run(r) == []
    # Rotation: across 6 rounds most of the jury gets a turn, never twice in one round.
    speakers = [t.speaker_id for t in r.turns]
    assert len(set(speakers)) >= 10
    for rd in range(1, r.rounds_used + 1):
        ids = [t.speaker_id for t in r.turns if t.round == rd]
        assert len(ids) == len(set(ids))


def test_rotation_same_seed_same_picks(case, residents, settings):
    backend = lambda: ScriptedBackend(flipping, by_round=True)  # noqa: E731
    a = run(case, residents, backend(), settings, seed=5)
    b = run(case, residents, backend(), settings, seed=5)
    assert [(t.round, t.speaker_id) for t in a.turns] == [(t.round, t.speaker_id) for t in b.turns]
    assert [j.role for j in a.jurors] == [j.role for j in b.jurors]


def test_failed_speaker_calls(case, residents, settings):
    r = run(case, residents, FailingSpeakers(), settings)  # must not raise
    assert r.turns == []
    speakers = [j for j in r.jurors if j.role != "listener"]  # round-1 speakers
    assert speakers
    for j in speakers:
        delib = [m for m in j.measurements if m.phase == "deliberation"]
        assert len(delib) == r.rounds_used
        assert delib[0].valid is False and delib[0].error.startswith("refusal")
        for m in delib:
            assert m.valid is False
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
    # Each juror's argument calls run in order, but the 12 jurors run in parallel.
    assert backend.max_in_flight_args == 12


def test_small_majority_jury(case, residents):
    s = DeliberationSettings(jury_size=6, decision_rule="majority_5", max_rounds=2)
    r = run(case, residents, ConsistentFake(), s)
    assert len(r.jurors) == 6
    assert r.rounds_used <= 2
    assert check_run(r) == []


# --------------------------------------------------------------------------- v3: own position


PREV_RE = re.compile(
    r"Your position before (this argument|this round) was: verdict ([ABC]), leaning ([+-]?\d+), "
    r"confidence (\d+)\. Your reason then: (.*)\n"
)


class EchoBackend:
    """Each answer encodes a per-juror call counter, so a call's prompt shows exactly which
    previous answer it was given. Optionally fails chosen argument calls."""

    name = "fake"
    model = "echo"

    def __init__(self, fail_args: frozenset[str] = frozenset(), sleep_seat: int | None = None) -> None:
        self.n: Counter[int] = Counter()
        self.seen: dict[int, list[tuple[str, str, int, int, str]]] = {}  # seat -> (key, verdict, leaning, conf, reason)
        self.fail_args = fail_args
        self.sleep_seat = sleep_seat

    async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
        seat = int(SEAT_RE.search(system[-1].text).group(1))
        if seat == self.sleep_seat:
            await asyncio.sleep(0)  # let other jurors interleave
        m = PREV_RE.search(user)
        if m:
            self.seen.setdefault(seat, []).append(
                (seed_key, m.group(2), int(m.group(3)), int(m.group(4)), m.group(5))
            )
        self.n[seat] += 1
        k = self.n[seat]
        if ":argument:" in seed_key and seed_key.split(":")[3] in self.fail_args:
            return LLMResult(output=None, usage=Usage(calls=1, errors=1), error="boom")
        leaning = (seat * 7 + k * 3) % 90 + 1  # positive -> verdict A or B
        verdict = "A" if leaning > 30 else "B"
        common = dict(leaning=leaning, confidence=k, verdict=verdict, reason=f"seat {seat} call {k}", refs=[])
        if output_model is JurorStatement:
            out = JurorStatement(text=f"Juror {seat} speaking.", **common)
        else:
            out = JurorMeasurement(question=None, q_target=None, influenced_by_seat=None, **common)
        return LLMResult(output=out, usage=Usage(calls=1, input_tokens=10, output_tokens=5))


def _expected(m):
    return (m.verdict, m.leaning, m.confidence, f'"{m.reason}"' if m.reason else "(none given)")


def test_argument_calls_see_previous_position_in_order(case, residents, settings):
    backend = EchoBackend(sleep_seat=3)
    r = run(case, residents, backend, settings)
    for j in r.jurors:
        ms = j.measurements
        seen = backend.seen[j.seat]
        args = [s for s in seen if ":argument:" in s[0]]
        assert [s[0].split(":")[3] for s in args] == r.argument_order  # in order, one each
        # argument k sees measurement k-1 (the trial measurement for the first argument)
        for k, s in enumerate(args):
            prev = ms[1 + k]
            assert s[1:] == _expected(prev), (j.seat, k)
        assert ms[1].phase == "evidence" and args[0][1:] == _expected(ms[1])
        # deliberation calls see the latest measurement before that call
        delib = [s for s in seen if ":deliberation:" in s[0]]
        assert len(delib) == r.rounds_used
        for rd, s in enumerate(delib, start=1):
            before = [m for m in ms if not (m.phase == "deliberation" and m.round >= rd)][-1]
            assert s[1:] == _expected(before), (j.seat, rd)


def test_failed_argument_call_carries_position_forward(case, residents, settings):
    order = run(case, residents, ConsistentFake(), settings).argument_order  # same seed, same order
    failed = order[4]
    backend = EchoBackend(fail_args=frozenset({failed}))
    r = run(case, residents, backend, settings)
    assert r.argument_order == order
    for j in r.jurors:
        ms = j.measurements
        bad = ms[2 + 4]
        assert bad.trigger == failed and bad.valid is False and bad.error.startswith("boom")
        good_before = ms[2 + 3]
        assert (bad.verdict, bad.leaning, bad.confidence, bad.reason) == (
            good_before.verdict, good_before.leaning, good_before.confidence, good_before.reason
        )
        nxt = [s for s in backend.seen[j.seat] if f":argument:{order[5]}:" in s[0]][0]
        assert nxt[1:] == _expected(good_before)


def test_persuadability_line_matches_juror(case, residents, settings):
    from engine.prompts import persuadability_note

    prompts: list[tuple[int, str]] = []

    class NoteBackend(ConsistentFake):
        async def structured(self, system, user, output_model, *, max_tokens=800, seed_key=""):
            if ":argument:" in seed_key or ":deliberation:" in seed_key:
                prompts.append((int(SEAT_RE.search(system[-1].text).group(1)), user))
            return await super().structured(system, user, output_model, max_tokens=max_tokens, seed_key=seed_key)

    from engine.prompts import judge_instruction_text

    r = run(case, residents, NoteBackend(), settings)
    by_seat = {j.seat: j.persuadability for j in r.jurors}
    assert len(prompts) == 12 * 15 + 12 * r.rounds_used
    tail = "\n\n" + judge_instruction_text(r.judge_instruction_round) if r.judge_instruction_round else None
    for seat, user in prompts:
        if tail and user.endswith(tail):  # after the judge's instruction it closes the prompt
            user = user.removesuffix(tail)
        assert user.endswith(persuadability_note(by_seat[seat])), seat
