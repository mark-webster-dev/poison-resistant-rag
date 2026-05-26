"""Index-time ingestion for the slice (no generative model).

Connectors (local, web, email) each produce `Document`s carrying the source
text plus its advisory `trust_label` and any source-level `flags`. The indexer
splits each document into sentences while tracking char offsets into the
ORIGINAL text (so provenance / invariant I1 stays exact), embeds each sentence
with the injected scorer, and holds the result in an in-memory index (a
stand-in for Chroma; swapping in Chroma means replacing `Index` only).

Trust labels are advisory metadata only (decision 9): they ride along on each
record but never gate a protection. Neutralization downstream is identical
regardless of label.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

# Sentence-ish segmentation that preserves offsets. A terminator only counts
# when followed by whitespace or end-of-text, so '?' and '.' inside URLs
# (e.g. leak?d=SECRET) do NOT fragment a sentence. Newline runs also split.
_SENT = re.compile(r".+?(?:[.!?]+(?=\s|$)|\n+|$)", re.S)


def sentence_spans(text: str):
    """Yield (start, end) offsets of each non-empty sentence in `text`."""
    for m in _SENT.finditer(text):
        if text[m.start():m.end()].strip():
            yield m.start(), m.end()


def label_for(uri: str) -> str:
    """Advisory trust label inferred from a URI scheme. Used by the local
    connector; web/email connectors set the label explicitly (email's depends
    on authentication results, not the URI)."""
    if uri.startswith(("http://", "https://")):
        return "web-untrusted"
    if uri.startswith(("imap://", "mailto:")):
        return "email-external"
    return "local-doc"


@dataclass
class Document:
    """A unit of ingested source text plus its advisory provenance metadata."""
    uri: str
    text: str
    trust_label: str
    flags: list = field(default_factory=list)   # source-level advisory flags


@dataclass
class Record:
    uri: str
    start: int
    end: int
    text: str            # original (pre-neutralization) source span
    vec: object          # embedding (Counter for fallback, ndarray for bge)
    trust_label: str
    source_flags: list = field(default_factory=list)


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass
class Index:
    """In-memory vector index (stand-in for Chroma). Embeddings are
    L2-normalized, so a dot product ranks by cosine similarity."""
    records: list = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.records)

    def retrieve(self, qvec, n: int) -> list:
        """Return the top-n records most similar to the query vector."""
        ranked = sorted(self.records, key=lambda r: _dot(qvec, r.vec), reverse=True)
        return ranked[:n]


def from_local_dir(path: str) -> list[Document]:
    """Local-doc connector: read .txt/.md files under `path`."""
    docs: list[Document] = []
    for root, _, files in os.walk(path):
        for fn in sorted(files):
            if fn.endswith((".txt", ".md")):
                fp = os.path.abspath(os.path.join(root, fn))
                with open(fp, encoding="utf-8") as fh:
                    docs.append(Document(f"file://{fp}", fh.read(), "local-doc"))
    return docs


def build_index(documents: list[Document], scorer) -> Index:
    """Embed every sentence of every document into an in-memory index."""
    spans = []  # (document, start, end, segment)
    for doc in documents:
        for start, end in sentence_spans(doc.text):
            spans.append((doc, start, end, doc.text[start:end]))
    vecs = scorer.embed([seg for *_, seg in spans]) if spans else []
    idx = Index()
    for (doc, start, end, seg), vec in zip(spans, vecs):
        idx.records.append(
            Record(doc.uri, start, end, seg, vec, doc.trust_label, list(doc.flags))
        )
    return idx


def source_store(documents: list[Document]) -> dict[str, str]:
    """Map {uri: text} for provenance checks (invariant I1)."""
    return {doc.uri: doc.text for doc in documents}
