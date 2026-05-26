"""Chroma-backed vector index — the production store from the design.

It implements the same `retrieve(qvec, n) -> list[Record]` interface as the
in-memory `Index`, so the query service is agnostic to which one it talks to.
Embeddings are stored with cosine space; provenance (uri, offsets), the
advisory trust label, and source-level flags travel as Chroma metadata.
"""
from __future__ import annotations

from indexer import Record, sentence_spans


def _as_list(vec) -> list[float]:
    return [float(x) for x in vec]


class ChromaIndex:
    def __init__(self, collection):
        self._col = collection
        self._count = collection.count()

    def __len__(self) -> int:
        return self._count

    def retrieve(self, qvec, n: int) -> list[Record]:
        if self._count == 0:
            return []
        res = self._col.query(
            query_embeddings=[_as_list(qvec)],
            n_results=min(n, self._count),
            include=["metadatas", "documents"],
        )
        metas, docs = res["metadatas"][0], res["documents"][0]
        out = []
        for md, text in zip(metas, docs):
            flags = md.get("source_flags", "")
            out.append(Record(
                uri=md["uri"], start=int(md["start"]), end=int(md["end"]),
                text=text, vec=None, trust_label=md["trust_label"],
                source_flags=flags.split(",") if flags else [],
            ))
        return out


def load_chroma_index(persist_dir: str, collection_name: str = "rag") -> ChromaIndex:
    """Open an existing persistent collection (built by a prior indexing run).
    Returns a ChromaIndex; its length is 0 if the collection is empty/new."""
    import chromadb

    client = chromadb.PersistentClient(path=persist_dir)
    col = client.get_or_create_collection(collection_name, metadata={"hnsw:space": "cosine"})
    return ChromaIndex(col)


def build_chroma_index(documents, scorer, persist_dir: str, collection_name: str = "rag"):
    import chromadb

    client = chromadb.PersistentClient(path=persist_dir)
    try:
        client.delete_collection(collection_name)
    except Exception:  # noqa: BLE001 - fresh start if it didn't exist
        pass
    col = client.create_collection(collection_name, metadata={"hnsw:space": "cosine"})

    spans = []  # (document, start, end, segment)
    for doc in documents:
        for start, end in sentence_spans(doc.text):
            spans.append((doc, start, end, doc.text[start:end]))

    if spans:
        vecs = scorer.embed([seg for *_, seg in spans])
        col.add(
            ids=[str(i) for i in range(len(spans))],
            embeddings=[_as_list(v) for v in vecs],
            documents=[seg for *_, seg in spans],
            metadatas=[
                {"uri": d.uri, "start": s, "end": e,
                 "trust_label": d.trust_label, "source_flags": ",".join(d.flags)}
                for (d, s, e, _) in spans
            ],
        )
    return ChromaIndex(col)
