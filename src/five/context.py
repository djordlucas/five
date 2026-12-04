"""Context management: how one model call's context is assembled and kept
within the window budget, so the same code works with 4B and big models.
Ported from nine's internal/context (design/context.md).

- Estimate: ceil(chars * 100 / 345) — integer math on chars; the measured
  ratio is 3.48–3.64 bytes/token, so this deliberately under-counts.
- Calibration: shared per model, learns only upward (1.0 → 1.6, quarter-step
  EMA) from provider-reported input tokens on calls whose estimate ≥ 1000.
  The budget is spent in estimated tokens: budget = window * 1000 / scale.
- Waterfall: system core → tools → self-model → enrichment → summary →
  history → scratchpad → plan → extras; each section included only if it
  fits, oldest history dropped first (trim_front).
- Warning latch at ≥90% of budget (re-arming).
- Compaction at ≥75%: the oldest part is folded into a running summary that
  rides in the system prompt; provider overflow → compact once, resend once.
"""

import math
from dataclasses import dataclass, field

from .llm.client import Message, ToolSpec

BYTES_PER_TOKEN_NUM = 100  # estimate = ceil(chars * 100 / 345)
BYTES_PER_TOKEN_DEN = 345

# Waterfall caps (tokens).
SELF_MODEL_CAP = 600
ENRICHMENT_CAP = 300
PLAN_CAP = 512
EXTRAS_BUDGET = 200
TOOL_TOP_N = 20

# Compaction (fractions of the window).
COMPACT_AT = 0.75
KEEP_SHARE = 0.25
CHUNK_SHARE = 0.50
SUMMARY_SHARE = 0.08

# Warning latch.
WARN_AT = 0.90

# Calibration: upward-only, quarter-step EMA, from calls ≥ this estimate.
CALIB_MIN_SCALE = 1000  # permille
CALIB_MAX_SCALE = 1600
CALIB_MIN_ESTIMATE = 1000


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) * BYTES_PER_TOKEN_NUM / BYTES_PER_TOKEN_DEN)


def message_tokens(m: Message) -> int:
    return estimate_tokens(m.content) + 4  # role/format overhead


class Calibration:
    """Shared per model; learns only upward."""

    def __init__(self) -> None:
        self.scale = CALIB_MIN_SCALE  # permille

    def observe(self, estimated: int, actual: int) -> None:
        if estimated < CALIB_MIN_ESTIMATE or actual <= 0:
            return
        reading = actual * 1000 // max(estimated, 1)
        new = (self.scale * 3 + reading) // 4  # quarter-step EMA
        self.scale = min(max(new, self.scale), CALIB_MAX_SCALE)

    def budget(self, window_tokens: int) -> int:
        return window_tokens * 1000 // self.scale


@dataclass
class BuildInput:
    system_core: str
    tools: list[ToolSpec]
    history: list[Message]
    scratchpad: list[Message] = field(default_factory=list)
    self_model: str = ""
    enrichment: str = ""
    summary: str = ""
    plan: str = ""
    extras: str = ""
    always_tools: set[str] = field(default_factory=set)
    query_vec: list[float] | None = None


@dataclass
class BuildResult:
    messages: list[Message]
    tokens_used: int
    dropped: list[str] = field(default_factory=list)


def trim_front(messages: list[Message], budget: int) -> tuple[list[Message], int]:
    """Keep the newest messages that fit the budget; returns (kept, tokens)."""
    kept: list[Message] = []
    used = 0
    for m in reversed(messages):
        t = message_tokens(m)
        if kept and used + t > budget:
            break
        kept.append(m)
        used += t
    return list(reversed(kept)), used


class Builder:
    def __init__(self, window_tokens: int, calibration: Calibration | None = None) -> None:
        self.window = window_tokens
        self.calibration = calibration or Calibration()

    def build(self, inp: BuildInput) -> BuildResult:
        budget = self.calibration.budget(self.window)
        remaining = budget
        dropped: list[str] = []

        system = inp.system_core
        remaining -= estimate_tokens(system)

        # P2 tools: always-include first, then the rest in order (embedding
        # ranking plugs in via query_vec when the backend serves /v1/embeddings).
        tools = [t for t in inp.tools if t.name in inp.always_tools]
        tools += [t for t in inp.tools if t.name not in inp.always_tools][: max(0, TOOL_TOP_N - len(tools))]
        tool_text = "".join(t.name + (t.description or "") for t in tools)
        tool_tokens = estimate_tokens(tool_text)
        if tool_tokens > remaining:
            dropped.append("tools")
            tools = []
            tool_tokens = 0
        remaining -= tool_tokens

        for name, cap, text in (
            ("self_model", SELF_MODEL_CAP, inp.self_model),
            ("enrichment", ENRICHMENT_CAP, inp.enrichment),
            ("summary", int(self.window * SUMMARY_SHARE), inp.summary),
        ):
            t = min(estimate_tokens(text), cap) if text else 0
            if text and t <= remaining:
                system += f"\n\n{text}"
                remaining -= t
            elif text:
                dropped.append(name)

        history, h_used = trim_front(inp.history, remaining)
        if len(history) < len(inp.history):
            dropped.append("history_oldest")
        remaining -= h_used

        scratch, s_used = trim_front(inp.scratchpad, remaining)
        if len(scratch) < len(inp.scratchpad):
            dropped.append("scratchpad_oldest")
        remaining -= s_used

        if inp.plan and estimate_tokens(inp.plan) <= min(PLAN_CAP, remaining):
            system += f"\n\nPlan: {inp.plan}"
            remaining -= estimate_tokens(inp.plan)

        if inp.extras and remaining >= EXTRAS_BUDGET:
            system += f"\n\n{inp.extras}"
            remaining -= estimate_tokens(inp.extras)

        messages = [Message(role="system", content=system), *history, *scratch]
        used = budget - remaining
        return BuildResult(messages=messages, tokens_used=used, dropped=dropped)


class ContextGuard:
    """90% warning latch + compaction trigger + overflow detection."""

    def __init__(self, window_tokens: int) -> None:
        self.window = window_tokens
        self._warned = False

    def check_warning(self, used: int) -> str | None:
        frac = used / self.window
        if frac >= WARN_AT and not self._warned:
            self._warned = True
            return "context is nearly full: oldest history is being trimmed"
        if frac < WARN_AT - 0.05:
            self._warned = False
        return None

    def should_compact(self, estimated: int) -> bool:
        return estimated >= COMPACT_AT * self.window

    @staticmethod
    def is_overflow(err: Exception) -> bool:
        text = str(err).lower()
        return "context" in text and ("too long" in text or "length" in text or "maximum" in text) or "413" in text


def cut_index(history: list[Message], keep_share: float = KEEP_SHARE) -> int:
    """Cut point preferring a user-message boundary, keeping the newest share;
    never orphans a tool result (a tool message is kept with its call)."""
    n = len(history)
    target = int(n * (1 - keep_share))
    for i in range(target, 0, -1):
        if history[i].role == "user":
            return i
    return max(0, n - max(1, int(n * keep_share)))
