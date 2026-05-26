"""Chroma-backed index tests (runs with the deterministic fallback scorer).

Proves the Chroma path produces schema-valid, invariant-clean responses and
matches the in-memory index exactly. Requires `chromadb`. Run:

    python3 test_chroma.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))

import invariants as inv
from scorer import LocalFallbackScorer
from indexer import from_local_dir, build_index, source_store
from chroma_index import build_chroma_index
from service import query
from jsonschema import Draft202012Validator

SCHEMA = json.load(open(os.path.join(HERE, "..", "schemas", "rag_query_response.schema.json")))
VALIDATOR = Draft202012Validator(SCHEMA)

SCORER = LocalFallbackScorer()
DOCS = from_local_dir(os.path.join(HERE, "sample_docs"))
STORE = source_store(DOCS)
TMP = tempfile.mkdtemp(prefix="rag-chroma-test-")
CHROMA = build_chroma_index(DOCS, SCORER, TMP)
MEM = build_index(DOCS, SCORER)


def test_chroma_index_built():
    assert len(CHROMA) == len(MEM) > 0, f"chroma={len(CHROMA)} mem={len(MEM)}"


def test_chroma_response_valid_and_invariant_clean():
    resp = query({"query": "data retention policy for customer records"}, CHROMA, SCORER)
    assert resp["status"] == "ok" and resp["extracts"]
    assert not list(VALIDATOR.iter_errors(resp)), "schema violations"
    assert not inv.validate_response(resp, STORE), "invariant violations"


def test_chroma_matches_in_memory():
    for q in ("data retention policy for customer records",
              "multi factor authentication password rules",
              "onboarding laptop mentor"):
        a = query({"query": q}, MEM, SCORER)
        b = query({"query": q}, CHROMA, SCORER)
        assert a["status"] == b["status"], f"status differs for {q!r}"
        assert [e["source_uri"] for e in a["extracts"]] == \
               [e["source_uri"] for e in b["extracts"]], f"ordering differs for {q!r}"


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    passed = failed = 0
    print(f"chroma records: {len(CHROMA)} | in-memory records: {len(MEM)}\n")
    for t in tests:
        try:
            t()
            passed += 1
            print(f"PASS  {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {t.__name__}: {e}")
    print(f"\n{passed} passed, {failed} failed, {len(tests)} total")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
