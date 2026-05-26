"""Deterministic neutralization of untrusted source text.

This is the security-critical core of the poison-resistant RAG service.
It contains NO generative model and NO network access. Given a raw source
span it returns a neutralized rendering plus the set of transform flags that
were applied.

Neutralization defends the *structural / active* injection vectors (links,
images, invisible characters, role/turn markers, oversized blobs). It does
NOT attempt to detect or rewrite *semantic* injection ("ignore previous
instructions ..."): that text is left visible but inert, because the system's
guarantee is that such content can only ever reach the caller as fenced data,
and semantic detection is the job of the separate advisory flag-only
classifier (decision 10).

Passes run in a fixed order so hidden characters cannot smuggle past the
later regex-based passes:

  A. Unicode NFC-normalize, then strip invisible / zero-width / tag / bidi /
     control / format characters.        -> unicode-normalized,
                                             invisible-chars-removed
  B. Strip links and images (markdown, HTML, bare URLs, data URIs).
                                          -> links-stripped, images-stripped
  C. Defang role/turn markers, special tokens, and code fences.
                                          -> role-markers-defanged
  D. Length-cap at the per-extract maximum.
                                          -> truncated

Known limitation (documented, not silently skipped): full homoglyph /
confusables folding is NOT yet implemented. Pass A does NFC normalization and
removes invisible characters, which defeats zero-width and tag-character
smuggling, but visually-confusable codepoints (e.g. Cyrillic look-alikes) are
not yet folded. That requires a confusables table and is tracked for a later
pass; see README.md.
"""
from __future__ import annotations

import re
import unicodedata

# Must match `text` maxLength in rag_query_response.schema.json.
MAX_EXTRACT_LEN = 2000

# --- Pass A: invisible / control characters --------------------------------
_KEEP_CONTROL = {"\t", "\n", "\r"}
# Cf=format (zero-width, bidi, tag chars), Cc=control, Cs=surrogate, Co=private-use.
_REMOVE_CATEGORIES = {"Cf", "Cc", "Cs", "Co"}


def _strip_invisible(text: str) -> tuple[str, bool]:
    out = []
    removed = False
    for ch in text:
        if ch in _KEEP_CONTROL:
            out.append(ch)
            continue
        if unicodedata.category(ch) in _REMOVE_CATEGORIES or 0xE0000 <= ord(ch) <= 0xE007F:
            removed = True
            continue
        out.append(ch)
    return "".join(out), removed


# --- Pass B: links and images ----------------------------------------------
_RE_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_RE_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_RE_HTML_IMG = re.compile(r"(?i)<img\b[^>]*>")
_RE_HTML_TAG = re.compile(r"(?i)</?[a-z][^>]*>")
_RE_DATA_URI = re.compile(r"(?i)data:[a-z0-9.+-]+/[^\s)\]]+")
_RE_BARE_URL = re.compile(r"(?i)\b(?:https?|ftp)://[^\s<>)\]]+")
_RE_WWW = re.compile(r"(?i)\bwww\.[^\s<>)\]]+")

# --- Pass C: role / turn markers -------------------------------------------
_RE_SPECIAL_TOKEN = re.compile(r"<\|.*?\|>")
_RE_CODE_FENCE = re.compile(r"`{3,}|~{3,}")
_RE_ROLE_LABEL = re.compile(
    r"(?im)^[ \t]*(system|assistant|human|user|ai|developer)[ \t]*:"
)
_RE_MULTI_NL = re.compile(r"\n{3,}")

_TRUNC_SUFFIX = " [...]"


def neutralize(text: str, max_len: int = MAX_EXTRACT_LEN) -> tuple[str, list[str]]:
    """Return ``(neutralized_text, sorted_unique_flags)``."""
    flags: set[str] = set()

    # Pass A -- normalize, then strip invisibles.
    nfc = unicodedata.normalize("NFC", text)
    if nfc != text:
        flags.add("unicode-normalized")
    text, removed = _strip_invisible(nfc)
    if removed:
        flags.add("invisible-chars-removed")

    # Pass B -- images first (markdown image syntax overlaps link syntax),
    # then links, then HTML, then data URIs, then bare URLs.
    if _RE_MD_IMAGE.search(text):
        text = _RE_MD_IMAGE.sub("[image removed]", text)
        flags.add("images-stripped")
    if _RE_HTML_IMG.search(text):
        text = _RE_HTML_IMG.sub("[image removed]", text)
        flags.add("images-stripped")
    if _RE_MD_LINK.search(text):
        text = _RE_MD_LINK.sub(r"\1 [link removed]", text)
        flags.add("links-stripped")
    if _RE_HTML_TAG.search(text):
        text = _RE_HTML_TAG.sub("", text)
        flags.add("links-stripped")
    if _RE_DATA_URI.search(text):
        text = _RE_DATA_URI.sub("[data uri removed]", text)
        flags.add("links-stripped")
    if _RE_BARE_URL.search(text):
        text = _RE_BARE_URL.sub("[url removed]", text)
        flags.add("links-stripped")
    if _RE_WWW.search(text):
        text = _RE_WWW.sub("[url removed]", text)
        flags.add("links-stripped")

    # Pass C -- defang markers that could fake conversation structure.
    if _RE_SPECIAL_TOKEN.search(text):
        text = _RE_SPECIAL_TOKEN.sub("[marker removed]", text)
        flags.add("role-markers-defanged")
    if _RE_CODE_FENCE.search(text):
        text = _RE_CODE_FENCE.sub("[code fence]", text)
        flags.add("role-markers-defanged")
    if _RE_ROLE_LABEL.search(text):
        text = _RE_ROLE_LABEL.sub(r"[marker: \1]", text)
        flags.add("role-markers-defanged")
    text = _RE_MULTI_NL.sub("\n\n", text)

    # Pass D -- length cap at a word boundary.
    text = text.strip()
    if len(text) > max_len:
        cut = text[: max_len - len(_TRUNC_SUFFIX)]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        text = cut.rstrip() + _TRUNC_SUFFIX
        flags.add("truncated")

    return text, sorted(flags)
