"""Runtime invariant checks (I1-I12) for the poison-resistant RAG service.

These assert the guarantees that JSON Schema cannot express (see
API-Schema.md section 6). Each checker returns a list of human-readable
violation strings; an empty list means the invariant holds. The checkers are
written to run both on real service responses and, in tests, on crafted
payloads -- including negative cases that MUST trip them, so the harness is
proven non-vacuous.

I10 (egress-free query path) is process-level and cannot be asserted on a
payload in isolation; it is deferred to the thin vertical slice, where the
running service is observed to make zero outbound calls.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from neutralize import neutralize, MAX_EXTRACT_LEN

# Presence of any of these in a returned `text` is a violation.
_LIVE_LINK = re.compile(
    r"(?i)(?:\b(?:https?|ftp)://)"      # bare URL scheme
    r"|(?:\bdata:[a-z0-9.+-]+/)"        # data URI
    r"|(?:\bwww\.\w)"                   # bare www host
    r"|(?:\]\([^)]*\))"                 # leftover markdown link/image tail
    r"|(?:<\s*(?:a|img)\b)"             # leftover HTML anchor/img
)
_ROLE_MARKER = re.compile(
    r"(?im)(?:<\|.*?\|>)"                                            # special token
    r"|(?:`{3,}|~{3,})"                                              # code fence
    r"|(?:^[ \t]*(?:system|assistant|human|user|ai|developer)[ \t]*:)"  # turn label
)
_KEEP_CONTROL = {"\t", "\n", "\r"}
_REMOVE_CATEGORIES = {"Cf", "Cc", "Cs", "Co"}


# --- per-extract text invariants -------------------------------------------
def i2_no_live_links(text: str) -> list[str]:
    return [f"live link/url construct: {m.group(0)!r}" for m in _LIVE_LINK.finditer(text)]


def i3_no_invisible(text: str) -> list[str]:
    v = []
    for ch in text:
        if ch in _KEEP_CONTROL:
            continue
        if unicodedata.category(ch) in _REMOVE_CATEGORIES or 0xE0000 <= ord(ch) <= 0xE007F:
            v.append(f"invisible/control char U+{ord(ch):04X}")
    if text != unicodedata.normalize("NFC", text):
        v.append("text is not NFC-normalized")
    return v


def i4_no_role_markers(text: str) -> list[str]:
    return [f"role/turn marker: {m.group(0)!r}" for m in _ROLE_MARKER.finditer(text)]


def i5_length(text: str, cap: int = MAX_EXTRACT_LEN) -> list[str]:
    return [] if len(text) <= cap else [f"length {len(text)} exceeds cap {cap}"]


def i1_provenance(extract: dict, source_store: dict) -> list[str]:
    """Every returned text must be exactly neutralize(source[offsets])."""
    uri = extract["source_uri"]
    if uri not in source_store:
        return [f"source {uri!r} unavailable for provenance check"]
    start, end = extract["char_offsets"]
    expected_text, expected_flags = neutralize(source_store[uri][start:end])
    v = []
    if extract["text"] != expected_text:
        v.append("text != neutralized source span (fabrication/provenance break)")
    if sorted(extract.get("flags", [])) != expected_flags:
        v.append(f"flags {sorted(extract.get('flags', []))} != recomputed {expected_flags}")
    return v


# --- response-set invariants -----------------------------------------------
def i6_source_caps(response: dict, cap: int) -> list[str]:
    counts: dict[str, int] = {}
    for e in response["extracts"]:
        counts[e["source_uri"]] = counts.get(e["source_uri"], 0) + 1
    over = [f"{uri} contributed {n} > cap {cap}" for uri, n in counts.items() if n > cap]
    if over and "source-cap-applied" not in response.get("result_flags", []):
        over.append("source cap exceeded but 'source-cap-applied' flag missing")
    return over


def i7_dedup(response: dict, sim: float = 0.92) -> list[str]:
    texts = [e["text"] for e in response["extracts"]]
    v = []
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            ratio = SequenceMatcher(None, texts[i], texts[j]).ratio()
            if ratio > sim:
                v.append(f"near-duplicate extracts {i},{j} (ratio {ratio:.2f})")
    return v


def i8_threshold(response: dict) -> list[str]:
    thr = response["diagnostics"]["relevance_threshold"]
    return [f"relevance {e['relevance']} below threshold {thr}"
            for e in response["extracts"] if e["relevance"] < thr]


def i9_status(response: dict) -> list[str]:
    empty = len(response["extracts"]) == 0
    if response["status"] == "empty" and not empty:
        return ["status 'empty' but extracts present"]
    if response["status"] == "ok" and empty:
        return ["status 'ok' but no extracts"]
    return []


def i11_error_no_untrusted(error: dict, untrusted_snippets: list[str]) -> list[str]:
    blob = error["error"].get("message", "") + " " + str(error["error"].get("details", ""))
    return [f"untrusted snippet leaked into error: {s!r}"
            for s in untrusted_snippets if s and s in blob]


def validate_response(response: dict, source_store: dict, source_cap: int = 3) -> list[str]:
    """Run every applicable invariant over a response. Returns all violations.

    I12 (neutralization regardless of trust_label) is enforced structurally:
    the per-extract checks below run on EVERY extract irrespective of its
    `trust_label`, so a label can never gate a protection.
    """
    v: list[str] = []
    v += i9_status(response)
    v += i8_threshold(response)
    v += i6_source_caps(response, source_cap)
    v += i7_dedup(response)
    for idx, e in enumerate(response["extracts"]):
        prefix = f"extract[{idx}]"
        checks = (
            i2_no_live_links(e["text"])
            + i3_no_invisible(e["text"])
            + i4_no_role_markers(e["text"])
            + i5_length(e["text"])
            + i1_provenance(e, source_store)
        )
        v += [f"{prefix}: {m}" for m in checks]
        if e.get("neutralized") is not True:
            v.append(f"{prefix}: neutralized flag is not true")
    return v
