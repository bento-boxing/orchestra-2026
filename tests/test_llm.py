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
    is_rate_limit_or_overload,
    make_backend,
    rate_limit_delay,
)
from engine.ratelimit import RateLimiter, RateLimitSettings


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
    """`result` is returned (or raised) on every call; a list is played back in order and
    its last item repeats."""

    def __init__(self, result):
        self.results = list(result) if isinstance(result, list) else [result]
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results[min(len(self.calls), len(self.results)) - 1]
        if isinstance(result, BaseException):
            raise result
        return result


def _backend(result, clock=None, settings=None):
    """Backend with a stub client and a limiter on a virtual clock (retries don't really wait)."""
    from conftest import FakeClock

    clock = clock or FakeClock()
    limiter = RateLimiter(settings or RateLimitSettings(), clock=clock, sleep=clock.sleep)
    backend = AnthropicBackend(client=object(), limiter=limiter)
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


def _http_response(status, headers=None):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return httpx2.Response(status, request=req, headers=headers or {})


def _rate_limited(retry_after=None, body=None):
    headers = {"retry-after": str(retry_after)} if retry_after is not None else {}
    return anthropic.RateLimitError("slow down", response=_http_response(429, headers), body=body)


def _overloaded(status=529):
    body = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    cls = anthropic.OverloadedError if status == 529 else anthropic.InternalServerError
    return cls("overloaded", response=_http_response(status), body=body)


def test_anthropic_reconciles_counted_input_with_limiter():
    backend, _ = _backend(_response("end_turn", input_tokens=300, cache_creation_input_tokens=700,
                                    cache_read_input_tokens=5000, output_tokens=40))
    assert _run(backend).error is None
    s = backend.limiter.stats()
    # cache reads don't count against the input limit; cache writes do
    assert (s.peak_requests, s.peak_input_tokens, s.peak_output_tokens) == (1, 1000, 40)
    assert backend.limiter.in_window() == (1, 1000, 40)


@pytest.mark.parametrize(
    "exc, prefix, attempts",
    [
        # Not rate limits: same outcome as before (the SDK used to retry transient ones 5 times).
        (anthropic.InternalServerError("boom", response=_http_response(500), body=None), "api_status_500", 6),
        (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.invalid")), "connection", 6),
        (anthropic.BadRequestError("bad", response=_http_response(400), body=None), "api_status_400", 1),
        (anthropic.InternalServerError(
            "boom", response=_http_response(500, {"x-should-retry": "false"}), body=None), "api_status_500", 1),
    ],
)
def test_non_rate_limit_errors_unchanged(exc, prefix, attempts):
    backend, stub = _backend(exc)
    res = _run(backend)
    assert res.output is None
    assert res.error.startswith(prefix)
    assert res.usage.errors == 1 and res.usage.calls == 1
    assert len(stub.calls) == attempts
    assert backend.limiter.stats().rate_limit_retries == 0


def test_transient_error_then_success_is_valid():
    backend, stub = _backend([anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.invalid")),
                              _response("end_turn")])
    res = _run(backend)
    assert res.error is None and isinstance(res.output, Vote) and len(stub.calls) == 2


def test_429_with_retry_after_is_retried_and_succeeds():
    from conftest import FakeClock

    clock = FakeClock()
    backend, stub = _backend([_rate_limited(retry_after=7), _response("end_turn")], clock=clock)
    res = _run(backend)
    assert res.error is None and isinstance(res.output, Vote)
    assert res.usage.errors == 0 and res.usage.calls == 1
    assert len(stub.calls) == 2
    assert 7 <= clock() <= 7 * 1.1 + 0.25 + 1e-3  # honoured retry-after, small jitter on top
    stats = backend.limiter.stats()
    assert stats.rate_limit_retries == 1 and stats.rate_limit_giveups == 0
    assert stats.peak_requests == 2  # the rejected attempt still counts as a request


@pytest.mark.parametrize("exc", [_overloaded(529), _overloaded(500)])
def test_overloaded_is_retried_and_succeeds(exc):
    backend, stub = _backend([exc, exc, _response("end_turn")])
    res = _run(backend)
    assert res.error is None and len(stub.calls) == 3
    assert backend.limiter.stats().rate_limit_retries == 2


def test_persistent_429_gives_up_after_budget():
    from conftest import FakeClock

    clock = FakeClock()
    backend, stub = _backend(_rate_limited(), clock=clock)  # no retry-after: exponential backoff
    res = _run(backend)
    assert res.output is None and res.error.startswith("rate_limit")
    assert "gave up after" in res.error
    assert res.usage.errors == 1 and res.usage.calls == 1
    assert llm.RATE_LIMIT_RETRY_BUDGET_S - 61 <= clock() <= llm.RATE_LIMIT_RETRY_BUDGET_S + 1
    assert max(clock.sleeps) <= llm.RATE_LIMIT_BACKOFF_CAP_S
    stats = backend.limiter.stats()
    assert stats.rate_limit_retries == len(stub.calls) - 1 and stats.rate_limit_giveups == 1


def test_spend_limit_429_is_not_retried():
    body = {"type": "error", "error": {"type": "rate_limit_error", "message": "spend limit",
                                       "details": {"error_code": "enforced_spend_limit_reached"}}}
    exc = anthropic.EnforcedSpendLimitReachedError("spend", response=_http_response(429), body=body)
    assert not is_rate_limit_or_overload(exc)
    backend, stub = _backend(exc)
    res = _run(backend)
    assert res.error.startswith("rate_limit") and len(stub.calls) == 1


def test_rate_limit_delay_backoff_and_retry_after():
    rng = __import__("random").Random(1)
    plain = _rate_limited()
    delays = [rate_limit_delay(plain, n, rng) for n in range(10)]
    assert 0.5 <= delays[0] <= 1.0 and 1.0 <= delays[1] <= 2.0
    assert all(30 <= d <= 60 for d in delays[6:])
    assert 30 <= rate_limit_delay(_rate_limited(retry_after=30), 0, rng) <= 33.25
    ms = anthropic.RateLimitError("x", response=_http_response(429, {"retry-after-ms": "1500"}), body=None)
    assert 1.5 <= rate_limit_delay(ms, 3, rng) <= 1.9


def test_rate_limit_pauses_the_shared_limiter():
    """A 429 holds back every call sharing the limiter for the retry-after, not just the one
    that got it (the limiter's own test checks that a pause makes acquire wait)."""
    from conftest import FakeClock

    clock = FakeClock()
    backend, _ = _backend([_rate_limited(retry_after=20), _response("end_turn")], clock=clock)
    assert _run(backend).error is None
    assert backend.limiter._paused_until >= 20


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
    monkeypatch.setenv("RATE_LIMIT_RPM", "1000")
    monkeypatch.setenv("RATE_LIMIT_INPUT_TPM", "500000")
    monkeypatch.setenv("RATE_LIMIT_OUTPUT_TPM", "")
    monkeypatch.setenv("RATE_LIMIT_FRACTION", "0.5")
    backend = make_backend()
    assert isinstance(backend, AnthropicBackend)
    assert (backend.name, backend.model, backend.effort) == ("anthropic", "claude-haiku-5-5", "medium")
    assert backend.max_concurrency == 4
    assert backend.limiter.settings == RateLimitSettings(rpm=1000, input_tpm=500_000, output_tpm=None, fraction=0.5)
    assert backend.limiter.enforce


def test_make_backend_defaults(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)  # ignore the developer's .env
    for name in ("MAX_CONCURRENCY", "RATE_LIMIT_RPM", "RATE_LIMIT_INPUT_TPM", "RATE_LIMIT_OUTPUT_TPM",
                 "RATE_LIMIT_FRACTION", "JUROR_EFFORT", "JUROR_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_BACKEND", "anthropic")
    backend = make_backend()
    assert backend.max_concurrency == llm.DEFAULT_CONCURRENCY == 100
    assert backend.limiter.settings == RateLimitSettings(4000, 2_000_000, 400_000, 0.7)
    assert backend.limiter.enforce


def test_make_backend_fraction_zero_turns_limiter_off(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "anthropic")
    monkeypatch.setenv("RATE_LIMIT_FRACTION", "0")
    assert not make_backend().limiter.enforce


def test_make_backend_bad_rate_limit_env(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "anthropic")
    monkeypatch.setenv("RATE_LIMIT_FRACTION", "2")
    with pytest.raises(ValueError, match="RATE_LIMIT_FRACTION"):
        make_backend()


def test_fake_backend_feeds_limiter_without_waiting(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "fake")
    backend = make_backend()
    assert isinstance(backend, FakeBackend) and not backend.limiter.enforce
    for i in range(5):
        asyncio.run(backend.structured(SYSTEM, "vote", Vote, seed_key=f"k{i}"))
    s = backend.limiter.stats()
    assert s.peak_requests == 5 and s.peak_input_tokens > 0 and s.peak_output_tokens > 0


def test_make_backend_bad_value(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "openai")
    with pytest.raises(ValueError):
        make_backend()
