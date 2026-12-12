"""Shared test helpers."""

from __future__ import annotations

import asyncio

import pytest


class FakeClock:
    """Virtual time for the rate limiter and retry waits: `sleep(d)` moves the clock forward
    by `d` at once (then yields), so nothing really waits. `sleeps` records every request."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += max(0.0, seconds)
        await asyncio.sleep(0)

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()
