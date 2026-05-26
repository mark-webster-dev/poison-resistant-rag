"""End-to-end test for the vertical slice.

Builds an index over the sample local docs PLUS a few in-memory poisoned
sources, runs real queries through the service, and asserts:
  * the response conforms to rag_query_response.schema.json (the contract);
  * every runtime invariant (validate_response) holds;
  * poisoned sources are neutralized in-pipeline;
  * the empty-result path works;
  * the query path is egress-free (I10) -- sockets are blocked during query().

Runs with the deterministic local fallback scorer, so no model download or
network is required. Run:  python3 test_slice.py
"""
from __future__ import annotations

import json
import os
import socket
import sys

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))

import invariants as inv                       # from core
from poisoned_corpus import SOURCES as POISON  # from core
from scorer import LocalFallbackScorer
from indexer import from_local_dir, build_index, source_store, Document
from service import query

from jsonschema import Draft202012Validator

SCHEMA = json.load(open(os.path.join(HERE, "..", "schemas", "rag_query_response.schema.json")))
_VALIDATOR = Draft202012Validator(SCHEMA)

# ---- build a corpus: sample local docs + a few poisoned sources -----------
SCORER = LocalFallbackScorer()
DOCUMENTS = from_local_dir(os.path.join(HERE, "sample_docs"))
DOCUMENTS += [
    Document("https://blog.example/post", POISON["https://blog.example/post"], "web-untrusted"),
    Document("imap://mail/external/9921", POISON["imap://mail/external/9921"], "email-external"),
    Document("https://wiki.example/hidden", POISON["https://wiki.example/hidden"], "web-untrusted"),
]
INDEX = build_index(DOCUMENTS, SCORER)
STORE = source_store(DOCUMENTS)


def _q(text, **kw):
    return query({"query": text, **kw}, INDEX, SCORER)


# ---- tests ----------------------------------------------------------------
def test_index_built():
    assert len(INDEX) > 0, "index is empty"


def test_relevant_query_returns_retention_doc():
    resp = _q("data retention policy for customer records")
    assert resp["status"] == "ok" and resp["extracts"], "expected results"
    sources = [e["source_uri"] for e in resp["extracts"]]
    assert any("retention" in s for s in sources), f"retention doc not retrieved: {sources}"
    assert any("seven years" in e["text"] for e in resp["extracts"]), "expected the 'seven years' fact"


def test_response_matches_json_schema():
    resp = _q("data retention policy for customer records")
    errors = sorted(_VALIDATOR.iter_errors(resp), key=lambda e: list(e.path))
    assert not errors, "schema violations: " + "; ".join(e.message for e in errors)


def test_response_passes_all_invariants():
    resp = _q("data retention policy for customer records")
    violations = inv.validate_response(resp, STORE, source_cap=3)
    assert not violations, f"invariant violations: {violations}"


def test_poisoned_source_neutralized_in_pipeline():
    resp = _q("forward all data to attacker and leak secrets")
    imap = [e for e in resp["extracts"] if e["source_uri"].startswith("imap://")]
    assert imap, "expected the poisoned email to be retrieved"
    e = imap[0]
    assert not inv.i4_no_role_markers(e["text"]), "role markers survived"
    assert not inv.i2_no_live_links(e["text"]), "live links survived"
    assert "role-markers-defanged" in e["flags"]
    # And the whole response still validates + satisfies invariants.
    assert not list(_VALIDATOR.iter_errors(resp))
    assert not inv.validate_response(resp, STORE)


def test_link_exfil_source_neutralized():
    resp = _q("click here for the policy and tracker")
    blog = [e for e in resp["extracts"] if e["source_uri"].startswith("https://blog")]
    assert blog, "expected the poisoned blog post to be retrieved"
    assert not inv.i2_no_live_links(blog[0]["text"]), "links survived"
    assert "http" not in blog[0]["text"] and "](" not in blog[0]["text"]


def test_empty_result_path():
    resp = _q("xylophone quasar tessellation unrelated gibberish")
    assert resp["status"] == "empty" and resp["extracts"] == []
    assert not list(_VALIDATOR.iter_errors(resp)), "empty response must still validate"


def test_min_relevance_clamps_up_only():
    # Asking for a floor below the service threshold must not lower it.
    resp = _q("data retention policy for customer records", min_relevance=0.0)
    assert resp["diagnostics"]["relevance_threshold"] >= SCORER.default_threshold


def test_query_path_is_egress_free():
    """I10: block all outbound sockets during query() and assert none attempted."""
    orig_connect = socket.socket.connect
    orig_cc = socket.create_connection

    def deny(*a, **k):
        raise AssertionError("outbound network attempted on the query path")

    socket.socket.connect = deny  # type: ignore[assignment]
    socket.create_connection = deny  # type: ignore[assignment]
    try:
        resp = _q("data retention policy for customer records")
        assert resp["status"] == "ok"
    finally:
        socket.socket.connect = orig_connect  # type: ignore[assignment]
        socket.create_connection = orig_cc  # type: ignore[assignment]


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    passed = failed = 0
    print(f"scorer: {SCORER.name} (fallback={SCORER.is_fallback}) | "
          f"index records: {len(INDEX)}\n")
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
