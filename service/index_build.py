"""Build / refresh the persistent Chroma index from all configured sources.

This is the index-time job (run it on a schedule; the MCP server then just
loads the result). It reads sources from RAG_SOURCES (default ./sources.json),
ingests local docs + allowlisted web pages + email, and writes the index to
RAG_INDEX_DIR (default ./chroma_store).

Run (bge venv active):  python3 index_build.py
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))

from scorer import get_scorer
from ingest import load_sources_config, build_documents
from chroma_index import build_chroma_index

INDEX_DIR = os.environ.get("RAG_INDEX_DIR", os.path.join(HERE, "chroma_store"))
CONFIG_PATH = os.environ.get("RAG_SOURCES", os.path.join(HERE, "sources.json"))


def main() -> None:
    scorer = get_scorer()
    config = load_sources_config(CONFIG_PATH)
    docs = build_documents(config, HERE)
    by_label: dict[str, int] = {}
    for d in docs:
        by_label[d.trust_label] = by_label.get(d.trust_label, 0) + 1
    index = build_chroma_index(docs, scorer, INDEX_DIR)
    print(f"indexed {len(docs)} documents -> {len(index)} records at {INDEX_DIR}")
    print(f"by trust label: {by_label}")


if __name__ == "__main__":
    main()
