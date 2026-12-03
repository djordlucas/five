"""The LLM client: one OpenAI-compatible chat completions client, two
backends chosen by config — local MLX (`mlx_lm.server`) or Mistral's hosted
API. Both speak the same API, so only base URL and auth differ.

MLX specifics: one server serves the model it was started with and 404s a
request naming any other, so the model sent is the server's --model (its HF
repo id). No num_ctx: MLX grows each request's cache as it needs.

Sampling as the old five ran qwen3.5: MLX's server samples greedily unless
told — at temperature 0 without a presence penalty, a small model fetches
the same page twelve times over. top_k is not in the OpenAI schema, so it
goes in extra_body. Thinking models get enable_thinking via
chat_template_kwargs (MLX); the reasoning comes back beside the content.
"""

import time
from dataclasses import dataclass, field

from openai import OpenAI

from ..config import Config

# Sampling of an ordinary reply.
SAMPLING = {"temperature": 1.0, "top_p": 0.95, "presence_penalty": 1.5}
TOP_K = 20
# How long one call may run: MLX generates on the host, a long reply can take a while.
CALL_TIMEOUT_S = 900.0


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant"
    content: str
    thinking: str | None = None


@dataclass
class Completion:
    content: str
    thinking: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_ms: int = field(default=0)


class Llm:
    """One chat model behind an OpenAI-compatible endpoint (mlx or mistral)."""

    def __init__(self, cfg: Config) -> None:
        self.backend = cfg.backend
        self.model = cfg.model
        self.think = cfg.think
        self.max_tokens = cfg.max_tokens
        base = cfg.endpoint.rstrip("/")
        self.client = OpenAI(
            base_url=base if base.endswith("/v1") else base + "/v1",
            api_key=cfg.mistral_api_key if cfg.backend == "mistral" else "five",  # MLX takes no key
            timeout=CALL_TIMEOUT_S,
        )

    def complete(self, messages: list[Message], max_tokens: int | None = None) -> Completion:
        started = time.perf_counter()
        res = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": m.role, "content": m.content} for m in messages],
            max_tokens=max_tokens or self.max_tokens,
            **SAMPLING,
            # Not part of the OpenAI schema: MLX reads these from the raw body.
            extra_body={"top_k": TOP_K, "chat_template_kwargs": {"enable_thinking": self.think}},
        )
        msg = res.choices[0].message
        thinking = getattr(msg, "reasoning", None) or getattr(msg, "reasoning_content", None)
        usage = res.usage
        return Completion(
            content=msg.content or "",
            thinking=thinking or None,
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )
