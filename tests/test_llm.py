"""Offline tests for engine.llm (no real API calls)."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Literal

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from engine import llm
from engine.llm import (
    AnthropicBackend,
    Block,
    FakeBackend,
    LLMResult,
    Usage,
    build_request,
    cost_usd,
    make_backend,
)


class Vote(BaseModel):
    verdict: Literal["guilty", "not_guilty", "undecided"]
    leaning: int
    confidence: int
    reason: str
    questions: list[str]
    reply_to_seat: int | None
    note: str | None = None


SYSTEM = [Block("case file", cache=True), Block("persona")]


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_keys(v)


# --------------------------------------------------------------------------- build_request


def test_build_request_shape():
    req = build_request("claude-haiku-5-5", "low", SYSTEM, "How do you vote?", 500, Vote)
    assert req["model"] == "claude-haiku-5-5"
    assert req["max_tokens"] == 500
    assert req["system"][0] == {"type": "text", "text": "case file", "cache_control": {"type": "ephemeral"}}
    assert req["system"][1] == {"type": "text", "text": "persona"}
    assert req["messages"] == [{"role": "user", "content": "How do you vote?"}]
    assert req["thinking"] == {"type": "disabled"}
    assert req["output_config"]["effort"] == "low"
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert "verdict" in req["output_config"]["format"]["schema"]["properties"]
    keys = set(_walk_keys(req))
    assert not keys & {"temperature", "top_p", "top_k"}


def test_build_request_without_output_model_has_no_format():
    req = build_request("claude-haiku-5-5", "medium", [Block("x")], "hi", 100)
    assert req["output_config"] == {"effort": "medium"}
    assert "cache_control" not in req["system"][0]


@pytest.mark.parametrize("effort", ["max", "xhigh"])
def test_effort_rejected_with_thinking_disabled(effort):
    with pytest.raises(ValueError):
        AnthropicBackend(effort=effort, client=object())


# --------------------------------------------------------------------------- cost


def test_cost_haiku_hand_computed():
    u = Usage(
        calls=1,
        input_tokens=1_000_000,
        output_tokens=200_000,
        cache_read_input_tokens=2_000_000,
        cache_creation_input_tokens=400_000,
    )
    # 1M*0.10 + 0.2M*0.50 + 2M*0.01 + 0.4M*0.125 = 0.10 + 0.10 + 0.02 + 0.05 = 0.27
    assert cost_usd("claude-haiku-5-5", u) == pytest.approx(0.27)


def test_cost_unknown_model_zero_and_warns_once(caplog):
    llm._warned_models.discard("mystery-model")
    with caplog.at_level(logging.WARNING, logger="engine.llm"):
        assert cost_usd("mystery-model", Usage(input_tokens=10)) == 0.0
        assert cost_usd("mystery-model", Usage(input_tokens=10)) == 0.0
    assert sum("mystery-model" in r.getMessage() for r in caplog.records) == 1


def test_usage_add():
    a = Usage(calls=1, input_tokens=5, cost_usd=0.5, refusals=1)
    a.add(Usage(calls=2, input_tokens=3, errors=1, cost_usd=0.25))
    assert (a.calls, a.input_tokens, a.errors, a.refusals, a.cost_usd) == (3, 8, 1, 1, 0.75)


# --------------------------------------------------------------------------- AnthropicBackend with a stub client


VALID_JSON = (
    '{"verdict": "guilty", "leaning": 40, "confidence": 70, "reason": "r", '
    '"questions": [], "reply_to_seat": 3, "note": null}'
)


def _response(stop_reason, text=VALID_JSON, **usage):
    u = {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": None,
         "cache_creation_input_tokens": None}
    u.update(usage)
    content = [SimpleNamespace(type="text", text=text)] if text is not None else []
    return SimpleNamespace(stop_reason=stop_reason, content=content, usage=SimpleNamespace(**u))


class StubMessages:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def _backend(result):
    backend = AnthropicBackend(client=object())
    stub = StubMessages(result)
    backend.client = SimpleNamespace(messages=stub)
    return backend, stub


def _run(backend) -> LLMResult[Vote]:
    return asyncio.run(backend.structured(SYSTEM, "vote", Vote, max_tokens=300))


def test_anthropic_normal_response():
    backend, stub = _backend(_response("end_turn", cache_read_input_tokens=2000))
    res = _run(backend)
    assert res.error is None
    assert isinstance(res.output, Vote) and res.output.verdict == "guilty"
    assert res.usage.calls == 1 and res.usage.input_tokens == 1000
    assert res.usage.cache_read_input_tokens == 2000 and res.usage.cache_creation_input_tokens == 0
    assert res.usage.cost_usd == pytest.approx((1000 * 0.10 + 100 * 0.50 + 2000 * 0.01) / 1e6)
    sent = stub.calls[0]
    assert sent["thinking"] == {"type": "disabled"} and sent["output_config"]["effort"] == "low"
    assert sent["max_tokens"] == 300


def test_anthropic_refusal():
    backend, _ = _backend(_response("refusal", text=None))
    res = _run(backend)
    assert res.output is None and res.error == "refusal"
    assert res.usage.refusals == 1 and res.usage.errors == 0 and res.usage.calls == 1


def test_anthropic_max_tokens():
    backend, _ = _backend(_response("max_tokens", text='{"verdict": "gui'))
    res = _run(backend)
    assert res.output is None and res.error == "max_tokens"
    assert res.usage.output_tokens == 100


def test_anthropic_invalid_json():
    backend, _ = _backend(_response("end_turn", text='{"verdict": "maybe"}'))
    res = _run(backend)
    assert res.output is None and res.error.startswith("invalid output")


def _http_response(status):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return httpx2.Response(status, request=req)


@pytest.mark.parametrize(
    "exc, prefix",
    [
        (anthropic.RateLimitError("slow down", response=_http_response(429), body=None), "rate_limit"),
        (anthropic.InternalServerError("boom", response=_http_response(500), body=None), "api_status_500"),
        (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.invalid")), "connection"),
    ],
)
def test_anthropic_sdk_errors_do_not_raise(exc, prefix):
    backend, _ = _backend(exc)
    res = _run(backend)
    assert res.output is None
    assert res.error.startswith(prefix)
    assert res.usage.errors == 1 and res.usage.calls == 1


# --------------------------------------------------------------------------- FakeBackend


def _fake(seed_key, model=Vote):
    return asyncio.run(FakeBackend().structured(SYSTEM, "vote", model, seed_key=seed_key))


def test_fake_deterministic():
    assert _fake("run1:juror3").output == _fake("run1:juror3").output


def test_fake_differs_by_seed():
    outs = {_fake(f"run1:juror{i}").output.model_dump_json() for i in range(10)}
    assert len(outs) > 1


def test_fake_valid_instances_and_ranges():
    for i in range(200):
        res = _fake(f"k{i}")
        out = res.output
        assert isinstance(out, Vote), res.error
        assert -100 <= out.leaning <= 100
        assert 0 <= out.confidence <= 100
        assert out.questions == []
        assert out.reason == "[fake] reason"
        assert out.reply_to_seat is None or 1 <= out.reply_to_seat <= 12
        assert res.usage.calls == 1 and res.usage.cost_usd == 0.0 and res.usage.input_tokens > 0


def test_fake_leaning_drifts_gently_across_rounds():
    leanings = [_fake(f"run1:juror3:round{r}").output.leaning for r in range(6)]
    assert all(-100 <= v <= 100 for v in leanings)
    assert all(abs(b - a) <= 12 for a, b in zip(leanings, leanings[1:]))


class Nested(BaseModel):
    vote: Vote
    flag: bool
    score: float


def test_fake_nested_model():
    out = _fake("x", Nested).output
    assert isinstance(out, Nested) and isinstance(out.vote, Vote)


# --------------------------------------------------------------------------- make_backend


def test_make_backend_fake(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "fake")
    backend = make_backend()
    assert isinstance(backend, FakeBackend) and backend.name == "fake"


def test_make_backend_anthropic_reads_env(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "anthropic")
    monkeypatch.setenv("JUROR_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("JUROR_EFFORT", "medium")
    monkeypatch.setenv("MAX_CONCURRENCY", "4")
    backend = make_backend()
    assert isinstance(backend, AnthropicBackend)
    assert (backend.name, backend.model, backend.effort) == ("anthropic", "claude-haiku-5-5", "medium")


def test_make_backend_bad_value(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "openai")
    with pytest.raises(ValueError):
        make_backend()


def test_real_backend_defaults_and_call_stats(monkeypatch):
    import asyncio as _asyncio
    import engine.llm as llm

    assert llm.DEFAULT_CONCURRENCY == 25
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    backend = llm.AnthropicBackend()
    assert backend.client.max_retries == llm.SDK_MAX_RETRIES == 10
    assert backend.call_stats() == {"calls": 0, "avg_s": 0.0, "p90_s": 0.0, "retried_responses": 0,
                                    "retried_by_status": {}}

    class R:
        def __init__(self, code):
            self.status_code = code

    for code in (200, 429, 529, 500, 400):
        _asyncio.run(backend._on_response(R(code)))
    assert backend.retried_responses == 3
    assert backend.call_stats()["retried_by_status"] == {429: 1, 500: 1, 529: 1}
    backend.call_times.extend([1.0, 2.0, 3.0, 4.0, 10.0])
    st = backend.call_stats()
    assert st["calls"] == 5 and st["avg_s"] == 4.0 and st["p90_s"] == 10.0
