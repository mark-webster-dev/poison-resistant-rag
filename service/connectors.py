"""Web and email/messages connectors (Layer 0 ingestion).

Trust labels produced here are advisory metadata only (decision 9): they ride
along with each Document but NEVER disable a protection. All ingested content
is neutralized uniformly downstream regardless of label.

Network egress is confined to the web fetcher, which is (a) gated by a domain
allowlist and (b) injected, so production uses a real HTTP fetcher while tests
inject an offline fetcher (no network is touched).
"""
from __future__ import annotations

import html as _html
import re
from urllib.parse import urlparse

from indexer import Document

# ===========================================================================
# Web connector
# ===========================================================================
_RE_SCRIPT_STYLE = re.compile(r"(?is)<(script|style)\b.*?</\1>")
_RE_A = re.compile(r'(?is)<a\b[^>]*?href=["\']?([^"\'>\s]+)[^>]*>(.*?)</a>')
_RE_IMG = re.compile(r'(?is)<img\b[^>]*?src=["\']?([^"\'>\s]+)[^>]*>')
_RE_ANY_TAG = re.compile(r"(?s)<[^>]+>")
_RE_WS = re.compile(r"[ \t\f\v]+")


def html_to_text(html_doc: str) -> str:
    """Extract readable text. Link/image URLs are kept inline (as bare text)
    so the downstream neutralizer still has them to strip — defense in depth,
    and it keeps provenance honest about what the page contained."""
    s = _RE_SCRIPT_STYLE.sub(" ", html_doc)
    s = _RE_A.sub(lambda m: f"{m.group(2)} {m.group(1)}", s)
    s = _RE_IMG.sub(lambda m: f"{m.group(1)}", s)
    s = _RE_ANY_TAG.sub(" ", s)
    s = _html.unescape(s)
    s = _RE_WS.sub(" ", s)
    return s.strip()


def _domain(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _allowed(domain: str, allowlist: list[str]) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in allowlist)


def default_http_fetcher(url: str, timeout: int = 10) -> str:
    """Real fetcher for production (the Mac). NOT used by tests, which inject
    an offline fetcher. This is the ONLY component that touches the network."""
    from urllib.request import Request, urlopen

    req = Request(url, headers={"User-Agent": "poison-rag/0.1"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 (allowlisted upstream)
        return resp.read().decode("utf-8", "replace")


class WebConnector:
    """Fetches allowlisted web pages and returns web-untrusted Documents.
    A non-allowlisted URL is never handed to the fetcher, so no egress is
    even attempted to a disallowed host."""

    def __init__(self, allowlist: list[str], fetcher=default_http_fetcher):
        self.allowlist = [d.lower() for d in allowlist]
        self.fetcher = fetcher
        self.rejected: list[str] = []

    def fetch(self, urls: list[str]) -> list[Document]:
        docs: list[Document] = []
        self.rejected = []
        for url in urls:
            if not _allowed(_domain(url), self.allowlist):
                self.rejected.append(url)      # fetcher is NOT called -> no egress
                continue
            text = html_to_text(self.fetcher(url))
            docs.append(Document(url, text, "web-untrusted"))
        return docs


# ===========================================================================
# Email / messages connector
# ===========================================================================
_RE_AUTH_FIELD = re.compile(r"(?i)\b(spf|dkim|dmarc)\s*=\s*(\w+)")
_RE_EMAIL_DOMAIN = re.compile(r"[\w.+-]+@([A-Za-z0-9.-]+)")
_RE_QUOTED = re.compile(
    r"(?im)^\s*(?:>"                          # quoted line
    r"|On .+ wrote:"                           # reply attribution
    r"|-{2,}\s*Original Message"               # Outlook forward
    r"|Begin forwarded message:)"             # Apple Mail forward
)


def parse_authentication_results(header: str) -> dict:
    """Parse the receiving server's Authentication-Results header into
    {spf, dkim, dmarc} verdicts. Defaults to 'none' when absent."""
    res = {"spf": "none", "dkim": "none", "dmarc": "none"}
    for m in _RE_AUTH_FIELD.finditer(header or ""):
        res[m.group(1).lower()] = m.group(2).lower()
    return res


def sender_domain(from_header: str) -> str:
    m = _RE_EMAIL_DOMAIN.search(from_header or "")
    return m.group(1).lower() if m else ""


def has_quoted_content(body: str) -> bool:
    return bool(_RE_QUOTED.search(body or ""))


class EmailConnector:
    """Labels each message internal/external from the receiving server's
    Authentication-Results plus an org-domain allowlist.

    A message is labeled 'email-internal' ONLY when its sender domain is on the
    org allowlist AND SPF, DKIM and DMARC all pass; otherwise 'email-external'.
    The connector trusts the MTA's verdicts (recorded in Authentication-Results)
    and does not itself perform DNS-level SPF/DKIM checks. The label is advisory
    only — neutralization is identical for internal and external messages.

    Each message is a dict: {from, body, uri?/id?, and either
    authentication_results (header string) or auth ({spf,dkim,dmarc} dict)}.
    """

    def __init__(self, org_domains: list[str]):
        self.org_domains = [d.lower() for d in org_domains]

    def _label(self, domain: str, auth: dict) -> str:
        aligned = (
            domain in self.org_domains
            and auth.get("spf") == "pass"
            and auth.get("dkim") == "pass"
            and auth.get("dmarc") == "pass"
        )
        return "email-internal" if aligned else "email-external"

    def ingest(self, messages: list[dict]) -> list[Document]:
        docs: list[Document] = []
        for msg in messages:
            auth = msg["auth"] if isinstance(msg.get("auth"), dict) else \
                parse_authentication_results(msg.get("authentication_results", ""))
            label = self._label(sender_domain(msg.get("from", "")), auth)
            flags = ["quoted-content"] if has_quoted_content(msg.get("body", "")) else []
            uri = msg.get("uri") or f"imap://{msg.get('id', 'unknown')}"
            docs.append(Document(uri, msg.get("body", ""), label, flags))
        return docs
