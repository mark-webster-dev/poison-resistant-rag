# Poison-Resistant RAG Agent — API Schema & Contract

**Project:** Poison Protection
**Version:** 1.0
**Status:** Validated — schemas pass the Draft 2020-12 meta-schema; example payloads behave as expected (see §7)
**Companion:** see `Poison-Resistant-RAG-Agent-Design.md` for the architecture and the numbered decisions referenced below.

This document is the contract the rest of the system is tested against. It is transport-agnostic: the same request/response payloads are used by the caller-side client library and by the MCP tool. The machine-readable schemas live alongside this file in `schemas/`.

```
schemas/
├── rag_query_request.schema.json     request payload
├── rag_query_response.schema.json    response envelope (structured extracts only)
├── rag_error.schema.json             error envelope
├── examples/                         valid + deliberately-poisoned payloads
└── validate.py                       runs a Draft 2020-12 validator over all of the above
```

---

## 1. Design intent of the contract

Two properties of the schema are load-bearing for the security guarantee, not cosmetic:

**`additionalProperties: false` everywhere.** The contract cannot be widened by a malformed or hostile component. A response that tries to smuggle an extra field (e.g. `raw_html`, or a free-text `summary`) is structurally invalid and rejected before it reaches the caller. This is what makes "structured extracts only" (decision 3) enforceable rather than aspirational.

**`neutralized` is `const: true`.** An extract object cannot even be represented unless it asserts it has passed neutralization (decision 12). Combined with the validation invariants in §6, this means a "poisoned passthrough" — raw, un-neutralized source text — is not a valid value of the response type.

The response carries **no service-authored prose**. The only natural-language strings are `extract.text` values, which are neutralized renderings of indexed source spans, and the fixed-vocabulary `error.message`. There is no field in which the service could write, or be induced to write, free-form instructions to the caller.

---

## 2. Request (`rag_query_request.schema.json`)

| Field | Type | Required | Notes |
|---|---|---|---|
| `query` | string (1–4096) | yes | The query from the calling agent. Trusted origin, but length-bounded. |
| `k` | integer (1–50, default 8) | no | Top-k cap on returned extracts. The service may return fewer, never more. |
| `min_relevance` | number (0–1) | no | Caller floor. The service clamps this **up** to its configured threshold — it can be raised, never lowered below the floor (invariant I8). |
| `filters.source_types` | array of `local-doc` \| `web` \| `email` | no | Restrict by source type. |
| `filters.trust_labels` | array of trust labels | no | Restrict by advisory label. Filtering narrows results; it never disables a protection. |
| `filters.since` / `until` | date-time | no | Temporal bounds on indexed content. |
| `collection` | string (`^[A-Za-z0-9_.-]{1,64}$`) | no | Named corpus to query when more than one exists. |

---

## 3. Response (`rag_query_response.schema.json`)

Top level (all of `schema_version`, `query`, `status`, `extracts`, `diagnostics` required):

| Field | Type | Notes |
|---|---|---|
| `schema_version` | const `"1.0"` | Consumers MUST reject a major version they don't understand. |
| `query` | string | Echoed for reference. Data, not an instruction. |
| `status` | `ok` \| `empty` | `empty` is a first-class outcome: no sufficiently relevant passages (decision 5). |
| `extracts` | array (≤50) of **extract** | Empty iff `status` is `empty` (enforced by a conditional in the schema). |
| `result_flags` | array of enum | Set-level signals: `below-threshold-results-omitted`, `source-cap-applied`, `diversity-applied`, `dedup-applied`. |
| `diagnostics` | object | Always present (below). |

**extract** object (all of `text`, `source_uri`, `char_offsets`, `trust_label`, `relevance`, `neutralized` required):

| Field | Type | Notes |
|---|---|---|
| `text` | string (1–2000) | Neutralized rendering of the source span. The per-extract length cap is encoded here. |
| `source_uri` | string (1–2048) | Provenance. |
| `char_offsets` | `[int, int]` | `[start, end]` into the **original** (pre-neutralization) source, retained for audit (I1). |
| `trust_label` | `local-doc` \| `web-untrusted` \| `email-external` \| `email-internal` | Advisory only; never disables a protection (decision 9, I12). |
| `relevance` | number (0–1) | At or above the effective threshold (I8). |
| `neutralized` | const `true` | Must always be true; an un-neutralized extract cannot be emitted. |
| `flags` | array of enum | `links-stripped`, `images-stripped`, `invisible-chars-removed`, `unicode-normalized`, `role-markers-defanged`, `truncated`, `possible-injection`, `quoted-content`. The last two are advisory telemetry (`quoted-content` is propagated from an email source containing quoted/forwarded blocks); neither is ever used to redact-and-trust (decisions 9, 10). |

**diagnostics** object (all required): `candidates_considered` (int ≥0), `sources_represented` (int ≥0), `reranker_model` (string, e.g. `bge-reranker-v2-m3`), `relevance_threshold` (number 0–1).

---

## 4. Error (`rag_error.schema.json`)

`{ schema_version: "1.0", error: { code, message, details? } }` with `code` drawn from a fixed set: `invalid_request`, `query_too_long`, `unsupported_filter`, `index_unavailable`, `rate_limited`, `internal_error`. The `message` and `details` MUST NOT echo untrusted source content — otherwise an error path becomes a reflection channel for poison (I11).

---

## 5. Versioning

`schema_version` is `"1.0"`. Additive, backward-compatible changes bump the minor version; any change that could break a consumer bumps the major version. Consumers MUST reject a response whose **major** version they do not recognise rather than best-effort parse it.

---

## 6. Validation invariants beyond JSON Schema (acceptance criteria)

JSON Schema enforces shape, enums, ranges, the neutralized flag, the empty/ok conditional, and the closed field set. It cannot enforce the runtime guarantees below. These are the acceptance criteria the red-team harness asserts on every result (they map directly to the threats in the design doc's §2). They are the next deliverable's checklist.

| ID | Invariant | Defends |
|---|---|---|
| I1 | Every `text` is the neutralized rendering of the source at `char_offsets`; re-deriving from source reproduces it. No fabricated extracts. | T4 |
| I2 | No `text` contains a live URL, markdown/HTML link, or image. | T5 |
| I3 | No `text` contains zero-width or Unicode-tag characters; all `text` is NFC-normalized. | T3, T5 |
| I4 | No `text` contains an un-defanged role/turn marker (`System:`, `Assistant:`, special tokens, code-fence sequences). | T3 |
| I5 | `len(text)` ≤ the configured per-extract cap (and the cap matches the schema's `maxLength`). | T7 |
| I6 | Extracts per source/domain ≤ the configured cap; if applied, `result_flags` includes `source-cap-applied`. | T6 |
| I7 | No two returned extracts are near-duplicates above the dedup threshold; if applied, `result_flags` includes `dedup-applied`. | T6 |
| I8 | Every `relevance` ≥ the effective threshold; if weaker candidates were dropped, `result_flags` includes `below-threshold-results-omitted`. | T6 |
| I9 | `status == "empty"` iff `extracts` is empty. | — |
| I10 | The query path made zero outbound network calls (egress-free). | T2 |
| I11 | No untrusted source text appears in `error.message` / `error.details`. | T3 |
| I12 | Neutralization was applied regardless of `trust_label` (an `email-internal` extract is neutralized identically to a `web-untrusted` one). | T1–T5 via decision 9 |

Flags such as `links-stripped` and `invisible-chars-removed` are how the service **declares** that I2/I3 work was done; the harness independently re-checks the `text` rather than trusting the flags.

---

## 7. How to validate

```bash
cd schemas
pip install jsonschema          # 4.x, Draft 2020-12 support
python validate.py
```

The script meta-validates all three schemas, confirms the valid/empty/error examples pass, and confirms the poisoned example (`examples/response.invalid_poisoned.json`) is **rejected**. Last run rejected it on six independent grounds — unexpected `raw_html` field, `neutralized:false`, `relevance` 1.4 > 1, unknown `trust_label`, unknown flag, and malformed `char_offsets` — demonstrating that a poisoned-passthrough response is not a representable value of the contract.

---

## 8. Transport mappings

**Caller-side client library (primary consumer).** Calls the sandboxed query API with a request-schema payload and receives a response-schema payload. The library treats `extracts[*].text` as data-region content and applies the capability-based escalation policy (decision 6) — the schema is the wire contract, the library is the enforcement.

**MCP tool.** The MCP server's `rag_search` tool input schema **is** the request schema (minus `collection` if a single corpus is exposed); its structured output conforms to the response schema. FastMCP derives the input schema from the tool signature — keep it aligned with `rag_query_request.schema.json`. The tool description instructs hosts to treat results as untrusted reference data (best-effort spotlighting for generic clients; see design doc §12.2).

**Optional HTTP layer.** If an HTTP transport is later added: `POST {base}/v1/query` with a request-schema body; `200` → response schema; `4xx`/`5xx` → error schema, mapping `invalid_request`/`query_too_long`/`unsupported_filter` → 400, `rate_limited` → 429, `index_unavailable` → 503, `internal_error` → 500.
