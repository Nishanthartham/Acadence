"""Optional local semantic embeddings, independent of the answer provider."""

import math
import httpx
from fastapi import HTTPException

from .config import settings

MODEL = "nomic-embed-text:latest"
DIMENSIONS = 768
# On the lecture corpus, unrelated queries reached 0.61 cosine similarity.
# Full-text matches remain eligible independently.
MIN_SIMILARITY = 0.65
MODEL_ID = f"ollama:{MODEL}:{DIMENSIONS}"


def embed(texts, *, interactive=False):
    prefix = "search_query: " if interactive else "search_document: "
    vectors = []
    try:
        with httpx.Client(timeout=90, trust_env=False, follow_redirects=False) as client:
            for start in range(0, len(texts), 16):
                inputs = [prefix + text for text in texts[start : start + 16]]
                response = client.post(
                    settings.ollama_url.rstrip("/") + "/api/embed",
                    json={"model": MODEL, "input": inputs, "truncate": False},
                )
                response.raise_for_status()
                batch = response.json()["embeddings"]
                if not isinstance(batch, list) or len(batch) != len(inputs):
                    raise ValueError()
                for vector in batch:
                    if (
                        not isinstance(vector, list)
                        or len(vector) != DIMENSIONS
                        or not any(vector)
                        or any(
                            type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 3e38
                            for x in vector
                        )
                    ):
                        raise ValueError()
                vectors.extend(batch)
    except (httpx.HTTPError, KeyError, TypeError, ValueError, OverflowError):
        raise HTTPException(502, "Local Ollama embeddings unavailable or invalid") from None
    return vectors
