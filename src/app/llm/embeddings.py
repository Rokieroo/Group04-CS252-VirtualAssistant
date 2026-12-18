"""Opt-in text embeddings, behind the same vendor boundary as other AI calls.

The batching contract here is for gemini-embedding-001. Embedding 2 aggregates
multiple inputs, so it needs a different adapter rather than silently reusing this
one. See https://ai.google.dev/gemini-api/docs/embeddings .
"""

import math
import os
import ssl

# Long-running workers embed new titles every night; keep the newest vectors only.
MAX_CACHED = 20_000


def clean(value):
    return " ".join(str(value).split())


class GeminiEmbeddingEncoder:
    model = "gemini-embedding-001:semantic-similarity:v1"

    def __init__(self, api_key="", *, client=None):
        self.api_key = api_key
        self.client = client
        self.cache = {}

    def prepare(self, texts):
        import httpx
        from google import genai
        from google.genai import errors, types

        if self.client is None:
            import truststore

            self.client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(
                    timeout=30000,
                    client_args={
                        "verify": truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    },
                ),
            )
        cleaned = list(dict.fromkeys(clean(t) for t in texts))
        wanted = set(cleaned)
        missing = []
        for key in cleaned:
            if key in self.cache:
                # Move cache hits to the end so frequently-reused keys stay hot (LRU).
                self.cache[key] = self.cache.pop(key)
            else:
                missing.append(key)
        for start in range(0, len(missing), 100):
            batch = missing[start : start + 100]
            try:
                response = self.client.models.embed_content(
                    model="gemini-embedding-001",
                    contents=batch,
                    config=types.EmbedContentConfig(task_type="SEMANTIC_SIMILARITY"),
                )
            except (errors.APIError, httpx.TransportError):
                raise RuntimeError("embedding_unavailable") from None
            vectors = [entry.values for entry in response.embeddings or []]
            if len(vectors) != len(batch):
                raise ValueError("invalid_embedding_count")
            checked = []
            for vector in vectors:
                if not vector or any(
                    type(v) not in (int, float) or not math.isfinite(v) for v in vector
                ):
                    raise ValueError("invalid_embedding_values")
                norm = math.hypot(*vector)
                if not math.isfinite(norm) or norm <= 0:
                    raise ValueError("invalid_embedding_values")
                checked.append([v / norm for v in vector])
            expected_dim = (
                len(next(iter(self.cache.values())))
                if self.cache
                else len(checked[0])
            )
            if any(len(v) != expected_dim for v in checked):
                raise ValueError("inconsistent_embedding_dimensions")
            self.cache.update(zip(batch, checked, strict=True))
            self._trim_cache(keep=wanted)

    def encode(self, value):
        return self.cache[clean(value)]

    def _trim_cache(self, *, keep: set[str]) -> None:
        """Drop the oldest vectors so the cache stays near ``MAX_CACHED``.

        Vectors this call needs are kept even past the limit, since ``encode`` reads
        them right after ``prepare``.
        """
        excess = len(self.cache) - MAX_CACHED
        if excess <= 0:
            return
        evict = []
        for key in self.cache:
            if key not in keep:
                evict.append(key)
                if len(evict) == excess:
                    break
        for key in evict:
            del self.cache[key]


def get_embedding_encoder():
    """No key, model or opted-in Gemini provider: remain entirely offline."""
    from app.llm.telemetry import live_llm_configured, warn_live_fallback

    model = os.getenv("EMBEDDING_MODEL", "").strip()
    if (
        os.getenv("LLM_PROVIDER", "fake").strip().lower() != "gemini"
        or model != "gemini-embedding-001"
        or not os.getenv("LLM_API_KEY", "").strip()
    ):
        if live_llm_configured() and model != "gemini-embedding-001":
            warn_live_fallback(
                "embeddings",
                "embedding_model_unset",
                embedding_model=model or "unset",
            )
        return None
    return GeminiEmbeddingEncoder(os.environ["LLM_API_KEY"].strip())
