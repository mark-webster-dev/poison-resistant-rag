"""Pluggable embedder + reranker for the RAG slice.

Both implementations are *non-generative* — they score relevance, they do not
produce text, so there is no instruction-following surface on the untrusted
path (decision 4). The scorer is injected, so the real models run on your Mac
while a deterministic stdlib fallback keeps the pipeline runnable and testable
anywhere (no model download, no network).

Both scorers emit fixed-dimension L2-normalized float embeddings, so the same
vectors work with the in-memory index and with Chroma. Retrieval similarity is
a dot product (cosine, since vectors are normalized) computed by the index;
reranking is the scorer's job.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys

_WORD = re.compile(r"[a-z0-9]+")
_FALLBACK_DIM = 512
_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "relevance_config.json")


def configured_threshold(scorer_name: str, default: float) -> float:
    """Read a calibrated per-scorer threshold from relevance_config.json if
    present (written by calibrate_threshold.py); otherwise use `default`."""
    try:
        with open(_CONFIG_PATH) as fh:
            return float(json.load(fh)[scorer_name])
    except (OSError, KeyError, ValueError, TypeError):
        return default


def _tokens(s: str) -> list[str]:
    return _WORD.findall(s.lower())


def _stable_idx(token: str, dim: int) -> int:
    # hashlib (not Python's salted hash) so embeddings are stable across
    # processes — required for a persistent Chroma index.
    return int(hashlib.md5(token.encode("utf-8")).hexdigest(), 16) % dim


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm else vec


class LocalFallbackScorer:
    """Deterministic, stdlib-only. Embedding = hashed bag-of-words into a
    fixed-dim float vector; rerank = query-term coverage. Lower quality than
    bge, but a genuine non-generative scorer with identical security
    properties and Chroma-compatible vectors."""

    name = "local-fallback-reranker"
    embedding_dim = _FALLBACK_DIM
    is_fallback = True

    def __init__(self) -> None:
        self.default_threshold = configured_threshold(self.name, 0.30)

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            vec = [0.0] * _FALLBACK_DIM
            for tok in _tokens(t):
                vec[_stable_idx(tok, _FALLBACK_DIM)] += 1.0
            out.append(_l2_normalize(vec))
        return out

    def embed_query(self, query: str) -> list[float]:
        return self.embed([query])[0]

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        q = set(_tokens(query))
        if not q:
            return [0.0] * len(passages)
        return [round(min(1.0, len(q & set(_tokens(p))) / len(q)), 4) for p in passages]


class BgeScorer:
    """Real stack: BAAI/bge-m3 embeddings + BAAI/bge-reranker-v2-m3.
    Models load once at construction; the query path is then local compute."""

    name = "bge-reranker-v2-m3"
    embedding_dim = 1024
    is_fallback = False

    def __init__(self) -> None:
        # Use sentence-transformers for BOTH the embedder and the cross-encoder
        # reranker. (FlagEmbedding's reranker calls tokenizer.prepare_for_model,
        # which recent transformers versions removed -- it breaks on new stacks.
        # CrossEncoder uses the standard tokenizer path the embedder already uses.)
        from sentence_transformers import SentenceTransformer, CrossEncoder  # lazy, heavy

        self._emb = SentenceTransformer("BAAI/bge-m3")
        self._ce = CrossEncoder("BAAI/bge-reranker-v2-m3", max_length=512)
        # Provisional 0.30 (was 0.50, which dropped good answers); the real value
        # comes from relevance_config.json once calibrate_threshold.py is run.
        self.default_threshold = configured_threshold(self.name, 0.30)

    def embed(self, texts: list[str]) -> list[list[float]]:
        rows = self._emb.encode(texts, normalize_embeddings=True)
        return [list(map(float, row)) for row in rows]

    def embed_query(self, query: str) -> list[float]:
        return list(map(float, self._emb.encode([query], normalize_embeddings=True)[0]))

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        raw = self._ce.predict([[query, p] for p in passages])
        # Normalize to 0-1 robustly across sentence-transformers versions:
        # a 1-label reranker usually already applies sigmoid (output in 0-1);
        # if a version returns a raw logit, squash it ourselves.
        out = []
        for x in raw:
            v = float(x)
            if not 0.0 <= v <= 1.0:
                v = 1.0 / (1.0 + math.exp(-v))
            out.append(round(v, 4))
        return out


def get_scorer():
    # Log to stderr: when this runs inside the stdio MCP server, stdout is the
    # JSON-RPC channel and must stay clean.
    try:
        scorer = BgeScorer()
        print("[scorer] using bge-m3 + bge-reranker-v2-m3", file=sys.stderr)
        return scorer
    except Exception as exc:  # noqa: BLE001
        print(f"[scorer] bge unavailable ({type(exc).__name__}); using local fallback",
              file=sys.stderr)
        return LocalFallbackScorer()
