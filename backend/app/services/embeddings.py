"""Nomic embedding service backed by the local Ollama API."""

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
            timeout=settings.embedding_timeout_seconds,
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
