"""Parity check: in-memory index vs Chroma, using the same scorer.

On your Mac (after `pip install -r requirements.txt`) this picks the real
bge-m3 + bge-reranker-v2-m3 via get_scorer() and confirms that:
  * the Chroma-backed pipeline returns the same results as the in-memory one, and
  * both produce schema-valid, invariant-clean responses.

In an environment without Hugging Face access it runs with the deterministic
fallback scorer, which proves the wiring and the parity logic (not bge quality).

Run:  python3 parity_check.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))

import invariants as inv
from scorer import get_scorer
from indexer import from_local_dir, build_index, source_store
from chroma_index import build_chroma_index
from service import query
from jsonschema import Draft202012Validator

SCHEMA = json.load(open(os.path.join(HERE, "..", "schemas", "rag_query_response.schema.json")))
VALIDATOR = Draft202012Validator(SCHEMA)

QUERIES = [
    "data retention policy for customer records",
    "multi factor authentication password rules",
    "new hire onboarding laptop mentor",
    "totally unrelated xylophone quasar gibberish",
]


def run() -> None:
    scorer = get_scorer()
    docs = from_local_dir(os.path.join(HERE, "sample_docs"))
    store = source_store(docs)
    mem = build_index(docs, scorer)
    tmp = tempfile.mkdtemp(prefix="rag-chroma-")
    chroma = build_chroma_index(docs, scorer, tmp)

    print(f"scorer={scorer.name} (fallback={getattr(scorer, 'is_fallback', False)}) | "
          f"docs={len(docs)} | mem={len(mem)} chroma={len(chroma)} records\n")

    mismatches = 0
    for q in QUERIES:
        r_mem = query({"query": q}, mem, scorer)
        r_ch = query({"query": q}, chroma, scorer)
        for tag, r in (("mem", r_mem), ("chroma", r_ch)):
            errs = list(VALIDATOR.iter_errors(r))
            assert not errs, f"{tag} schema: {[e.message for e in errs]}"
            viol = inv.validate_response(r, store)
            assert not viol, f"{tag} invariants: {viol}"
        s_mem = [e["source_uri"] for e in r_mem["extracts"]]
        s_ch = [e["source_uri"] for e in r_ch["extracts"]]
        same = (s_mem == s_ch) and (r_mem["status"] == r_ch["status"])
        mismatches += 0 if same else 1
        mark = "OK  " if same else "DIFF"
        print(f"[{mark}] {q[:46]:46} mem={r_mem['status']}({len(s_mem)}) "
              f"chroma={r_ch['status']}({len(s_ch)})")
        if not same:
            print(f"       mem    = {s_mem}")
            print(f"       chroma = {s_ch}")

    print()
    if mismatches:
        print(f"PARITY: {mismatches} mismatch(es).")
        sys.exit(1)
    print("PARITY: in-memory and Chroma agree; both schema-valid and invariant-clean.")


if __name__ == "__main__":
    run()
