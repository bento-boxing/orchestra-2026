"""Client-side pacing for Claude calls: keep a batch under a fraction of the per-minute limits.

One `RateLimiter` is shared by every call a backend makes (`engine.llm.make_backend` builds one
per backend, and `engine.run` uses one backend for the whole batch). It keeps a rolling 60-second
window over three dimensions:

- requests,
- counted input tokens: `input_tokens + cache_creation_input_tokens` (cache reads do not count
  against the input-tokens-per-minute limit),
- output tokens,

and admits a call only when reserving 1 request + an estimated input + an estimated output keeps
every dimension at or under `fraction x limit`.

Accounting (conservative on purpose):

- `acquire()` reserves the estimate. While the call is in flight the reservation counts in full,
  however old it is.
- `reconcile()` (call finished) swaps the estimate for actual usage, recorded at the finish time,
  so each call counts from its start until 60 s after it ended. That covers the API counting input
  when a request arrives and output as it is generated.
- `release_failed()` (call raised) keeps the estimate, recorded at the failure time: we can't
  tell what the API counted, so we assume all of it. It ages out after 60 s like any other entry.

Estimates (`estimate()`): until `warmup_calls` (50) calls have finished, counted input is the
request's size in characters / 3 (every block, as if nothing were cached: early calls write the
cache, so they are the expensive ones) and output is `max_tokens`. After that, both are the p90 of
the last 1,000 observed calls, capped by those upper bounds. Under-estimates are corrected when
the call finishes, and later calls wait for the extra.

Waiting is FIFO (an asyncio.Lock); the waiter at the head sleeps until enough of the window ages
out, or until a call finishes and frees capacity, whichever is first. No busy-waiting. Clock and
sleep are injectable for tests.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

WINDOW_S = 60.0

DEFAULT_RPM = 4_000
DEFAULT_INPUT_TPM = 2_000_000  # input + cache creation tokens; cache reads don't count
DEFAULT_OUTPUT_TPM = 400_000
DEFAULT_FRACTION = 0.7

ENV_RPM = "RATE_LIMIT_RPM"
ENV_INPUT_TPM = "RATE_LIMIT_INPUT_TPM"
ENV_OUTPUT_TPM = "RATE_LIMIT_OUTPUT_TPM"
ENV_FRACTION = "RATE_LIMIT_FRACTION"

WARMUP_CALLS = 50
ESTIMATE_PERCENTILE = 0.9
ESTIMATE_HISTORY = 1_000
CHARS_PER_TOKEN = 3

_DIMS = 3  # requests, counted input tokens, output tokens
_EPSILON_S = 1e-6


# --------------------------------------------------------------------------- settings


@dataclass(frozen=True)
class RateLimitSettings:
    """Per-minute limits (None = no limit on that dimension) and the fraction of them to use."""

    rpm: int | None = DEFAULT_RPM
    input_tpm: int | None = DEFAULT_INPUT_TPM
    output_tpm: int | None = DEFAULT_OUTPUT_TPM
    fraction: float = DEFAULT_FRACTION

    def __post_init__(self) -> None:
        if not 0.0 <= self.fraction <= 1.0:
            raise ValueError(f"{ENV_FRACTION} must be between 0 and 1, got {self.fraction}")
        for name, value in (("rpm", self.rpm), ("input_tpm", self.input_tpm), ("output_tpm", self.output_tpm)):
            if value is not None and value <= 0:
                raise ValueError(f"rate limit {name} must be > 0 or None, got {value}")

    @property
    def limits(self) -> tuple[int | None, int | None, int | None]:
        return (self.rpm, self.input_tpm, self.output_tpm)

    @property
    def enabled(self) -> bool:
        """Off when the fraction is 0 or no limit is set."""
        return self.fraction > 0 and any(v is not None for v in self.limits)

    def caps(self) -> tuple[float | None, float | None, float | None]:
        """fraction x limit per dimension (None = no cap)."""
        return tuple(None if v is None else self.fraction * v for v in self.limits)  # type: ignore[return-value]

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "RateLimitSettings":
        """Read RATE_LIMIT_* variables. A missing variable takes its default; a limit set to an
        empty string or 0 means "no limit on that dimension"; RATE_LIMIT_FRACTION=0 turns the
        limiter off."""
        env = os.environ if environ is None else environ

        def limit(name: str, default: int) -> int | None:
            raw = env.get(name)
            if raw is None:
                return default
            raw = raw.strip()
            if not raw:
                return None
            try:
                value = int(float(raw)) if any(c in raw for c in ".eE") else int(raw)
            except ValueError:
                raise ValueError(f"{name} must be a whole number, got {raw!r}") from None
            if value < 0:
                raise ValueError(f"{name} must be >= 0 (0 or empty = no limit), got {value}")
            return value or None

        raw_fraction = (env.get(ENV_FRACTION) or "").strip()
        try:
            fraction = float(raw_fraction) if raw_fraction else DEFAULT_FRACTION
        except ValueError:
            raise ValueError(f"{ENV_FRACTION} must be a number between 0 and 1, got {raw_fraction!r}") from None
        return cls(
            rpm=limit(ENV_RPM, DEFAULT_RPM),
            input_tpm=limit(ENV_INPUT_TPM, DEFAULT_INPUT_TPM),
            output_tpm=limit(ENV_OUTPUT_TPM, DEFAULT_OUTPUT_TPM),
            fraction=fraction,
        )


# --------------------------------------------------------------------------- stats


def _p90(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.9 * len(ordered)))]


@dataclass(frozen=True)
class RateStats:
    """Peak actual usage in any 60-second window, plus retry and throttling counts.

    Requests count when sent, tokens when the call finishes (failed calls: request only)."""

    peak_requests: int
    peak_input_tokens: int  # input + cache creation
    peak_output_tokens: int
    settings: RateLimitSettings
    enforced: bool
    rate_limit_retries: int = 0  # 429 / overloaded responses that were waited out and retried
    rate_limit_giveups: int = 0  # calls that ran out of retry budget
    throttled_calls: int = 0  # calls the limiter held back
    throttled_s: float = 0.0  # total time those calls waited
    api_calls: int = 0  # API calls timed (each attempt, retries included)
    api_avg_s: float = 0.0  # average time per API call, excluding limiter waits
    api_p90_s: float = 0.0  # 90th percentile of the same


@dataclass(eq=False)
class Reservation:
    requests: int
    input_tokens: int
    output_tokens: int
    at: float
    open: bool = field(default=True)


def estimate_input_tokens(request: Mapping[str, Any]) -> int:
    """Upper-bound guess of a request's input tokens from its size: every system block, message,
    tool and output schema, chars / 3, as if nothing were cached."""
    parts = {k: request[k] for k in ("system", "messages", "tools", "output_config") if k in request}
    chars = len(json.dumps(parts, ensure_ascii=False, default=str))
    return chars // CHARS_PER_TOKEN + 1


def _percentile(values: deque[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


# --------------------------------------------------------------------------- limiter


class RateLimiter:
    """Rolling-window limiter over requests, counted input tokens and output tokens.

    With `enforce=False` (or settings that are off) `acquire()` never waits, but usage is still
    recorded, so `stats()` reports peaks either way.
    """

    def __init__(
        self,
        settings: RateLimitSettings | None = None,
        *,
        enforce: bool = True,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        warmup_calls: int = WARMUP_CALLS,
        percentile: float = ESTIMATE_PERCENTILE,
        history: int = ESTIMATE_HISTORY,
    ) -> None:
        self.settings = settings if settings is not None else RateLimitSettings()
        self.enforce = enforce and self.settings.enabled
        self.clock = clock
        self.sleep = sleep
        self.warmup_calls = warmup_calls
        self.percentile = percentile
        self._caps = self.settings.caps()

        # admission accounting
        self._window: deque[tuple[float, int, int, int]] = deque()  # finished/failed calls
        self._window_sum = [0, 0, 0]
        self._inflight_sum = [0, 0, 0]
        self._paused_until = -math.inf
        self._lock: asyncio.Lock | None = None
        self._changed: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

        # observations for estimates
        self._obs_input: deque[int] = deque(maxlen=history)
        self._obs_output: deque[int] = deque(maxlen=history)

        self.reset_stats()

    # ------------------------------------------------------------------ estimates

    def estimate(self, request: Mapping[str, Any]) -> tuple[int, int]:
        """(counted input, output) to reserve for `request` (see module docstring)."""
        text_input = estimate_input_tokens(request)
        max_tokens = int(request.get("max_tokens") or 0)
        est_input = text_input
        if len(self._obs_input) >= self.warmup_calls:
            est_input = min(text_input, _percentile(self._obs_input, self.percentile))
        est_output = max_tokens
        if len(self._obs_output) >= self.warmup_calls:
            p = _percentile(self._obs_output, self.percentile)
            est_output = min(max_tokens, p) if max_tokens else p
        return est_input, est_output

    # ------------------------------------------------------------------ admission

    async def acquire(self, input_tokens: int, output_tokens: int) -> Reservation:
        """Wait until 1 request + these tokens fit under every cap, then reserve them."""
        need = (1, max(0, int(input_tokens)), max(0, int(output_tokens)))
        if not self.enforce:
            return self._open(self.clock(), need)
        loop = asyncio.get_running_loop()
        if self._loop is not loop:  # asyncio primitives belong to one event loop
            self._loop, self._lock, self._changed = loop, asyncio.Lock(), asyncio.Event()
        assert self._lock is not None
        async with self._lock:  # FIFO: big requests aren't starved by small ones
            started = self.clock()
            waited = False
            while True:
                now = self.clock()
                delay = self._delay_needed(now, need)
                if delay <= 0:
                    break
                waited = True
                await self._wait(delay + _EPSILON_S)
            if waited:
                self.throttled_calls += 1
                self.throttled_s += now - started
            return self._open(now, need)

    def reconcile(self, reservation: Reservation, input_tokens: int, output_tokens: int) -> None:
        """The call finished: replace its estimate with actual counted input and output."""
        if not reservation.open:
            return
        now = self._close(reservation)
        actual = (reservation.requests, max(0, int(input_tokens)), max(0, int(output_tokens)))
        self._append_window(now, actual)
        self._obs_input.append(actual[1])
        self._obs_output.append(actual[2])
        self._add_usage(now, 0, actual[1], actual[2])
        self._notify()

    def release_failed(self, reservation: Reservation) -> None:
        """The call raised: keep the full estimate in the window (we can't tell what the API counted)."""
        if not reservation.open:
            return
        now = self._close(reservation)
        self._append_window(now, (reservation.requests, reservation.input_tokens, reservation.output_tokens))
        self._notify()

    def pause(self, seconds: float) -> None:
        """Hold back new calls for `seconds` (after a 429/overloaded answer), when enforcing."""
        if seconds > 0:
            self._paused_until = max(self._paused_until, self.clock() + seconds)

    def note_rate_limit_retry(self) -> None:
        self.rate_limit_retries += 1

    def note_rate_limit_giveup(self) -> None:
        self.rate_limit_giveups += 1

    def in_window(self) -> tuple[int, int, int]:
        """Current accounting (finished calls in the last 60 s + everything in flight)."""
        self._expire(self.clock())
        return tuple(self._window_sum[d] + self._inflight_sum[d] for d in range(_DIMS))  # type: ignore[return-value]

    # ------------------------------------------------------------------ stats

    def reset_stats(self) -> None:
        self._usage_log: deque[tuple[float, int, int, int]] = deque()
        self._usage_sum = [0, 0, 0]
        self._peak = [0, 0, 0]
        self.rate_limit_retries = 0
        self.rate_limit_giveups = 0
        self.throttled_calls = 0
        self.throttled_s = 0.0
        self._api_times: list[float] = []

    def note_api_time(self, seconds: float) -> None:
        """Record how long one API call took (request sent to response or error)."""
        self._api_times.append(max(0.0, seconds))

    def stats(self) -> RateStats:
        return RateStats(
            peak_requests=self._peak[0],
            peak_input_tokens=self._peak[1],
            peak_output_tokens=self._peak[2],
            settings=self.settings,
            enforced=self.enforce,
            rate_limit_retries=self.rate_limit_retries,
            rate_limit_giveups=self.rate_limit_giveups,
            throttled_calls=self.throttled_calls,
            throttled_s=self.throttled_s,
            api_calls=len(self._api_times),
            api_avg_s=sum(self._api_times) / len(self._api_times) if self._api_times else 0.0,
            api_p90_s=_p90(self._api_times),
        )

    # ------------------------------------------------------------------ internals

    def _open(self, now: float, need: tuple[int, int, int]) -> Reservation:
        for d in range(_DIMS):
            self._inflight_sum[d] += need[d]
        self._add_usage(now, need[0], 0, 0)
        return Reservation(*need, at=now)

    def _close(self, reservation: Reservation) -> float:
        reservation.open = False
        amounts = (reservation.requests, reservation.input_tokens, reservation.output_tokens)
        for d in range(_DIMS):
            self._inflight_sum[d] -= amounts[d]
        return self.clock()

    def _append_window(self, now: float, amounts: tuple[int, int, int]) -> None:
        self._window.append((now, *amounts))
        for d in range(_DIMS):
            self._window_sum[d] += amounts[d]

    def _expire(self, now: float) -> None:
        while self._window and now - self._window[0][0] >= WINDOW_S:
            entry = self._window.popleft()
            for d in range(_DIMS):
                self._window_sum[d] -= entry[d + 1]

    def _delay_needed(self, now: float, need: tuple[int, int, int]) -> float:
        """0 if `need` fits now, else how long until it might (expiry, pause or a call finishing)."""
        self._expire(now)
        delay = max(0.0, self._paused_until - now)
        for d, cap in enumerate(self._caps):
            if cap is None:
                continue
            want = min(need[d], cap)  # a single call bigger than the cap waits for an empty window
            excess = self._window_sum[d] + self._inflight_sum[d] + want - cap
            if excess <= 0:
                continue
            freed = 0
            wait = WINDOW_S  # in-flight calls hold the rest; a finishing call wakes us sooner
            for entry in self._window:
                freed += entry[d + 1]
                if freed >= excess:
                    wait = entry[0] + WINDOW_S - now
                    break
            delay = max(delay, wait)
        return delay

    async def _wait(self, delay: float) -> None:
        """Sleep `delay`, or less if a call finishes (which may free capacity)."""
        assert self._changed is not None
        self._changed.clear()
        sleeper = asyncio.ensure_future(self.sleep(delay))
        waker = asyncio.ensure_future(self._changed.wait())
        try:
            await asyncio.wait({sleeper, waker}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (sleeper, waker):
                task.cancel()
            await asyncio.gather(sleeper, waker, return_exceptions=True)

    def _notify(self) -> None:
        if self._changed is not None:
            self._changed.set()

    def _add_usage(self, now: float, requests: int, input_tokens: int, output_tokens: int) -> None:
        log = self._usage_log
        while log and now - log[0][0] >= WINDOW_S:
            entry = log.popleft()
            for d in range(_DIMS):
                self._usage_sum[d] -= entry[d + 1]
        log.append((now, requests, input_tokens, output_tokens))
        for d, amount in enumerate((requests, input_tokens, output_tokens)):
            self._usage_sum[d] += amount
            self._peak[d] = max(self._peak[d], self._usage_sum[d])
