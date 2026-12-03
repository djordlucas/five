"""The agent loop: a stateful ReAct loop around the model. One turn =
build messages → model call → dispatch tool calls (possibly in parallel) →
observations → repeat, until the model answers with no tool calls or the
step cap. Ported from nine's loop.go; five adds the max-steps cap and backoff
on tool retries.
"""

import asyncio
from dataclasses import dataclass, field

from ..llm.client import Completion, Llm, Message, ToolCall
from ..llm.queue import CallQueue
from ..state.journal import Journal
from ..tools.dispatch import Dispatcher

# A turn with an empty answer is redrawn at most this many times; the fallback
# (built from tool errors) is returned but NOT appended to history.
MAX_EMPTY_ANSWER_RETRIES = 2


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
    stopped_reason: str = "done"  # done | max_steps


class AgentLoop:
    def __init__(self, llm: Llm, queue: CallQueue, dispatcher: Dispatcher,
                 journal: Journal | None = None, max_steps: int = 12,
                 run_id: str = "turn") -> None:
        self.llm = llm
        self.queue = queue
        self.dispatcher = dispatcher
        self.journal = journal
        self.max_steps = max_steps
        self.run_id = run_id
        self.hooks = Hooks()

    async def run(self, messages: list[Message], system: str) -> TurnResult:
        """`messages` is the conversation so far (user msg last). Returns the final answer."""
        history = [Message(role="system", content=system), *messages]
        tools = self.dispatcher.registry.specs()
        tool_errors: list[str] = []
        empty_retries = 0
        all_calls: list[ToolCall] = []

        for step in range(1, self.max_steps + 1):
            completion: Completion = await self.queue.submit(
                self.run_id, lambda: asyncio.to_thread(self.llm.complete, history, tools=tools)
            )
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
                if observation.startswith("[stopped") or "[stopped:" in observation:
                    history.append(Message(role="tool", content=observation, tool_call_id=call.id))
                    return TurnResult(answer=f"Stopped this turn: {observation}", tool_calls=all_calls,
                                      steps=step, stopped_reason="repeat")
                history.append(Message(role="tool", content=observation, tool_call_id=call.id))

        # Out of steps: answer with what we have.
        return TurnResult(answer="(reached the step cap)", tool_calls=all_calls,
                          steps=self.max_steps, stopped_reason="max_steps")
