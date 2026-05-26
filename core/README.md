# Security core — neutralization + invariants

The deterministic, security-critical heart of the poison-resistant RAG service. No generative model, no network, **standard library only**. This is built first (and test-first) because it is where poison would actually leak if anything does.

## Files

- `neutralize.py` — the four neutralization passes: NFC + invisible/zero-width/tag/bidi/control strip → link/image/data-URI strip → role-marker/special-token/code-fence defang → length cap. Returns `(text, flags)`.
- `invariants.py` — the runtime invariant checks I1–I12 from `../API-Schema.md` §6 (provenance, no live links, no invisible chars, no role markers, length, source caps, dedup, threshold, status, error no-leak, label-agnostic neutralization).
- `poisoned_corpus.py` — a small corpus carrying real attacks (link/image exfil, zero-width + Unicode-tag smuggling, bidi override, role markers, special tokens, code fence, oversized blob).
- `test_core.py` — zero-dependency harness.

## Run

```bash
cd core
python3 test_core.py        # exit 0 = all green
```

The suite proves **both directions**: neutralized output and well-formed responses satisfy the invariants, **and** the checkers actually trip on raw/tampered poison (so the suite is not vacuously passing). Last run: 16/16 green.

## Scope and known limitations (deliberate, not silent)

- **Homoglyph / confusables folding is not yet implemented.** Pass A does NFC normalization and removes invisible characters — defeating zero-width and Unicode-tag smuggling — but visually-confusable codepoints (e.g. Cyrillic look-alikes) are not yet folded. That needs a confusables table and is a follow-up pass.
- **I10 (egress-free query path) is not testable here.** It is process-level and is asserted at the thin vertical slice, where the running service is observed making zero outbound calls.
- **Semantic injection is intentionally left visible.** Neutralization removes *structural/active* vectors only. Text like "ignore previous instructions" is preserved as inert, fenced data; flagging it is the separate advisory classifier's job and is never used to redact-and-trust.
