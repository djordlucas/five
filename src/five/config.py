"""Configuration comes from the environment only. `uv run` loads .env when
present (uv does that itself); the container sets the same variables.
The one table of variables lives in design/api-and-ui.md; .env.example
mirrors it."""

import os
from dataclasses import dataclass
from pathlib import Path

MLX_ENDPOINT = "http://localhost:8080"
MISTRAL_ENDPOINT = "https://api.mistral.ai/v1"
# The separate UI's origins; never "*" (a foreign page must not drive five).
CORS_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"


@dataclass(frozen=True)
class Config:
    """How five talks to the model, and where it keeps its data."""

    # Which server runs the model: local MLX, or Mistral's hosted API. Both
    # speak the OpenAI chat completions API.
    backend: str  # "mlx" | "mistral"
    # The model's name. MLX's server 404s a request whose model does not match the
    # one it was started with, so for MLX this is the server's --model (its
    # Hugging Face repo id), not a display label. For Mistral it is the API's model name.
    model: str
    # MLX's server (`mlx_lm.server`).
    mlx_endpoint: str
    # Mistral's hosted API.
    mistral_endpoint: str
    # Mistral's key: environment only, never logged, never passed to tool containers.
    mistral_api_key: str
    # Whether a thinking model thinks before each reply (enable_thinking).
    think: bool
    # The reply's token limit when the caller sets none; the servers' own default is 512.
    max_tokens: int
    # The context window budget per model call, in tokens.
    context_tokens: int
    # Model calls in flight at once (match the server's concurrency).
    llm_slots: int
    # Tool calls in parallel per turn.
    tool_slots: int
    # Model calls per turn cap.
    max_steps: int
    # Scheduler tick interval, milliseconds.
    tick_ms: int
    # Per-run token budget, enforced by the queue; 0 = unlimited (local MLX).
    token_budget_per_run: int
    # Tool execution backend: "podman" (production isolation) or "local"
    # (dev/test subprocess; refused when the API binds non-loopback).
    tool_executor: str
    # The working directory; all of five's data lives in it, under .five/.
    workspace: Path
    # Five's own data: <workspace>/.five — the database.
    home: Path
    # The journal database (append-only events): <home>/journal.db.
    db: Path
    # The state database (messages, kv, approvals, …): <home>/state.db.
    state_db: Path
    # Where the HTTP API listens (host:port). The web UI is served separately.
    api_addr: str
    # Origins the API answers cross-origin (the separate UI's); comma-separated.
    cors_origins: str
    # Optional embeddings endpoint for the library's vector search
    # (FIVE_EMBED_ENDPOINT + FIVE_EMBED_MODEL). Empty = word search only.
    embed_endpoint: str
    embed_model: str
    # Cap on long-term memory entries (memory/*); reflect prunes to this.
    memory_cap: int

    @property
    def endpoint(self) -> str:
        return self.mlx_endpoint if self.backend == "mlx" else self.mistral_endpoint

    @property
    def api_host(self) -> str:
        return self.api_addr.rsplit(":", 1)[0]

    @property
    def api_port(self) -> int:
        return int(self.api_addr.rsplit(":", 1)[1])

    @property
    def api_loopback(self) -> bool:
        return self.api_host in ("127.0.0.1", "localhost", "::1")


def load_config(env: dict[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    backend = env.get("FIVE_BACKEND") or "mlx"
    if backend not in ("mlx", "mistral"):
        raise ValueError(f'FIVE_BACKEND must be "mlx" or "mistral", not "{backend}"')
    executor = env.get("FIVE_TOOL_EXECUTOR") or "podman"
    if executor not in ("podman", "local"):
        raise ValueError(f'FIVE_TOOL_EXECUTOR must be "podman" or "local", not "{executor}"')
    api_addr = env.get("FIVE_API_ADDR") or "127.0.0.1:5555"
    api_host = api_addr.rsplit(":", 1)[0]
    loopback = api_host in ("127.0.0.1", "localhost", "::1")
    if executor == "local" and not loopback:
        raise ValueError("FIVE_TOOL_EXECUTOR=local is refused when FIVE_API_ADDR binds non-loopback")
    mistral_api_key = env.get("MISTRAL_API_KEY") or ""
    if backend == "mistral" and not mistral_api_key:
        raise ValueError("FIVE_BACKEND=mistral needs MISTRAL_API_KEY")
    workspace = Path(env.get("FIVE_WORKSPACE") or ".").resolve()
    home = workspace / ".five"
    return Config(
        backend=backend,
        model=env.get("FIVE_MODEL") or "mlx-community/Qwen3.5-4B-MLX-4bit",  # qwen3.5:4b, 4-bit
        mlx_endpoint=env.get("FIVE_MLX_ENDPOINT") or MLX_ENDPOINT,
        mistral_endpoint=env.get("FIVE_MISTRAL_ENDPOINT") or MISTRAL_ENDPOINT,
        mistral_api_key=mistral_api_key,
        think=flag(env.get("FIVE_THINK"), "FIVE_THINK"),
        max_tokens=int(env.get("FIVE_MAX_TOKENS") or "8192"),
        context_tokens=positive(env.get("FIVE_CONTEXT_TOKENS"), 16384, "FIVE_CONTEXT_TOKENS"),
        llm_slots=positive(env.get("FIVE_LLM_SLOTS"), 4, "FIVE_LLM_SLOTS"),
        tool_slots=positive(env.get("FIVE_TOOL_SLOTS"), 4, "FIVE_TOOL_SLOTS"),
        max_steps=positive(env.get("FIVE_MAX_STEPS"), 12, "FIVE_MAX_STEPS"),
        tick_ms=positive(env.get("FIVE_TICK_MS"), 1000, "FIVE_TICK_MS"),
        token_budget_per_run=int(env.get("FIVE_TOKEN_BUDGET_PER_RUN") or "0"),
        tool_executor=executor,
        workspace=workspace,
        home=home,
        db=home / "journal.db",
        state_db=home / "state.db",
        api_addr=api_addr,
        cors_origins=env.get("FIVE_CORS_ORIGINS") or CORS_ORIGINS,
        embed_endpoint=env.get("FIVE_EMBED_ENDPOINT") or "",
        embed_model=env.get("FIVE_EMBED_MODEL") or "",
        memory_cap=positive(env.get("FIVE_MEMORY_CAP"), 5000, "FIVE_MEMORY_CAP"),
    )


def flag(v: str | None, name: str) -> bool:
    if v is None or v == "" or v == "off" or v == "0":
        return False
    if v == "on" or v == "1":
        return True
    raise ValueError(f"{name} must be on or off, not {v!r}")


def positive(v: str | None, fallback: int, name: str) -> int:
    if v is None:
        return fallback
    n = int(v)
    if n < 1:
        raise ValueError(f"{name} must be >= 1, not {n}")
    return n
