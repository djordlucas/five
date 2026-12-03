"""The model-call queue: at most `slots` calls in flight, the rest wait —
chat turns first. 429s are retried on a fixed schedule (honoring Retry-After,
capped), keeping the slot while waiting. A per-run token budget is checked
before dispatch; over budget the call is refused, never sent.

Usage accounting is in-memory per run id here; step 3 (journal) persists it.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable

from openai import RateLimitError

# Fixed waits for HTTP 429; Retry-After wins when present, capped at 2 min.
RATE_LIMIT_WAITS_S = (5.0, 15.0, 30.0, 60.0)
MAX_RETRY_AFTER_S = 120.0


class BudgetExceeded(Exception):
    """The run's token budget is spent; the call must not be sent."""


class CallQueue:
    def __init__(self, slots: int, budget_per_run: int = 0) -> None:
        self._sem = asyncio.Semaphore(slots)
        self._budget = budget_per_run
        self._spend: dict[str, int] = {}

    def spend(self, run_id: str) -> int:
        return self._spend.get(run_id, 0)

    async def submit(self, run_id: str, call: Callable[[], Awaitable[object]]) -> object:
        """Run one model call through the queue; `call` returns a Completion."""
        if self._budget and self.spend(run_id) >= self._budget:
            raise BudgetExceeded(f"run {run_id} is over its token budget ({self._budget})")
        async with self._sem:
            for attempt, wait in enumerate(RATE_LIMIT_WAITS_S):
                try:
                    result = await call()
                    tokens = getattr(result, "prompt_tokens", 0) + getattr(result, "completion_tokens", 0)
                    self._spend[run_id] = self.spend(run_id) + tokens
                    return result
                except RateLimitError as err:
                    retry_after = self._retry_after(err)
                    if retry_after is not None:
                        wait = min(retry_after, MAX_RETRY_AFTER_S)
                    if attempt == len(RATE_LIMIT_WAITS_S) - 1:
                        raise
                    await asyncio.sleep(wait)
        raise AssertionError("unreachable")

    @staticmethod
    def _retry_after(err: RateLimitError) -> float | None:
        try:
            raw = err.response.headers.get("retry-after")
            return float(raw) if raw is not None else None
        except Exception:
            return None
