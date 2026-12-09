"""The agent loop: a stateful ReAct loop around the model. One turn =
build context (context.py) → model call → dispatch tool calls (possibly in
parallel) → observations → repeat, until the model answers with no tool
calls or the step cap. Ported from nine's loop.go; five adds the max-steps
cap, backoff on tool retries, and the context builder/guard.
"""

import asyncio
from dataclasses import dataclass, field

from openai import APIStatusError

from ..context import (
    Builder,
    Calibration,
    ContextGuard,
    estimate_tokens,
    message_tokens,
    cut_index,
    SUMMARY_SHARE,
)
from ..llm.client import Completion, Llm, Message, ToolCall
from ..llm.queue import CallQueue
from ..state.journal import Journal
from ..state.store import Store
from ..tools.dispatch import Dispatcher

# A turn with an empty answer is redrawn at most this many times; the fallback
# (built from tool errors) is returned but NOT appended to history.
MAX_EMPTY_ANSWER_RETRIES = 2

SUMMARIZE_SYSTEM = """Summarize the conversation so far in a few short paragraphs. Keep every fact, decision, file path and tool outcome; drop chatter.
Then a section exactly titled "## Memories and facts" with one durable memory or fact per line, each starting with "- ". These are persisted beyond this conversation (kv store) — write only things that must be remembered later: facts learned, decisions made, user preferences, file locations of important work. No chatter, no restating the summary."""

MEMORIES_MARKER = "## Memories and facts"


@dataclass
class Hooks:
    """Per-turn callbacks; the UI's live view hangs off these (SSE in step 9)."""

    on_llm_response: object = None
    on_tool_end: object = None


@dataclass
class TurnResult:
    answer: str
    thinking: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    steps: int = 0
    stopped_reason: str = "done"  # done | max_steps | repeat


def _split_memories(text: str) -> tuple[str, list[str]]:
    """Split a compaction reply into (summary, durable memories)."""
    if MEMORIES_MARKER in text:
        summary, _, mem = text.partition(MEMORIES_MARKER)
        facts = [line[2:].strip() for line in mem.splitlines() if line.strip().startswith("- ")]
        return summary.strip(), [f for f in facts if f]
    return text.strip(), []


class AgentLoop:
    def __init__(self, llm: Llm, queue: CallQueue, dispatcher: Dispatcher,
                 journal: Journal | None = None, store: Store | None = None, max_steps: int = 12,
                 window_tokens: int = 16384, run_id: str = "turn") -> None:
        self.llm = llm
        self.queue = queue
        self.dispatcher = dispatcher
        self.journal = journal
        self.store = store
        self.max_steps = max_steps
        self.run_id = run_id
        self.builder = Builder(window_tokens)
        self.guard = ContextGuard(window_tokens)
        self.calibration = self.builder.calibration
        self.hooks = Hooks()

    async def run(self, messages: list[Message], system: str) -> TurnResult:
        """`messages` is the conversation so far (user msg last, no system)."""
        history = list(messages)
        summary = ""
        tools = self.dispatcher.registry.specs()
        empty_retries = 0
        all_calls: list[ToolCall] = []

        for step in range(1, self.max_steps + 1):
            if self.guard.should_compact(self._estimate(system, summary, history)):
                summary, history = await self._compact(history, summary)
            built = self.builder.build(self._input(system, summary, history, tools))
            warning = self.guard.check_warning(built.tokens_used)
            if warning and self.journal:
                self.journal.append("five", 0, f"{self.run_id}:warn:{step}", "context_update",
                                    {"warning": warning, "used": built.tokens_used}, parent_span_id=self.run_id)

            try:
                completion: Completion = await self._call(built.messages, tools, step)
            except APIStatusError as err:
                if ContextGuard.is_overflow(err):
                    # compact once and resend once
                    summary, history = await self._compact(history, summary)
                    built = self.builder.build(self._input(system, summary, history, tools))
                    completion = await self._call(built.messages, tools, step)
                else:
                    raise
            self.calibration.observe(built.tokens_used, completion.prompt_tokens)
            if self.journal:
                self.journal.append("five", 0, f"{self.run_id}:llm:{step}", "llm_response",
                                    {"step": step, "promptTokens": completion.prompt_tokens,
                                     "completionTokens": completion.completion_tokens,
                                     "toolCalls": [c.name for c in completion.tool_calls]},
                                    parent_span_id=self.run_id)
            if self.hooks.on_llm_response:
                self.hooks.on_llm_response(completion)

            if not completion.tool_calls:
                if completion.content.strip() or empty_retries >= MAX_EMPTY_ANSWER_RETRIES:
                    return TurnResult(answer=completion.content, thinking=completion.thinking,
                                      tool_calls=all_calls, steps=step,
                                      stopped_reason="done" if step < self.max_steps else "max_steps")
                empty_retries += 1  # redraw: nothing appended
                continue

            all_calls.extend(completion.tool_calls)
            history.append(Message(role="assistant", content=completion.content or "",
                                   tool_calls=completion.tool_calls))
            results = await self.dispatcher.dispatch_many(completion.tool_calls)
            for call, observation, _stop in results:
                if self.journal:
                    self.journal.append("five", 0, f"{self.run_id}:tool:{call.id}", "tool_end",
                                        {"tool": call.name, "ok": not observation.startswith("error")},
                                        parent_span_id=self.run_id)
                if self.hooks.on_tool_end:
                    self.hooks.on_tool_end(call, observation)
                if "[stopped:" in observation:
                    history.append(Message(role="tool", content=observation, tool_call_id=call.id))
                    return TurnResult(answer=f"Stopped this turn: {observation}", tool_calls=all_calls,
                                      steps=step, stopped_reason="repeat")
                history.append(Message(role="tool", content=observation, tool_call_id=call.id))

        return TurnResult(answer="(reached the step cap)", tool_calls=all_calls,
                          steps=self.max_steps, stopped_reason="max_steps")

    def _input(self, system: str, summary: str, history: list[Message], tools) -> "object":
        from ..context import BuildInput
        from ..selfmodel import self_model_block

        self_model = ""
        if self.store is not None:
            names = [t.name for t in self.dispatcher.registry.specs()]
            self_model = self_model_block(self.store, names, workspace=self.dispatcher.workspace)
        always = {t for t in ("library_list", "library_search", "library_read", "library_write", "library_delete")}
        return BuildInput(system_core=system, tools=tools, history=history,
                          summary=summary, scratchpad=[], self_model=self_model, always_tools=always)

    def _estimate(self, system: str, summary: str, history: list[Message]) -> int:
        return estimate_tokens(system) + estimate_tokens(summary) + sum(message_tokens(m) for m in history)

    async def _call(self, messages: list[Message], tools, step: int) -> Completion:
        return await self.queue.submit(
            self.run_id, lambda: asyncio.to_thread(self.llm.complete, messages, tools=tools)
        )

    async def _compact(self, history: list[Message], summary: str) -> tuple[str, list[Message]]:
        """Fold the oldest part of history into the running summary (one chunk)."""
        cut = cut_index(history)
        if cut <= 0:
            return summary, history
        chunk = history[:cut]
        kept = history[cut:]
        prev = [Message(role="user", content=f"Previous summary:\n{summary}")] if summary else []
        cap = max(256, int(self.guard.window * SUMMARY_SHARE))
        res = await self.queue.submit(
            self.run_id,
            lambda: asyncio.to_thread(self.llm.complete,
                                      [Message(role="system", content=SUMMARIZE_SYSTEM), *prev, *chunk],
                                      max_tokens=cap),
        )
        new_summary, memories = _split_memories(res.content)
        if summary:
            new_summary = (summary + "\n" + new_summary).strip()
        if memories and self.store:
            for i, fact in enumerate(memories):
                self.store.kv_set(f"memory/{self.run_id}/{cut}/{i}", fact)
            if self.journal:
                self.journal.append("five", 0, f"{self.run_id}:memories", "memory_saved",
                                    {"count": len(memories), "facts": memories}, parent_span_id=self.run_id)
        if self.journal:
            self.journal.append("five", 0, f"{self.run_id}:compact", "context_update",
                                {"compacted": cut, "summaryTokens": res.completion_tokens},
                                parent_span_id=self.run_id)
        return new_summary, kept
