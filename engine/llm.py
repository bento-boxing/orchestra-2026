"""LLM backends for juror calls: one structured-output request per juror turn.

Two backends share one interface (`LLMBackend.structured`):

- `AnthropicBackend`: real Claude calls (Haiku 5.5 by default), thinking off, low effort,
  structured output constrained to a pydantic model's JSON schema.
- `FakeBackend`: free, deterministic outputs built by introspecting the pydantic model,
  for dry runs and tests.

`make_backend()` picks one from the environment (see `.env.example`).

Smoke test (makes ONE tiny real call, needs credentials: `ant auth login` or ANTHROPIC_API_KEY):

    uv run python -m engine.llm --smoke
"""

from __future__ import annotations

import asyncio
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
DEFAULT_CONCURRENCY = 25
# The SDK waits out 429/529/5xx answers itself (honouring retry-after) before we see an error;
# generous retries mean hitting a rate limit slows a batch down instead of producing invalid data.
SDK_MAX_RETRIES = 10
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


class AnthropicBackend:
    """Real Claude calls. Credentials come from the SDK's normal resolution
    (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an `ant auth login` profile)."""

    name = "anthropic"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        effort: str = DEFAULT_EFFORT,
        max_concurrency: int = DEFAULT_CONCURRENCY,
        client: Any = None,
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
        self.call_times: list[float] = []  # seconds per call, SDK retries included
        self.retried_responses = 0  # 429 / 529 / 5xx answers seen (the SDK retries them)
        self.retried_by_status: dict[int, int] = {}
        if client is None:
            client = anthropic.AsyncAnthropic(
                max_retries=SDK_MAX_RETRIES,
                http_client=anthropic.DefaultAsyncHttpxClient(event_hooks={"response": [self._on_response]}),
            )
        self.client = client
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def _on_response(self, response: Any) -> None:
        code = response.status_code
        if code in (429, 529) or code >= 500:
            self.retried_responses += 1
            self.retried_by_status[code] = self.retried_by_status.get(code, 0) + 1
            if self.retried_by_status[code] == 1:  # say so the first time each kind appears
                log.warning("API answered %d (the SDK will retry); further %d answers are counted in the summary",
                            code, code)

    def call_stats(self) -> dict[str, float]:
        """Calls made, average and p90 seconds per call, and retryable error answers seen."""
        times = sorted(self.call_times)
        return {
            "calls": len(times),
            "avg_s": sum(times) / len(times) if times else 0.0,
            "p90_s": times[min(len(times) - 1, int(0.9 * len(times)))] if times else 0.0,
            "retried_responses": self.retried_responses,
            "retried_by_status": dict(sorted(self.retried_by_status.items())),
        }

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
        try:
            async with self._semaphore:
                started = time.monotonic()
                try:
                    response = await self.client.messages.create(**request)
                finally:
                    self.call_times.append(time.monotonic() - started)
        except anthropic.RateLimitError as e:
            return self._failed(f"rate_limit: {e.message}")
        except anthropic.APIStatusError as e:
            return self._failed(f"api_status_{e.status_code}: {e.message}")
        except anthropic.APIConnectionError as e:
            return self._failed(f"connection: {e.message}")

        usage = _usage_from_response(self.model, response)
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
    """Free, deterministic outputs for any pydantic v2 model (no network)."""

    name = "fake"

    def __init__(self, model: str = "fake") -> None:
        self.model = model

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
        try:
            output = output_model.model_validate(data)
        except pydantic.ValidationError as e:
            return LLMResult(output=None, usage=usage, error=f"invalid output: {e}")
        return LLMResult(output=output, usage=usage)


# --------------------------------------------------------------------------- factory


def make_backend() -> LLMBackend:
    """Backend chosen by LLM_BACKEND ("anthropic" | "fake", default "fake"), after loading `.env`."""
    from dotenv import load_dotenv

    load_dotenv(override=False)
    kind = os.environ.get("LLM_BACKEND", "fake").strip().lower() or "fake"
    model = os.environ.get("JUROR_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if kind == "fake":
        return FakeBackend()
    if kind == "anthropic":
        effort = os.environ.get("JUROR_EFFORT", DEFAULT_EFFORT).strip().lower() or DEFAULT_EFFORT
        concurrency = int(os.environ.get("MAX_CONCURRENCY", str(DEFAULT_CONCURRENCY)))
        return AnthropicBackend(model=model, effort=effort, max_concurrency=concurrency)
    raise ValueError(f"LLM_BACKEND must be 'anthropic' or 'fake', got {kind!r}")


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
