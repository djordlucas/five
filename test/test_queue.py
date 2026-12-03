"""The call queue: slot cap, 429 retry schedule, per-run token budget."""

import asyncio

import httpx
from openai import RateLimitError

from five.llm.client import Completion
from five.llm.queue import RATE_LIMIT_WAITS_S, BudgetExceeded, CallQueue


def ok(tokens: int = 10) -> Completion:
    return Completion(content="hi", prompt_tokens=tokens, completion_tokens=1)


def rate_limited_once(then_ok: list[bool]) -> RateLimitError:
    return RateLimitError(
        "slow down",
        response=httpx.Response(429, headers={"retry-after": "0.01"}, request=httpx.Request("POST", "http://x")),
        body=None,
    )


def test_slots_cap_concurrency() -> None:
    async def main() -> None:
        q = CallQueue(slots=2)
        running = 0
        peak = 0

        async def call() -> Completion:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1
            return ok()

        await asyncio.gather(*(q.submit("r", call) for _ in range(6)))
        assert peak == 2

    asyncio.run(main())


def test_429_retried_then_succeeds() -> None:
    async def main() -> None:
        q = CallQueue(slots=1)
        attempts = 0

        async def call() -> Completion:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise rate_limited_once([])
            return ok()

        # Patch the wait schedule to keep the test fast.
        import five.llm.queue as qmod

        orig = qmod.RATE_LIMIT_WAITS_S
        qmod.RATE_LIMIT_WAITS_S = (0.01, 0.01, 0.01, 0.01)
        try:
            res = await q.submit("r", call)
        finally:
            qmod.RATE_LIMIT_WAITS_S = orig
        assert isinstance(res, Completion) and attempts == 3

    asyncio.run(main())


def test_429_gives_up_after_schedule() -> None:
    async def main() -> None:
        q = CallQueue(slots=1)

        async def call() -> Completion:
            raise rate_limited_once([])

        import five.llm.queue as qmod

        orig = qmod.RATE_LIMIT_WAITS_S
        qmod.RATE_LIMIT_WAITS_S = (0.01, 0.01)
        try:
            try:
                await q.submit("r", call)
                raise AssertionError("expected RateLimitError")
            except RateLimitError:
                pass
        finally:
            qmod.RATE_LIMIT_WAITS_S = orig

    asyncio.run(main())


def test_budget_refuses_before_dispatch() -> None:
    async def main() -> None:
        q = CallQueue(slots=4, budget_per_run=61)  # one call (61 tokens) fills it
        sent = 0

        async def call() -> Completion:
            nonlocal sent
            sent += 1
            return ok(tokens=60)

        await q.submit("run1", call)  # 61 used
        try:
            await q.submit("run1", call)
            raise AssertionError("expected BudgetExceeded")
        except BudgetExceeded:
            pass
        assert sent == 1  # the over-budget call was never sent
        await q.submit("run2", call)  # other runs unaffected
        assert sent == 2

    asyncio.run(main())
