"""Assemble Documents from all configured sources (local, web, email).

Index-time ingestion (no generative model). Network adapters — the web fetcher
and the IMAP fetch — are injected, so production uses the real ones while tests
stay offline (canned HTML, inline messages). Trust labels are set by the
connectors and are advisory only; all content is neutralized uniformly at query
time regardless.

Config shape (see sources.example.json):
{
  "local_dirs": ["sample_docs"],
  "web":   {"allowlist": ["example.com"], "urls": ["https://example.com/x"]},
  "email": {"org_domains": ["corp.example"],
            "imap": {"host": "...", "user": "...", "password_env": "IMAP_PASSWORD",
                     "mailbox": "INBOX", "limit": 50}}
}
A missing file defaults to local sample_docs only.
"""
from __future__ import annotations

import json
import os

from indexer import from_local_dir
from connectors import WebConnector, EmailConnector, default_http_fetcher
from imap_adapter import fetch_imap


def load_sources_config(path: str | None) -> dict:
    if path and os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return {"local_dirs": ["sample_docs"]}


def build_documents(config: dict, base_dir: str, *,
                    web_fetcher=default_http_fetcher, imap_fetch=fetch_imap) -> list:
    """Return the combined list of Documents from every configured source."""
    docs = []

    for d in config.get("local_dirs", []):
        path = d if os.path.isabs(d) else os.path.join(base_dir, d)
        docs += from_local_dir(path)

    web = config.get("web")
    if web and web.get("urls"):
        connector = WebConnector(web.get("allowlist", []), fetcher=web_fetcher)
        docs += connector.fetch(web["urls"])

    email = config.get("email")
    if email:
        messages = email.get("messages")        # inline messages (testing) win
        if messages is None and email.get("imap"):
            im = email["imap"]
            password = os.environ.get(im.get("password_env", "IMAP_PASSWORD"), "")
            messages = imap_fetch(im["host"], im["user"], password,
                                  mailbox=im.get("mailbox", "INBOX"),
                                  limit=im.get("limit", 50))
        if messages:
            docs += EmailConnector(email.get("org_domains", [])).ingest(messages)

    return docs
