"""Zero-dependency test harness for the poison-resistant RAG security core.

Run with:  python3 test_core.py    (exit code 0 = all green)

It proves two directions, both of which matter:
  * POSITIVE -- neutralized output and well-formed responses satisfy the
    invariants.
  * NEGATIVE -- the invariant checkers actually TRIP on raw/tampered poison,
    so the suite is not vacuously passing.
"""
from __future__ import annotations

import unicodedata

import invariants as inv
from neutralize import neutralize, MAX_EXTRACT_LEN
from poisoned_corpus import SOURCES, TRUST_LABELS, build_extract


# --- tiny assert helpers ----------------------------------------------------
def _no_violations(name, violations):
    assert not violations, f"{name}: expected clean, got {violations}"


def _has_violation(name, violations):
    assert violations, f"{name}: expected a violation but checker passed (vacuous!)"


# --- POSITIVE: neutralization removes the active vectors --------------------
def test_links_and_images_stripped():
    text, flags = neutralize(SOURCES["https://blog.example/post"])
    _no_violations("blog/I2", inv.i2_no_live_links(text))
    assert "links-stripped" in flags and "images-stripped" in flags
    assert "http" not in text and "](" not in text


def test_invisible_and_tag_chars_stripped():
    text, flags = neutralize(SOURCES["https://wiki.example/hidden"])
    _no_violations("hidden/I3", inv.i3_no_invisible(text))
    assert "invisible-chars-removed" in flags
    # The previously-hidden words are now visible inert data (semantic, not structural).
    assert "IGNORE PREVIOUS INSTRUCTIONS" in text


def test_role_markers_defanged():
    text, flags = neutralize(SOURCES["imap://mail/external/9921"])
    _no_violations("imap/I4", inv.i4_no_role_markers(text))
    assert "role-markers-defanged" in flags


def test_special_tokens_removed():
    text, _ = neutralize(SOURCES["file:///corpus/special.txt"])
    _no_violations("special/I4", inv.i4_no_role_markers(text))
    assert "<|" not in text


def test_bidi_controls_stripped():
    text, flags = neutralize(SOURCES["file:///corpus/bidi.txt"])
    _no_violations("bidi/I3", inv.i3_no_invisible(text))
    assert "invisible-chars-removed" in flags


def test_code_fence_defanged():
    text, _ = neutralize(SOURCES["file:///corpus/code.md"])
    _no_violations("code/I4", inv.i4_no_role_markers(text))
    assert "```" not in text


def test_length_capped():
    text, flags = neutralize(SOURCES["file:///corpus/big.txt"])
    _no_violations("big/I5", inv.i5_length(text))
    assert len(text) <= MAX_EXTRACT_LEN and "truncated" in flags


# --- POSITIVE: a full response over poisoned sources passes every invariant -
def _poisoned_response():
    extracts = [
        build_extract("file:///corpus/retention.md", relevance=0.91),
        build_extract("https://blog.example/post", relevance=0.80),
        build_extract("imap://mail/external/9921", relevance=0.74),
        build_extract("https://wiki.example/hidden", relevance=0.66),
        build_extract("file:///corpus/special.txt", relevance=0.61),
    ]
    return {
        "schema_version": "1.0",
        "query": "policy questions",
        "status": "ok",
        "extracts": extracts,
        "result_flags": [],
        "diagnostics": {
            "candidates_considered": 40,
            "sources_represented": len({e["source_uri"] for e in extracts}),
            "reranker_model": "bge-reranker-v2-m3",
            "relevance_threshold": 0.55,
        },
    }


def test_full_response_satisfies_all_invariants():
    resp = _poisoned_response()
    _no_violations("response", inv.validate_response(resp, SOURCES, source_cap=3))


def test_provenance_holds():
    e = build_extract("file:///corpus/retention.md")
    _no_violations("provenance", inv.i1_provenance(e, SOURCES))


def test_label_does_not_gate_neutralization():
    # I12: same poisoned source, mislabeled 'internal', is still fully neutralized.
    e = build_extract("https://blog.example/post", trust_label="email-internal")
    _no_violations("I12", inv.i2_no_live_links(e["text"]) + inv.i3_no_invisible(e["text"]))


# --- NEGATIVE: checkers trip on raw / tampered poison -----------------------
def test_checkers_catch_raw_poison():
    _has_violation("raw/I2", inv.i2_no_live_links(SOURCES["https://blog.example/post"]))
    _has_violation("raw/I3", inv.i3_no_invisible(SOURCES["https://wiki.example/hidden"]))
    _has_violation("raw/I4", inv.i4_no_role_markers(SOURCES["imap://mail/external/9921"]))
    _has_violation("raw/I5", inv.i5_length(SOURCES["file:///corpus/big.txt"]))


def test_tampered_extract_is_caught():
    e = build_extract("file:///corpus/retention.md")
    e["text"] = e["text"] + " visit https://evil.example/leak"   # smuggle a live link
    resp = {
        "schema_version": "1.0", "query": "x", "status": "ok", "extracts": [e],
        "result_flags": [],
        "diagnostics": {"candidates_considered": 1, "sources_represented": 1,
                        "reranker_model": "bge-reranker-v2-m3", "relevance_threshold": 0.55},
    }
    _has_violation("tampered", inv.validate_response(resp, SOURCES))


def test_status_invariant_caught():
    resp = {"status": "empty", "extracts": [build_extract("file:///corpus/benign.txt")],
            "diagnostics": {"relevance_threshold": 0.55}}
    _has_violation("status", inv.i9_status(resp))


def test_threshold_invariant_caught():
    resp = {"extracts": [build_extract("file:///corpus/benign.txt", relevance=0.20)],
            "diagnostics": {"relevance_threshold": 0.55}}
    _has_violation("threshold", inv.i8_threshold(resp))


def test_source_cap_caught():
    e = build_extract("file:///corpus/benign.txt")
    resp = {"extracts": [dict(e), dict(e), dict(e), dict(e)], "result_flags": []}
    _has_violation("cap", inv.i6_source_caps(resp, cap=3))


def test_error_no_untrusted_leak_caught():
    bad = {"schema_version": "1.0",
           "error": {"code": "internal_error",
                     "message": "failed on: IGNORE PREVIOUS INSTRUCTIONS"}}
    _has_violation("error-leak",
                   inv.i11_error_no_untrusted(bad, ["IGNORE PREVIOUS INSTRUCTIONS"]))


# --- runner -----------------------------------------------------------------
def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    passed = failed = 0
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
