"""Offline tests for engine.ratelimit (virtual clock, no network)."""

from __future__ import annotations

import asyncio
import random

import pytest

from engine.ratelimit import (
    DEFAULT_FRACTION,
    DEFAULT_INPUT_TPM,
    DEFAULT_OUTPUT_TPM,
    DEFAULT_RPM,
    WINDOW_S,
    RateLimiter,
    RateLimitSettings,
    estimate_input_tokens,
)


def limiter(clock, rpm=None, input_tpm=None, output_tpm=None, fraction=1.0, **kw) -> RateLimiter:
    settings = RateLimitSettings(rpm=rpm, input_tpm=input_tpm, output_tpm=output_tpm, fraction=fraction)
    return RateLimiter(settings, clock=clock, sleep=clock.sleep, **kw)


def max_window_sums(events: list[tuple[float, int, int, int]]) -> list[int]:
    """Largest sum per dimension over any 60 s window (t - 60, t] ending at an event."""
    peaks = [0, 0, 0]
    for t_end, *_ in events:
        sums = [0, 0, 0]
        for t, *amounts in events:
            if t_end - WINDOW_S < t <= t_end:
                for d in range(3):
                    sums[d] += amounts[d]
        peaks = [max(p, s) for p, s in zip(peaks, sums)]
    return peaks


# --------------------------------------------------------------------------- never over the cap


def test_never_exceeds_fraction_of_limit_under_concurrency(fake_clock):
    rl = limiter(fake_clock, rpm=100, input_tpm=20_000, output_tpm=4_000, fraction=0.7)
    caps = (70, 14_000, 2_800)
    rng = random.Random(7)
    events: list[tuple[float, int, int, int]] = []  # request + input at send, output at finish

    async def call(i: int) -> None:
        est_in, est_out = rng.randint(50, 600), rng.randint(10, 200)
        res = await rl.acquire(est_in, est_out)
        actual_in = rng.randint(est_in * 4 // 5, est_in)  # estimates a little high, as in real use
        actual_out = rng.randint(est_out * 4 // 5, est_out)
        events.append((fake_clock(), 1, actual_in, 0))
        await fake_clock.sleep(rng.uniform(0.1, 5.0))  # the API call
        rl.reconcile(res, actual_in, actual_out)
        events.append((fake_clock(), 0, 0, actual_out))
        assert all(used <= cap for used, cap in zip(rl.in_window(), caps))

    async def main():
        await asyncio.gather(*(call(i) for i in range(400)))

    asyncio.run(main())
    peaks = max_window_sums(events)
    assert all(p <= c for p, c in zip(peaks, caps)), (peaks, caps)
    assert max(p / c for p, c in zip(peaks, caps)) >= 0.6  # it did fill a window, not just trickle
    assert rl.stats().throttled_calls > 0
    assert fake_clock() > 4 * WINDOW_S  # 400 requests at 70/min needs several windows


def test_failed_calls_keep_their_estimate_so_cap_still_holds(fake_clock):
    rl = limiter(fake_clock, input_tpm=1_000)
    events = []

    async def call(i):
        res = await rl.acquire(300, 0)
        events.append((fake_clock(), 0, 300, 0))
        await fake_clock.sleep(1)
        rl.release_failed(res)

    async def main():
        await asyncio.gather(*(call(i) for i in range(20)))

    asyncio.run(main())
    assert max_window_sums(events)[1] <= 1_000


# --------------------------------------------------------------------------- waiting and sliding


def test_waits_when_full_and_resumes_as_window_slides(fake_clock):
    rl = limiter(fake_clock, rpm=10, fraction=0.5)  # cap 5 requests / 60 s

    async def main():
        for _ in range(5):
            rl.reconcile(await rl.acquire(0, 0), 0, 0)
            fake_clock.advance(1)
        assert fake_clock() == 5
        await rl.acquire(0, 0)  # 6th: must wait for the call finished at t=0 to age out

    asyncio.run(main())
    assert WINDOW_S <= fake_clock() < WINDOW_S + 1
    stats = rl.stats()
    assert stats.throttled_calls == 1 and stats.throttled_s == pytest.approx(55, abs=0.01)


def test_finishing_call_wakes_waiter_before_window_expiry():
    """A waiter blocked only by in-flight estimates resumes as soon as a call reconciles
    with less than it reserved (real asyncio time, tiny window not needed)."""
    rl = RateLimiter(RateLimitSettings(rpm=None, input_tpm=1_000, output_tpm=None, fraction=1.0))

    async def main():
        loop = asyncio.get_running_loop()
        big = await rl.acquire(900, 0)
        waiter = asyncio.ensure_future(rl.acquire(500, 0))
        await asyncio.sleep(0.01)
        assert not waiter.done()
        start = loop.time()
        rl.reconcile(big, 100, 0)  # frees 800
        await asyncio.wait_for(waiter, timeout=1.0)
        return loop.time() - start

    assert asyncio.run(main()) < 0.5


def test_oversized_request_waits_for_empty_window_then_goes(fake_clock):
    rl = limiter(fake_clock, input_tpm=1_000)

    async def main():
        rl.reconcile(await rl.acquire(10, 0), 10, 0)
        res = await rl.acquire(5_000, 0)  # bigger than the whole cap
        return res

    res = asyncio.run(main())
    assert res.input_tokens == 5_000 and fake_clock() >= WINDOW_S


def test_pause_holds_new_calls(fake_clock):
    rl = limiter(fake_clock, rpm=1_000)

    async def main():
        rl.pause(12)
        await rl.acquire(0, 0)

    asyncio.run(main())
    assert fake_clock() >= 12


# --------------------------------------------------------------------------- reconciliation


def test_reconcile_replaces_estimate_with_actual(fake_clock):
    rl = limiter(fake_clock, input_tpm=1_000, output_tpm=500)

    async def main():
        res = await rl.acquire(900, 400)
        assert rl.in_window() == (1, 900, 400)
        rl.reconcile(res, 100, 50)
        assert rl.in_window() == (1, 100, 50)
        await rl.acquire(850, 400)  # fits only because the estimate was released

    asyncio.run(main())
    assert fake_clock() == 0 and fake_clock.sleeps == []


def test_actual_above_estimate_makes_later_calls_wait(fake_clock):
    rl = limiter(fake_clock, input_tpm=1_000)

    async def main():
        res = await rl.acquire(100, 0)
        fake_clock.advance(2)
        rl.reconcile(res, 950, 0)  # cache write we didn't expect
        assert rl.in_window()[1] == 950
        await rl.acquire(100, 0)

    asyncio.run(main())
    assert fake_clock() >= 2 + WINDOW_S  # counted from when the call finished


def test_release_failed_keeps_estimate_until_it_ages_out(fake_clock):
    rl = limiter(fake_clock, input_tpm=1_000)

    async def main():
        rl.release_failed(await rl.acquire(800, 0))
        assert rl.in_window()[1] == 800
        rl.release_failed(rl_res := await rl.acquire(100, 0))
        rl.release_failed(rl_res)  # closing twice is harmless
        assert rl.in_window()[1] == 900
        fake_clock.advance(WINDOW_S)
        assert rl.in_window() == (0, 0, 0)

    asyncio.run(main())


def test_estimates_conservative_until_warmup_then_p90():
    rl = RateLimiter(warmup_calls=5)
    request = {"max_tokens": 800, "system": [{"type": "text", "text": "x" * 3000}],
               "messages": [{"role": "user", "content": "y" * 300}]}
    text_est = estimate_input_tokens(request)
    assert text_est >= 3300 // 3
    assert rl.estimate(request) == (text_est, 800)

    async def feed(n, counted_in, out):
        for _ in range(n):
            rl.reconcile(await rl.acquire(0, 0), counted_in, out)

    asyncio.run(feed(4, 100, 50))
    assert rl.estimate(request) == (text_est, 800)  # still warming up
    asyncio.run(feed(5, 200, 60))  # 9 observations: 4x(100, 50), 5x(200, 60)
    assert rl.estimate(request) == (200, 60)
    asyncio.run(feed(20, 50_000, 5_000))  # p90 above the upper bounds: capped by them
    assert rl.estimate(request) == (text_est, 800)


# --------------------------------------------------------------------------- disabled


@pytest.mark.parametrize(
    "settings",
    [
        RateLimitSettings(fraction=0),
        RateLimitSettings(rpm=None, input_tpm=None, output_tpm=None),
    ],
)
def test_disabled_passes_through_but_records_usage(fake_clock, settings):
    rl = RateLimiter(settings, clock=fake_clock, sleep=fake_clock.sleep)
    assert not rl.enforce

    async def main():
        for _ in range(10_000):
            rl.reconcile(await rl.acquire(10**6, 10**6), 10, 5)

    asyncio.run(main())
    assert fake_clock() == 0 and fake_clock.sleeps == []
    s = rl.stats()
    assert (s.peak_requests, s.peak_input_tokens, s.peak_output_tokens) == (10_000, 100_000, 50_000)
    assert not s.enforced


def test_enforce_false_never_waits(fake_clock):
    rl = RateLimiter(RateLimitSettings(rpm=1), enforce=False, clock=fake_clock, sleep=fake_clock.sleep)

    async def main():
        for _ in range(5):
            await rl.acquire(0, 0)

    asyncio.run(main())
    assert fake_clock.sleeps == [] and rl.stats().peak_requests == 5


# --------------------------------------------------------------------------- stats


def test_peak_stats_track_busiest_window(fake_clock):
    rl = limiter(fake_clock)  # no limits: just recording

    async def main():
        for _ in range(3):
            rl.reconcile(await rl.acquire(0, 0), 100, 10)
        fake_clock.advance(WINDOW_S)
        rl.reconcile(await rl.acquire(0, 0), 1_000, 1)

    asyncio.run(main())
    s = rl.stats()
    assert (s.peak_requests, s.peak_input_tokens, s.peak_output_tokens) == (3, 1_000, 30)
    rl.reset_stats()
    assert rl.stats().peak_requests == 0


# --------------------------------------------------------------------------- env


def test_env_defaults():
    s = RateLimitSettings.from_env({})
    assert (s.rpm, s.input_tpm, s.output_tpm, s.fraction) == (
        DEFAULT_RPM, DEFAULT_INPUT_TPM, DEFAULT_OUTPUT_TPM, DEFAULT_FRACTION)
    assert (DEFAULT_RPM, DEFAULT_INPUT_TPM, DEFAULT_OUTPUT_TPM, DEFAULT_FRACTION) == (4000, 2_000_000, 400_000, 0.7)
    assert s.enabled and s.caps() == pytest.approx((2800, 1_400_000, 280_000))


def test_env_values():
    s = RateLimitSettings.from_env({
        "RATE_LIMIT_RPM": " 50 ", "RATE_LIMIT_INPUT_TPM": "1_000_000",
        "RATE_LIMIT_OUTPUT_TPM": "8e4", "RATE_LIMIT_FRACTION": "0.5"})
    assert (s.rpm, s.input_tpm, s.output_tpm, s.fraction) == (50, 1_000_000, 80_000, 0.5)


def test_env_blank_or_zero_limit_means_no_limit():
    s = RateLimitSettings.from_env({"RATE_LIMIT_RPM": "", "RATE_LIMIT_INPUT_TPM": "0"})
    assert (s.rpm, s.input_tpm, s.output_tpm) == (None, None, DEFAULT_OUTPUT_TPM)
    assert s.enabled
    off = RateLimitSettings.from_env(
        {"RATE_LIMIT_RPM": "", "RATE_LIMIT_INPUT_TPM": "", "RATE_LIMIT_OUTPUT_TPM": "0"})
    assert not off.enabled


def test_env_fraction_zero_turns_limiter_off():
    s = RateLimitSettings.from_env({"RATE_LIMIT_FRACTION": "0"})
    assert not s.enabled and not RateLimiter(s).enforce
    assert RateLimitSettings.from_env({"RATE_LIMIT_FRACTION": " "}).fraction == DEFAULT_FRACTION


@pytest.mark.parametrize(
    "env",
    [
        {"RATE_LIMIT_RPM": "lots"},
        {"RATE_LIMIT_RPM": "-5"},
        {"RATE_LIMIT_FRACTION": "1.5"},
        {"RATE_LIMIT_FRACTION": "-0.1"},
        {"RATE_LIMIT_FRACTION": "most"},
    ],
)
def test_env_rejects_bad_values(env):
    with pytest.raises(ValueError):
        RateLimitSettings.from_env(env)


def test_api_time_stats():
    from engine.ratelimit import RateLimiter

    lim = RateLimiter(enforce=False)
    assert lim.stats().api_calls == 0
    for s in [1.0, 2.0, 3.0, 4.0, 10.0]:
        lim.note_api_time(s)
    st = lim.stats()
    assert st.api_calls == 5
    assert st.api_avg_s == 4.0
    assert st.api_p90_s == 10.0
    lim.reset_stats()
    assert lim.stats().api_calls == 0


def test_summary_shows_call_times():
    from engine.ratelimit import RateLimiter
    from engine.run import format_summary, summarize

    lim = RateLimiter(enforce=False)
    assert "calls:" not in format_summary(summarize([], rate=lim.stats()))  # nothing timed, no line
    for s in [2.0, 3.0, 4.0]:
        lim.note_api_time(s)
    text = format_summary(summarize([], rate=lim.stats()))
    assert "calls:       3 API calls, 3.0s average, 4.0s p90 (excluding limiter waits)" in text
