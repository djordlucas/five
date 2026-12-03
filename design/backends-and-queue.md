# LLM backends and the call queue

One OpenAI-compatible client, two backends, chosen by configuration; all
calls go through a queue with N slots.

## Backends

| Backend | Endpoint | Auth | Notes |
|---|---|---|---|
| MLX (local, Apple silicon) | `FIVE_MLX_ENDPOINT` (default `http://localhost:8080`, in podman `http://host.containers.internal:8080`) | none | `mlx_lm.server` via `make mlx`; the `model` sent **must equal the server's `--model`** (its HF repo id) or it 404s |
| Mistral (hosted) | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` from env, never logged, never passed to tool containers | supports response formats (MLX cannot); billed per token, rate-limited |

Config: `FIVE_BACKEND=mlx|mistral`, `FIVE_MODEL`, endpoint, `FIVE_MAX_TOKENS`
(default 8192 — the servers' own default is only 512), `FIVE_THINK`.

## Sampling

- Ordinary replies: temperature 1.0, top_p 0.95, top_k 20, presence_penalty
  1.5 (top_k goes in `extra_body` — not in the OpenAI schema). Greedy
  sampling makes a small model loop; the presence penalty alone breaks JSON.
- JSON-constrained replies: temperature 0, schema in the prompt (MLX), or a
  response format (Mistral).
- Thinking models: `chat_template_kwargs.enable_thinking` (MLX) / native
  thinking (Mistral), per `FIVE_THINK`; the reasoning comes back beside the
  content and is journaled as `thinking`, shown folded in the UI.

## The queue

- All model calls go through one async queue: at most `FIVE_LLM_SLOTS`
  in flight (match the server: MLX's `--decode-concurrency`), the rest
  queued — chat turns first, then background work.
- **429**: retry up to 4 times with fixed waits [5, 15, 30, 60]s, honoring
  `Retry-After` capped at 120s; the request keeps its slot while waiting.
- Other provider errors fail the turn (journaled); the queue moves on.
- Per-call timeout is generous (MLX generates on the host): 900s.

## Limits

- One client, one backend at a time; switching backend = config change +
  restart.
- Hosted calls count against a per-run token budget (DESIGN.md risks); the
  journal's `llm_response` events carry usage for accounting.
