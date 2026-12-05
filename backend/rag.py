from __future__ import annotations

import hashlib
import logging
import re
from typing import Sequence

import numpy as np

from .config import get_settings

logger = logging.getLogger("coldchain.rag")

_ACTIVE_EMBEDDING_MODEL: str | None = None


def _normalize(vec: Sequence[float] | np.ndarray) -> list[float]:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-8:
        arr = arr / norm
    return arr.tolist()


def _deterministic_domain_embedding(text: str, dim: int = 768) -> list[float]:
    """
    Offline-only deterministic 768d feature-hashing vector used strictly when GEMINI_API_KEY
    is not yet set (e.g. build-time seeding or CI tests). Automatically replaced by
    gemini-embedding-2 vectors once GEMINI_API_KEY is present.
    """
    vec = np.zeros(dim, dtype=np.float32)
    lowered = text.lower()
    tokens = re.findall(r"[a-z0-9°<>+-]+", lowered)

    # Unigrams + bigrams + character trigrams for cross-lingual & numeric tolerance matching
    features: list[tuple[str, float]] = [(tok, 1.5) for tok in tokens]
    for i in range(len(tokens) - 1):
        features.append((f"{tokens[i]}_{tokens[i + 1]}", 2.0))
    for tok in tokens:
        if len(tok) >= 4:
            for j in range(len(tok) - 2):
                features.append((f"tri:{tok[j:j + 3]}", 0.4))

    # Cold-chain domain concept expansions (supports Hinglish / Kannada-English transliteration terms too)
    concept_synonyms = {
        "excursion_gt8_gt15": (
            ["12", "12c", "12°c", ">8", "above 8", "20 min", "20 mins", "munche", "hogide", "vaccine", "mrna", "sop-cc-04"],
            4.5,
        ),
        "excursion_minor_lt15": (["<15", "under 15", "5 min", "10 min", "brief", "transient", "door open", "sop-cc-01"], 3.5),
        "freezing_subzero": (["freeze", "frozen", "<2", "below 2", "0c", "-2c", "ice", "sub-zero", "sop-cc-02"], 3.5),
        "broken_seal": (["seal", "tamper", "broken", "damage", "aagide", "lock", "sop-cc-03"], 3.5),
        "compressor_reefer": (["compressor", "cooling", "reefer", "stop", "aaytu", "failure", "transfer", "sop-cc-05"], 3.0),
        "frozen_biologics": (["-20", "-25", "plasma", "deep freeze", "sop-cc-06"], 3.5),
        "dairy_perishable": (["dairy", "milk", "probiotic", "curd", "perishable", "sop-cc-07"], 3.5),
        "qa_disposition": (["qa", "disposition", "safe", "unsafe", "audit", "quarantine", "officer", "sop-cc-08"], 3.0),
    }
    for concept_key, (triggers, weight) in concept_synonyms.items():
        hits = sum(1 for trig in triggers if trig in lowered)
        if hits:
            features.append((f"concept:{concept_key}", weight * min(hits, 3)))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * weight

    return _normalize(vec)


def embed_texts(texts: list[str]) -> tuple[list[list[float]], str]:
    """
    Embeds one or more texts into 768-dimensional normalized vectors using `gemini-embedding-2`
    via the official Google GenAI SDK (`google-genai`).
    Returns (vectors, model_used).
    """
    global _ACTIVE_EMBEDDING_MODEL
    settings = get_settings()
    dim = settings.embedding_dimensions

    if not settings.gemini_api_key:
        return ([_deterministic_domain_embedding(t, dim) for t in texts], "deterministic-local-768")

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=settings.gemini_api_key)
        candidates = (
            [_ACTIVE_EMBEDDING_MODEL] + [m for m in settings.ordered_embedding_models() if m != _ACTIVE_EMBEDDING_MODEL]
            if _ACTIVE_EMBEDDING_MODEL
            else settings.ordered_embedding_models()
        )

        last_err: Exception | None = None
        for model_name in candidates:
            if not model_name:
                continue
            try:
                res = client.models.embed_content(
                    model=model_name,
                    contents=texts,
                    config=types.EmbedContentConfig(output_dimensionality=dim),
                )
                if res.embeddings and len(res.embeddings) == len(texts):
                    vectors = [_normalize(emb.values) for emb in res.embeddings]
                    _ACTIVE_EMBEDDING_MODEL = model_name
                    return vectors, model_name
            except Exception as exc:
                last_err = exc
                logger.warning("Embedding call with model '%s' failed (%s); trying next candidate", model_name, exc)

        if last_err:
            raise last_err
    except Exception as exc:
        logger.warning("Falling back to deterministic 768d embeddings due to API error: %s", exc)

    return ([_deterministic_domain_embedding(t, dim) for t in texts], "deterministic-local-768")


def embed_query(query: str) -> tuple[list[float], str]:
    vectors, model_used = embed_texts([query])
    return vectors[0], model_used


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-8:
        return 0.0
    return float(np.dot(a, b) / denom)
