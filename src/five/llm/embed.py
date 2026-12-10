"""Optional embeddings client for the library's vector search (ADR-001:
`library/<id>/vec` keys). Off unless configured — FIVE_EMBED_ENDPOINT +
FIVE_EMBED_MODEL. MLX serves /v1/embeddings for embedding models; Mistral
has a hosted embeddings API. Without it, library_search stays word-based.
"""

import math


class Embedder:
    def __init__(self, endpoint: str, model: str, api_key: str = "") -> None:
        from openai import OpenAI

        base = endpoint.rstrip("/")
        self.model = model
        self.client = OpenAI(base_url=base if base.endswith("/v1") else base + "/v1",
                             api_key=api_key or "five", timeout=30.0)

    def embed(self, texts: list[str]) -> list[list[float]]:
        res = self.client.embeddings.create(model=self.model, input=texts)
        return [d.embedding for d in sorted(res.data, key=lambda d: d.index)]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
