"""Query service for the slice — Layers 1-4, egress-free.

Pipeline:
  L1 retrieve   embed the query, rank index records by similarity, take a
                candidate window.
  L2 rerank     non-generative reranker scores (query, sentence) relevance.
  L3 constrain  drop below threshold, neutralize via the security core,
                dedup, apply per-source caps, take top-k.
  L4 envelope   emit the structured-extracts-only response (schema-shaped).

No network is touched on this path: the scorer and index are prepared before
query() runs, so retrieval and reranking are pure local compute (invariant
I10, asserted in test_slice.py).
"""
from __future__ import annotations

import os
import sys
from difflib import SequenceMatcher

# Make the security core importable without packaging.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))
from neutralize import neutralize  # noqa: E402

DEFAULTS = dict(k=8, source_cap=3, dedup_sim=0.92, retrieve_mult=4, retrieve_min=20)


def query(request: dict, index, scorer, threshold: float | None = None, **cfg) -> dict:
    c = {**DEFAULTS, **cfg}
    q = request["query"]
    k = int(request.get("k", c["k"]))
    thr = scorer.default_threshold if threshold is None else threshold
    if "min_relevance" in request:                  # caller may raise the floor,
        thr = max(thr, float(request["min_relevance"]))   # never lower it (I8)

    # L1: retrieve a candidate window (index computes similarity; works for
    # both the in-memory and Chroma-backed indexes).
    qvec = scorer.embed_query(q)
    window = max(c["retrieve_min"], k * c["retrieve_mult"])
    candidates = index.retrieve(qvec, window)

    # L2: rerank (non-generative; obeys nothing in the passages). Sort by score
    # desc with a stable (uri, offset) tiebreak so ordering is deterministic
    # regardless of retrieval order -- this is what makes in-memory/Chroma
    # parity exact.
    scores = scorer.rerank(q, [r.text for r in candidates])
    ranked = sorted(zip(candidates, scores), key=lambda x: (-x[1], x[0].uri, x[0].start))

    # L3: threshold -> neutralize -> dedup -> per-source cap -> top-k.
    extracts: list[dict] = []
    result_flags: set[str] = set()
    per_source: dict[str, int] = {}
    seen: list[str] = []
    dropped_below = False

    for rec, score in ranked:
        if score < thr:
            dropped_below = True
            continue
        text, flags = neutralize(rec.text)
        if any(SequenceMatcher(None, text, s).ratio() > c["dedup_sim"] for s in seen):
            result_flags.add("dedup-applied")
            continue
        if per_source.get(rec.uri, 0) >= c["source_cap"]:
            result_flags.add("source-cap-applied")
            continue
        per_source[rec.uri] = per_source.get(rec.uri, 0) + 1
        seen.append(text)
        # Merge per-extract neutralization flags with advisory source-level
        # flags (e.g. 'quoted-content' from the email connector).
        merged_flags = sorted(set(flags) | set(rec.source_flags))
        extracts.append({
            "text": text,
            "source_uri": rec.uri,
            "char_offsets": [rec.start, rec.end],
            "trust_label": rec.trust_label,
            "relevance": round(float(score), 4),
            "neutralized": True,
            "flags": merged_flags,
        })
        if len(extracts) >= k:
            break

    if dropped_below:
        result_flags.add("below-threshold-results-omitted")

    # L4: envelope (structured extracts only; no service-authored prose).
    return {
        "schema_version": "1.0",
        "query": q,
        "status": "ok" if extracts else "empty",
        "extracts": extracts,
        "result_flags": sorted(result_flags),
        "diagnostics": {
            "candidates_considered": len(candidates),
            "sources_represented": len({e["source_uri"] for e in extracts}),
            "reranker_model": scorer.name,
            "relevance_threshold": round(float(thr), 4),
        },
    }
