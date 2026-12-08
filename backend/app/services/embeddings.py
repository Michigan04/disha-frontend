"""Embeddings for academic passages and questions.

Two models, two vector columns:
- Ollama (nomic, 768 dims, `embedding`): local development.
- OpenRouter free model (1024 dims, `embedding_remote`): Vercel, where Ollama cannot run.
Both are free. A question is always compared with passages embedded by the same model.
"""

import math


from ..config import get_settings


def _embed(text: str, prefix: str) -> list[float]:
    if not text or not text.strip():
        raise ValueError("Cannot generate an embedding for empty text.")

    settings = get_settings()

    payload = {
        "model": settings.embedding_model,
        "prompt": f"{prefix}{text.strip()}",
    }

    endpoint = f"{settings.ollama_url.rstrip('/')}/api/embeddings"
    import httpx  # loaded on first use so API cold starts don't pay for it

    try:
        response = httpx.post(
            endpoint,
            json=payload,
            # Connecting fails fast when Ollama is absent (Vercel); reading may take a while.
            timeout=httpx.Timeout(settings.embedding_timeout_seconds, connect=2),
        )
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Ollama embedding request failed: {exc}") from exc

    embedding = data.get("embedding")

    if not isinstance(embedding, list):
        raise RuntimeError("Ollama response did not contain an embedding.")

    if len(embedding) != settings.embedding_dimensions:
        raise RuntimeError(
            f"Expected {settings.embedding_dimensions} dimensions, "
            f"received {len(embedding)}."
        )

    vector = [float(value) for value in embedding]

    if not all(math.isfinite(value) for value in vector):
        raise RuntimeError("Embedding contains non-finite values.")

    return vector


def embed_document(text: str) -> list[float]:
    """Generate an embedding for academic document content."""
    return _embed(text, "search_document: ")


def embed_query(text: str) -> list[float]:
    """Generate an embedding for a user's retrieval query."""
    return _embed(text, "search_query: ")


OPENROUTER_EMBEDDINGS = "https://openrouter.ai/api/v1/embeddings"


def remote_embeddings_enabled() -> bool:
    return bool(get_settings().openrouter_api_key.get_secret_value().strip())


def _embed_remote(texts: list[str], prefix: str) -> list[list[float]]:
    settings = get_settings()
    key = settings.openrouter_api_key.get_secret_value().strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not set.")
    import httpx

    try:
        response = httpx.post(
            OPENROUTER_EMBEDDINGS,
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": settings.openrouter_embedding_model,
                "input": [f"{prefix}{text.strip()}" for text in texts],
                "dimensions": settings.openrouter_embedding_dimensions,
            },
            timeout=20,
        )
        response.raise_for_status()
        data = sorted(response.json()["data"], key=lambda item: item["index"])
        vectors = [[float(value) for value in item["embedding"]] for item in data]
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"OpenRouter embedding request failed: {exc}") from exc
    if len(vectors) != len(texts) or any(len(v) != settings.openrouter_embedding_dimensions for v in vectors):
        raise RuntimeError("OpenRouter returned embeddings of the wrong shape.")
    return vectors


def embed_documents_remote(texts: list[str]) -> list[list[float]]:
    """Embed passages with the free OpenRouter model, 32 at a time."""
    vectors: list[list[float]] = []
    for start in range(0, len(texts), 32):
        vectors.extend(_embed_remote(texts[start:start + 32], "passage: "))
    return vectors


def embed_query_remote(text: str) -> list[float]:
    return _embed_remote([text], "query: ")[0]
