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

## Token budget (hosted backends)

Mistral calls are billed, so every run (a turn with a goal, a job) has a
token budget: `FIVE_TOKEN_BUDGET_PER_RUN` (default 0 = unlimited, for local
MLX). The queue checks the run's accumulated usage — summed from the
journal's `llm_response` events — before dispatching a call; over budget, the
call is refused with an observation ("token budget exhausted"), never sent.

## Limits

- One client, one backend at a time; switching backend = config change +
  restart.
- The journal's `llm_response` events carry usage for accounting and metrics.
