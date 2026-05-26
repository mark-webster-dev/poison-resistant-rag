"""Real IMAP adapter -> message dicts for EmailConnector.

`parse_rfc822()` is pure and unit-tested offline (it turns a raw RFC822
message into the dict shape EmailConnector expects). `fetch_imap()` is a thin
real `imaplib` wrapper that runs against your mail server (not exercised in
the sandbox). The adapter relies on the receiving server's Authentication-
Results header for SPF/DKIM/DMARC verdicts; it does not do DNS checks itself.
"""
from __future__ import annotations

import email
from email import policy


def parse_rfc822(raw: bytes) -> dict:
    """Turn a raw RFC822 message into {from, authentication_results, body, uri}."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    auth = " ; ".join(msg.get_all("Authentication-Results", []))

    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                body = part.get_content()
                break
    elif msg.get_content_type() == "text/plain":
        body = msg.get_content()
    if not isinstance(body, str):
        body = str(body)

    msg_id = (msg.get("Message-ID") or "unknown").strip("<>").strip()
    return {
        "from": str(msg.get("From", "")),
        "authentication_results": auth,
        "body": body,
        "uri": f"imap://{msg_id}",
    }


def fetch_imap(host: str, user: str, password: str, mailbox: str = "INBOX",
               limit: int = 50, port: int = 993) -> list[dict]:
    """Fetch the most recent `limit` messages and parse them. Real network;
    runs on your machine, not in the sandbox."""
    import imaplib

    messages: list[dict] = []
    conn = imaplib.IMAP4_SSL(host, port)
    try:
        conn.login(user, password)
        conn.select(mailbox)
        typ, data = conn.search(None, "ALL")
        if typ == "OK":
            for num in data[0].split()[-limit:]:
                typ, fetched = conn.fetch(num, "(RFC822)")
                if typ == "OK" and fetched and fetched[0]:
                    messages.append(parse_rfc822(fetched[0][1]))
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
    return messages
