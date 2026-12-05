"""The dispatcher: runs tool calls, possibly in parallel, with retries,
repeat detection and output spill.

- Parallel: up to `slots` calls at once (`asyncio.gather` + semaphore);
  results are returned in call order.
- Retry: up to 3 attempts per call with jittered backoff; tool errors become
  instructive observations, never turn-fatal.
- Repeat guard: the same tool + canonical args + same observation — notice
  from the 3rd, stop the turn at the 5th.
- Spill: results over the cap are written to `.five/spill/<id>` and replaced
  by a head/tail preview naming the path.
"""

import asyncio
import json
import random
import uuid
from pathlib import Path

from ..llm.client import ToolCall
from .executor import LocalExecutor, ToolError
from .registry import ToolRegistry

MAX_ATTEMPTS = 3
REPEAT_NOTICE_AT = 3
REPEAT_STOP_AT = 5
# Output cap in characters (~2048 tokens at the estimate rate) and preview size.
SPILL_CAP_CHARS = 7000
SPILL_PREVIEW_CHARS = 1536


class RepeatGuard:
    def __init__(self) -> None:
        self._seen: dict[str, int] = {}

    def key(self, call: ToolCall, observation: str) -> str:
        return call.name + json.dumps(json.loads(call.arguments or "{}"), sort_keys=True) + observation

    def note(self, call: ToolCall, observation: str) -> tuple[int, bool]:
        """Returns (count, should_stop)."""
        k = self.key(call, observation)
        n = self._seen[k] = self._seen.get(k, 0) + 1
        return n, n >= REPEAT_STOP_AT


def cap_or_spill(output: str, spill_dir: Path) -> str:
    if len(output) <= SPILL_CAP_CHARS:
        return output
    spill_dir.mkdir(parents=True, exist_ok=True)
    path = spill_dir / f"{uuid.uuid4().hex}.txt"
    path.write_text(output)
    head = int(SPILL_PREVIEW_CHARS * 2 / 3)
    tail = SPILL_PREVIEW_CHARS - head
    rel = path.relative_to(spill_dir.parent.parent)  # .five/spill/<id>
    return (
        f"[output too long ({len(output)} chars); whole output in {rel} — read it with read_file]\n"
        f"{output[:head]}\n…[elided {len(output) - SPILL_PREVIEW_CHARS} chars]…\n{output[-tail:] if tail else ''}"
    )


class Dispatcher:
    def __init__(self, registry: ToolRegistry, workspace: Path, slots: int,
                 executor: LocalExecutor | None = None) -> None:
        self.registry = registry
        self.store = registry.store
        self.workspace = workspace
        self._sem = asyncio.Semaphore(slots)
        self.executor = executor or LocalExecutor()
        self.guard = RepeatGuard()
        self.spill_dir = workspace / ".five" / "spill"

    async def dispatch_many(self, calls: list[ToolCall]) -> list[tuple[ToolCall, str, bool]]:
        """Run the calls in parallel (capped); returns (call, observation, stop) in call order."""
        results = await asyncio.gather(*(self._dispatch_one(c) for c in calls))
        return list(zip(calls, results, [False] * len(calls)))

    async def _dispatch_one(self, call: ToolCall) -> str:
        async with self._sem:
            observation = ""
            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    observation = await self._run(call)
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as err:
                    # Any tool failure (ToolError, HTTP error, bug) becomes the
                    # model's observation; it must never crash the turn.
                    observation = f"error (attempt {attempt}/{MAX_ATTEMPTS}): {err}"
                    if attempt < MAX_ATTEMPTS:
                        await asyncio.sleep(min(2.0**attempt * 0.5, 5.0) * (0.5 + random.random()))
            n, stop = self.guard.note(call, observation)
            if stop:
                return f"{observation}\n[stopped: same call and result {n} times — try a different approach]"
            if n >= REPEAT_NOTICE_AT:
                observation += f"\n[notice: this is the {n}th identical call+result]"
            return cap_or_spill(observation, self.spill_dir)

    async def _run(self, call: ToolCall) -> str:
        tool = self.registry.get(call.name)
        if tool is None:
            raise ToolError(f"no tool named {call.name!r}")
        try:
            args = json.loads(call.arguments or "{}")
        except json.JSONDecodeError as err:
            raise ToolError(f"arguments are not JSON: {err}")
        if not isinstance(args, dict):
            raise ToolError("arguments must be a JSON object")
        if tool.is_file_tool:
            assert tool.dir is not None
            return await self.executor.run(tool.dir, args, self.workspace)
        result = tool.run_impl(args, self.workspace, self.store, self.registry)
        if asyncio.iscoroutine(result):
            result = await result
        return str(result)
