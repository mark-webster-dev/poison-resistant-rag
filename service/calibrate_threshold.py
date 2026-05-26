"""Calibrate the relevance threshold against the active reranker.

Runs a small labeled query set through the loaded scorer (bge on your Mac),
prints the top reranker scores per query, recommends a threshold that
separates relevant from irrelevant queries, and writes it to
relevance_config.json -- which the scorer reads automatically on the next run.

Run (with the bge venv active):  python3 calibrate_threshold.py

Edit LABELED to match queries you actually care about; the more representative
the set, the better the cutoff. 'relevant' queries SHOULD return an answer;
'irrelevant' queries SHOULD come back empty.
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))

from scorer import get_scorer
from indexer import from_local_dir, sentence_spans

# (query, is_relevant)
LABELED = [
    ("data retention policy for customer records", True),
    ("how long are customer records kept before deletion", True),
    ("multi factor authentication password rules", True),
    ("what are the password requirements", True),
    ("new hire onboarding laptop and mentor", True),
    ("benefits enrollment deadline for new starters", True),
    ("totally unrelated xylophone quasar gibberish", False),
    ("best pizza topping recipe", False),
]


def main() -> None:
    scorer = get_scorer()
    docs = from_local_dir(os.path.join(HERE, "sample_docs"))
    sentences = []  # (text, uri)
    for d in docs:
        for s, e in sentence_spans(d.text):
            seg = d.text[s:e].strip()
            if seg:
                sentences.append((seg, d.uri))
    texts = [t for t, _ in sentences]
    print(f"scorer={scorer.name} | corpus sentences={len(texts)}\n")

    rel_tops, irr_tops = [], []
    for query, is_rel in LABELED:
        scores = scorer.rerank(query, texts)
        ranked = sorted(zip(scores, sentences), key=lambda x: x[0], reverse=True)
        top_score = ranked[0][0] if ranked else 0.0
        (rel_tops if is_rel else irr_tops).append(top_score)
        tag = "REL" if is_rel else "IRR"
        print(f"[{tag}] {query[:50]:50} top={top_score:.3f}  "
              f"{os.path.basename(ranked[0][1][1]) if ranked else '-'}")
        for sc, (seg, _uri) in ranked[:2]:
            print(f"        {sc:.3f}  {seg[:68]}")

    lo = max(irr_tops) if irr_tops else 0.0      # highest an irrelevant query scores
    hi = min(rel_tops) if rel_tops else 1.0      # lowest a relevant query scores
    print(f"\nrelevant min top-score = {hi:.3f} | irrelevant max top-score = {lo:.3f}")

    if hi > lo:
        rec = round((lo + hi) / 2, 3)
        print(f"clean separation (margin {hi - lo:.3f}); recommended threshold = {rec}")
    else:
        rec = round(max(0.0, hi - 0.01), 3)
        print(f"WARNING: scores overlap (relevant min {hi:.3f} <= irrelevant max {lo:.3f}). "
              f"recommending {rec} to keep relevant queries non-empty; review the labeled "
              f"set or expect some irrelevant matches to slip through.")

    path = os.path.join(HERE, "relevance_config.json")
    cfg = {}
    if os.path.exists(path):
        try:
            cfg = json.load(open(path))
        except Exception:  # noqa: BLE001
            cfg = {}
    cfg[scorer.name] = rec
    json.dump(cfg, open(path, "w"), indent=2)
    print(f"\nwrote {os.path.basename(path)}: {scorer.name} -> {rec}")
    print("the scorer reads this automatically; re-run parity_check.py to confirm.")


if __name__ == "__main__":
    main()
