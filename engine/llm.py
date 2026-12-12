"""LLM backends for juror calls: one structured-output request per juror turn.

Two backends share one interface (`LLMBackend.structured`):

- `AnthropicBackend`: real Claude calls (Haiku 5.5 by default), thinking off, low effort,
  structured output constrained to a pydantic model's JSON schema.
- `FakeBackend`: free, deterministic outputs built by introspecting the pydantic model,
  for dry runs and tests.

`make_backend()` picks one from the environment (see `.env.example`), with one shared
`RateLimiter` (engine/ratelimit.py) that paces every call to a fraction of the account's
per-minute limits. Rate-limit (429) and overloaded (529) answers are waited out and retried
for up to 15 minutes per call instead of becoming invalid measurements.

Smoke test (makes ONE tiny real call, needs credentials: `ant auth login` or ANTHROPIC_API_KEY):

    uv run python -m engine.llm --smoke
"""

from __future__ import annotations

import asyncio
import datetime
import email.utils
import hashlib
import json
import logging
import os
import random
import re
import time
import types
from dataclasses import dataclass
from typing import Any, Generic, Literal, Protocol, TypeVar, Union, get_args, get_origin

import anthropic
import pydantic
from pydantic import BaseModel

from engine.ratelimit import RateLimiter, RateLimitSettings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# USD per million tokens: (input, output). Check https://platform.claude.com/docs/en/about-claude/pricing
# before relying on these numbers. Haiku 5.5's price is for prompts up to 100K tokens (juror prompts
# are far below that). Cache reads cost 0.1x the input rate, cache writes (5-minute TTL) 1.25x.
PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
CACHE_READ_MULTIPLIER = 0.1
CACHE_WRITE_MULTIPLIER = 1.25

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_EFFORT = "low"
# Upper bound on calls in flight; the rate limiter, not this, sets the pace.
DEFAULT_CONCURRENCY = 100

# 429 / 529 handling: wait (honouring retry-after) and retry for up to this long per call.
RATE_LIMIT_RETRY_BUDGET_S = 15 * 60
RATE_LIMIT_BACKOFF_CAP_S = 60.0
# Other transient failures (connection errors, timeouts, 408/409/5xx) keep the SDK's old policy:
# up to 5 retries with 0.5 s .. 8 s exponential backoff, then the call fails.
TRANSIENT_RETRIES = 5
TRANSIENT_BACKOFF_CAP_S = 8.0
# 429s that waiting won't fix.
SPEND_LIMIT_ERROR_CODES = frozenset({"contract_spend_limit_reached", "enforced_spend_limit_reached"})
# Haiku 5.5 accepts thinking={"type": "disabled"} only at these effort levels.
EFFORTS_WITH_THINKING_DISABLED = ("low", "medium", "high")


# --------------------------------------------------------------------------- data types


@dataclass(frozen=True)
class Block:
    """One system-prompt text block."""

    text: str
    cache: bool = False  # put a prompt-cache breakpoint after this system block


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    refusals: int = 0
    errors: int = 0
    cost_usd: float = 0.0

    def add(self, other: "Usage") -> None:
        """Add `other` into this Usage in place."""
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_input_tokens += other.cache_read_input_tokens
        self.cache_creation_input_tokens += other.cache_creation_input_tokens
        self.refusals += other.refusals
        self.errors += other.errors
        self.cost_usd += other.cost_usd


@dataclass
class LLMResult(Generic[T]):
    output: T | None  # None if the call was refused, failed, or returned invalid output
    usage: Usage
    error: str | None = None


class LLMBackend(Protocol):
    name: str  # "anthropic" or "fake"
    model: str

    async def structured(
        self,
        system: list[Block],
        user: str,
        output_model: type[T],
        *,
        max_tokens: int = 800,
        seed_key: str = "",
    ) -> LLMResult[T]: ...


# --------------------------------------------------------------------------- cost

_warned_models: set[str] = set()


def cost_usd(model: str, usage: Usage) -> float:
    """Cost of `usage` on `model` in USD. Unknown model -> 0.0 with a one-time warning."""
    prices = PRICES_PER_MTOK.get(model)
    if prices is None:
        if model not in _warned_models:
            _warned_models.add(model)
            log.warning("No price known for model %r; reporting cost 0.0", model)
        return 0.0
    in_rate, out_rate = prices
    return (
        usage.input_tokens * in_rate
        + usage.output_tokens * out_rate
        + usage.cache_read_input_tokens * in_rate * CACHE_READ_MULTIPLIER
        + usage.cache_creation_input_tokens * in_rate * CACHE_WRITE_MULTIPLIER
    ) / 1_000_000


# --------------------------------------------------------------------------- Anthropic backend


def build_request(
    model: str,
    effort: str,
    system: list[Block],
    user: str,
    max_tokens: int,
    output_model: type[BaseModel] | None = None,
) -> dict[str, Any]:
    """Keyword arguments for `client.messages.create` (pure, no client needed).

    Thinking is disabled and depth is set by `output_config.effort`. No temperature/top_p/top_k
    (current models reject them) and no assistant prefill. With `output_model`, the response is
    constrained to its JSON schema via `output_config.format`.
    """
    system_blocks: list[dict[str, Any]] = []
    for block in system:
        item: dict[str, Any] = {"type": "text", "text": block.text}
        if block.cache:
            item["cache_control"] = {"type": "ephemeral"}
        system_blocks.append(item)

    output_config: dict[str, Any] = {"effort": effort}
    if output_model is not None:
        # Same strict-schema transform that `messages.parse(output_format=...)` applies.
        output_config["format"] = {
            "type": "json_schema",
            "schema": anthropic.transform_schema(output_model),
        }

    return {
        "model": model,
        "max_tokens": max_tokens,
        "system": system_blocks,
        "messages": [{"role": "user", "content": user}],
        "thinking": {"type": "disabled"},
        "output_config": output_config,
    }


def _usage_from_response(model: str, response: Any) -> Usage:
    u = getattr(response, "usage", None)

    def tok(name: str) -> int:
        return int(getattr(u, name, None) or 0) if u is not None else 0

    usage = Usage(
        calls=1,
        input_tokens=tok("input_tokens"),
        output_tokens=tok("output_tokens"),
        cache_read_input_tokens=tok("cache_read_input_tokens"),
        cache_creation_input_tokens=tok("cache_creation_input_tokens"),
    )
    usage.cost_usd = cost_usd(model, usage)
    return usage


def _retry_after_s(error: Exception) -> float | None:
    """Seconds from `retry-after-ms` / `retry-after` (seconds or HTTP date), if the error has them."""
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw_ms = headers.get("retry-after-ms")
    if raw_ms is not None:
        try:
            return max(0.0, float(raw_ms) / 1000)
        except ValueError:
            pass
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return max(0.0, (when - datetime.datetime.now(datetime.timezone.utc)).total_seconds())


def _error_type(error: anthropic.APIStatusError) -> str | None:
    kind = getattr(error, "type", None)
    if kind:
        return str(kind)
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        inner = body.get("error")
        if isinstance(inner, dict) and isinstance(inner.get("type"), str):
            return inner["type"]
    return None


def is_rate_limit_or_overload(error: BaseException) -> bool:
    """429 rate limit (not a spend limit) or 529 / overloaded_error: worth waiting out."""
    if isinstance(error, anthropic.RateLimitError):
        return getattr(error, "error_code", None) not in SPEND_LIMIT_ERROR_CODES
    if isinstance(error, anthropic.APIStatusError):
        return error.status_code == 529 or _error_type(error) == "overloaded_error"
    return False


def _is_transient(error: BaseException) -> bool:
    """Failures the SDK used to retry for us (it runs with max_retries=0 now)."""
    if isinstance(error, anthropic.APIConnectionError):  # includes timeouts
        return True
    if isinstance(error, anthropic.APIStatusError):
        should_retry = error.response.headers.get("x-should-retry")
        if should_retry in ("true", "false"):
            return should_retry == "true"
        return error.status_code in (408, 409) or error.status_code >= 500
    return False


def rate_limit_delay(error: BaseException, attempt: int, rng: random.Random | None = None) -> float:
    """Wait before retry `attempt` (0-based) of a 429/529: retry-after plus up to 10% jitter
    (never earlier than asked), else exponential backoff 1 s, 2 s, 4 s ... capped at 60 s, with
    jitter so calls rejected together don't all come back together."""
    rng = rng or random
    after = _retry_after_s(error)
    if after is not None:
        return after + rng.uniform(0.0, 0.1 * after + 0.25)
    base = min(RATE_LIMIT_BACKOFF_CAP_S, 2.0 ** attempt)
    return base * rng.uniform(0.5, 1.0)


def _transient_delay(error: BaseException, attempt: int) -> float:
    after = _retry_after_s(error)
    if after is not None and 0 < after <= 60:
        return after
    return min(0.5 * 2.0 ** attempt, TRANSIENT_BACKOFF_CAP_S) * (1 - 0.25 * random.random())


def _error_label(error: Exception) -> str:
    if isinstance(error, anthropic.RateLimitError):
        return f"rate_limit: {error.message}"
    if isinstance(error, anthropic.APIStatusError):
        return f"api_status_{error.status_code}: {error.message}"
    if isinstance(error, anthropic.APIConnectionError):
        return f"connection: {error.message}"
    return f"{type(error).__name__}: {error}"


class AnthropicBackend:
    """Real Claude calls. Credentials come from the SDK's normal resolution
    (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an `ant auth login` profile).

    Every call goes through `self.limiter` (shared by all calls of this backend) and the
    `max_concurrency` semaphore. The SDK client runs with max_retries=0: this class does the
    retrying, so 429/529 waits are counted, paced by the limiter and allowed a long budget.
    """

    name = "anthropic"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        effort: str = DEFAULT_EFFORT,
        max_concurrency: int = DEFAULT_CONCURRENCY,
        client: Any = None,
        limiter: RateLimiter | None = None,
        retry_budget_s: float = RATE_LIMIT_RETRY_BUDGET_S,
    ) -> None:
        if effort not in EFFORTS_WITH_THINKING_DISABLED:
            raise ValueError(
                f"JUROR_EFFORT={effort!r} is not allowed: jurors run with thinking disabled, "
                f"which Claude accepts only at effort {', '.join(EFFORTS_WITH_THINKING_DISABLED)}"
            )
        if max_concurrency < 1:
            raise ValueError(f"MAX_CONCURRENCY must be >= 1, got {max_concurrency}")
        self.model = model
        self.effort = effort
        self.max_concurrency = max_concurrency
        self.client = client if client is not None else anthropic.AsyncAnthropic(max_retries=0)
        self.limiter = limiter if limiter is not None else RateLimiter()
        self.retry_budget_s = retry_budget_s
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def structured(
        self,
        system: list[Block],
        user: str,
        output_model: type[T],
        *,
        max_tokens: int = 800,
        seed_key: str = "",  # unused: real calls are not seeded
    ) -> LLMResult[T]:
        request = build_request(self.model, self.effort, system, user, max_tokens, output_model)
        limiter = self.limiter
        est_input, est_output = limiter.estimate(request)
        started = limiter.clock()
        rate_limit_retries = 0
        transient_retries = 0

        while True:
            error: Exception | None = None
            async with self._semaphore:
                reservation = await limiter.acquire(est_input, est_output)
                sent = time.monotonic()
                try:
                    response = await self.client.messages.create(**request)
                except BaseException as exc:
                    limiter.note_api_time(time.monotonic() - sent)
                    limiter.release_failed(reservation)  # keep the estimate: conservative
                    if not isinstance(exc, (anthropic.APIStatusError, anthropic.APIConnectionError)):
                        raise
                    error = exc
                else:
                    limiter.note_api_time(time.monotonic() - sent)
                    usage = _usage_from_response(self.model, response)
                    limiter.reconcile(
                        reservation,
                        usage.input_tokens + usage.cache_creation_input_tokens,
                        usage.output_tokens,
                    )
            if error is None:
                break

            # Waits happen outside the semaphore so they don't hold a slot.
            if is_rate_limit_or_overload(error):
                delay = rate_limit_delay(error, rate_limit_retries)
                elapsed = limiter.clock() - started
                if elapsed + delay > self.retry_budget_s:
                    limiter.note_rate_limit_giveup()
                    return self._failed(
                        f"{_error_label(error)} (gave up after {rate_limit_retries} "
                        f"rate-limit/overload retries over {elapsed:.0f}s)"
                    )
                rate_limit_retries += 1
                limiter.note_rate_limit_retry()
                limiter.pause(delay)  # hold back other calls too, instead of piling on
                log.info("%s; retry %d in %.1fs", _error_label(error), rate_limit_retries, delay)
                await limiter.sleep(delay)
                continue
            if _is_transient(error) and transient_retries < TRANSIENT_RETRIES:
                delay = _transient_delay(error, transient_retries)
                transient_retries += 1
                await limiter.sleep(delay)
                continue
            return self._failed(_error_label(error))

        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason == "refusal":
            usage.refusals = 1
            return LLMResult(output=None, usage=usage, error="refusal")
        if stop_reason == "max_tokens":
            return LLMResult(output=None, usage=usage, error="max_tokens")

        text = next(
            (b.text for b in (getattr(response, "content", None) or []) if getattr(b, "type", None) == "text"),
            None,
        )
        if text is None:
            return LLMResult(output=None, usage=usage, error=f"no text block (stop_reason={stop_reason})")
        try:
            output = output_model.model_validate_json(text)
        except pydantic.ValidationError as e:
            return LLMResult(output=None, usage=usage, error=f"invalid output: {e}")
        return LLMResult(output=output, usage=usage)

    @staticmethod
    def _failed(error: str) -> LLMResult[Any]:
        log.warning("LLM call failed: %s", error)
        return LLMResult(output=None, usage=Usage(calls=1, errors=1), error=error)


# --------------------------------------------------------------------------- fake backend

_ROUND_RE = re.compile(r"(?:round|rnd|step)[=:_\-]?(\d+)", re.IGNORECASE)


def _is_optional(annotation: Any) -> tuple[bool, Any]:
    """(True, inner) for `X | None` / Optional[X] with a single non-None member."""
    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) < len(get_args(annotation)):
            return True, args[0] if len(args) == 1 else Union[tuple(args)]  # type: ignore[return-value]
    return False, annotation


class _Faker:
    def __init__(self, rng: random.Random, seed_key: str) -> None:
        self.rng = rng
        self.seed_key = seed_key

    def leaning(self) -> int:
        """Leaning in -100..100. If the seed key names a round (e.g. "...:round3"), the same juror
        starts from a base leaning (seeded without the round) and drifts a few points per round."""
        m = _ROUND_RE.search(self.seed_key)
        if not m:
            return self.rng.randint(-100, 100)
        stable_key = _ROUND_RE.sub("", self.seed_key)
        base_rng = random.Random(hashlib.sha256(stable_key.encode()).digest())
        value = base_rng.randint(-80, 80)
        for _ in range(int(m.group(1))):
            value += base_rng.randint(-12, 12)
        return max(-100, min(100, value))

    def value(self, name: str, annotation: Any) -> Any:
        rng = self.rng
        optional, inner = _is_optional(annotation)
        lname = name.lower()

        if lname.endswith("_seat"):
            if optional and rng.random() < 0.4:
                return None
            return rng.randint(1, 12)
        if optional and rng.random() < 0.25:
            return None

        origin = get_origin(inner)
        if origin is Literal:
            return rng.choice(get_args(inner))
        if origin is Union or origin is types.UnionType:
            return self.value(name, rng.choice(get_args(inner)))
        if origin in (list, tuple, set, frozenset):
            return []
        if origin is dict:
            return {}
        if inner is bool:
            return rng.random() < 0.5
        if inner is int:
            if "leaning" in lname:
                return self.leaning()
            return rng.randint(0, 100)  # confidence and any other int
        if inner is float:
            return round(rng.random(), 3)
        if inner is str:
            return f"[fake] {name}"
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            return self.model(inner)
        if inner is type(None):
            return None
        return None

    def model(self, output_model: type[BaseModel]) -> dict[str, Any]:
        return {
            name: self.value(name, info.annotation) for name, info in output_model.model_fields.items()
        }


class FakeBackend:
    """Free, deterministic outputs for any pydantic v2 model (no network).

    Its limiter never waits (fake calls are instant); it only records the fake usage, so the
    batch summary's rate line still works."""

    name = "fake"

    def __init__(self, model: str = "fake", limiter: RateLimiter | None = None) -> None:
        self.model = model
        self.limiter = limiter if limiter is not None else RateLimiter(enforce=False)

    async def structured(
        self,
        system: list[Block],
        user: str,
        output_model: type[T],
        *,
        max_tokens: int = 800,
        seed_key: str = "",
    ) -> LLMResult[T]:
        seed = hashlib.sha256((seed_key + output_model.__name__).encode()).digest()
        data = _Faker(random.Random(seed), seed_key).model(output_model)
        prompt_chars = sum(len(b.text) for b in system) + len(user)
        usage = Usage(
            calls=1,
            input_tokens=prompt_chars // 4,
            output_tokens=len(json.dumps(data)) // 4,
        )
        reservation = await self.limiter.acquire(usage.input_tokens, usage.output_tokens)
        self.limiter.reconcile(reservation, usage.input_tokens, usage.output_tokens)
        try:
            output = output_model.model_validate(data)
        except pydantic.ValidationError as e:
            return LLMResult(output=None, usage=usage, error=f"invalid output: {e}")
        return LLMResult(output=output, usage=usage)


# --------------------------------------------------------------------------- factory


def make_backend() -> LLMBackend:
    """Backend chosen by LLM_BACKEND ("anthropic" | "fake", default "fake"), after loading `.env`.

    Builds one RateLimiter from RATE_LIMIT_* (see `RateLimitSettings.from_env`) for the backend;
    use the same backend for every call of a batch so they all share it. The fake backend's
    limiter only records usage and never waits."""
    from dotenv import load_dotenv

    load_dotenv(override=False)
    kind = os.environ.get("LLM_BACKEND", "fake").strip().lower() or "fake"
    model = os.environ.get("JUROR_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if kind not in ("fake", "anthropic"):
        raise ValueError(f"LLM_BACKEND must be 'anthropic' or 'fake', got {kind!r}")
    settings = RateLimitSettings.from_env()
    if kind == "fake":
        return FakeBackend(limiter=RateLimiter(settings, enforce=False))
    effort = os.environ.get("JUROR_EFFORT", DEFAULT_EFFORT).strip().lower() or DEFAULT_EFFORT
    raw = os.environ.get("MAX_CONCURRENCY", "").strip()
    try:
        concurrency = int(raw) if raw else DEFAULT_CONCURRENCY
    except ValueError:
        raise ValueError(f"MAX_CONCURRENCY must be an integer, got {raw!r}") from None
    return AnthropicBackend(
        model=model, effort=effort, max_concurrency=concurrency, limiter=RateLimiter(settings)
    )


# --------------------------------------------------------------------------- smoke test


class _SmokeAnswer(BaseModel):
    answer: Literal["yes", "no"]
    reason: str


async def _smoke() -> None:
    from dotenv import load_dotenv

    load_dotenv(override=False)
    backend = AnthropicBackend(
        model=os.environ.get("JUROR_MODEL", DEFAULT_MODEL),
        effort=os.environ.get("JUROR_EFFORT", DEFAULT_EFFORT),
        max_concurrency=1,
        limiter=RateLimiter(RateLimitSettings.from_env()),
    )
    result = await backend.structured(
        [Block("You answer yes/no questions in one short sentence.")],
        "Is the sky usually blue on a clear day?",
        _SmokeAnswer,
        max_tokens=200,
    )
    print("model:", backend.model, "effort:", backend.effort)
    print("output:", result.output)
    print("error:", result.error)
    print("usage:", result.usage)


if __name__ == "__main__":
    import sys

    if "--smoke" in sys.argv[1:]:
        asyncio.run(_smoke())
    else:
        print("usage: python -m engine.llm --smoke   (makes one real Claude call)")
