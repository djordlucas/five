"""Configuration comes from the environment only. `uv run` loads .env when
present (uv does that itself); the container sets the same variables."""

import os
from dataclasses import dataclass
from pathlib import Path

MLX_ENDPOINT = "http://localhost:8080"


@dataclass(frozen=True)
class Config:
    """How five talks to the model and where it keeps its one conversation."""

    # The model's name. MLX's server 404s a request whose model does not match the
    # one it was started with, so this is the server's --model (its Hugging Face
    # repo id), not a display label.
    model: str
    # MLX's server (`mlx_lm.server`), which speaks the OpenAI chat completions API.
    endpoint: str
    # Whether a thinking model thinks before each reply (the chat template's enable_thinking).
    think: bool
    # The reply's token limit when the caller sets none; the server's own default is 512.
    max_tokens: int
    # The working directory; all of five's data lives in it, under .five/.
    workspace: Path
    # Five's own data: <workspace>/.five — the chat database.
    home: Path
    # The chat database: <home>/chat.db.
    chat_db: Path
    # Where the HTTP API listens (host:port). The web UI is served separately.
    api_addr: str
    # Origins the API answers cross-origin (the separate UI's); comma-separated, "*" for any.
    cors_origins: str

    @property
    def api_host(self) -> str:
        return self.api_addr.rsplit(":", 1)[0]

    @property
    def api_port(self) -> int:
        return int(self.api_addr.rsplit(":", 1)[1])


def load_config(env: dict[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    workspace = Path(env.get("FIVE_WORKSPACE") or ".").resolve()
    home = workspace / ".five"
    return Config(
        model=env.get("FIVE_MODEL") or "mlx-community/Qwen3.5-4B-MLX-4bit",  # qwen3.5:4b, 4-bit
        endpoint=env.get("FIVE_MLX_ENDPOINT") or MLX_ENDPOINT,
        think=flag(env.get("FIVE_THINK"), "FIVE_THINK"),
        max_tokens=int(env.get("FIVE_MAX_TOKENS") or "8192"),
        workspace=workspace,
        home=home,
        chat_db=home / "chat.db",
        api_addr=env.get("FIVE_API_ADDR") or "127.0.0.1:5555",
        cors_origins=env.get("FIVE_CORS_ORIGINS") or "*",
    )


def flag(v: str | None, name: str) -> bool:
    if v is None or v == "" or v == "off" or v == "0":
        return False
    if v == "on" or v == "1":
        return True
    raise ValueError(f"{name} must be on or off, not {v!r}")
