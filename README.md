# Poison-Resistant RAG

A retrieval-augmented-generation service that other agents can call, designed so that prompt injection ("poison") hidden in the source material can never *affect* the calling agent. It reads untrusted content — web pages, local documents, email/messages — and returns only verified, neutralized, attributed extracts.

## The guarantee (stated honestly)

No system that puts untrusted text into a generative model can be made literally 100% immune to prompt injection through prompting alone. So this design doesn't rely on prompting. Instead:

- **The service has no instruction-following surface.** Selection is done by a non-generative cross-encoder reranker, not a generative LLM — there is nothing in the service that can be "told what to do" by injected text.
- **Nothing returned can act as an instruction.** Output is structured extracts only (no service-authored prose); every passage is neutralized (links/images/invisible-chars/role-markers stripped) and fenced as untrusted data with provenance.
- **The caller is the other half of the boundary.** A client library enforces the *lethal trifecta* gate: when a caller holds private data **and** an exfiltration-capable tool at once, raw untrusted text is withheld (citations-only, or a tool-less quarantined reader's verdict).

The defensible promise: *the service cannot be subverted by injected instructions, and nothing it returns can change what the calling agent does; the worst an attacker achieves is influencing which genuine, clearly-labelled source passages come back as inert data.* See `Poison-Resistant-RAG-Agent-Design.md` (§9) for the full threat model and the honest limits.

## How it works

```
Calling agent ──> client library (lethal-trifecta gate) ──┐ trust boundary
                                                          ▼
   RAG service (sandboxed):  retrieve ─> rerank (non-generative)
                             ─> validate + neutralize + cap/dedup/threshold
                             ─> structured, fenced extracts
   index built (batch) from: local docs + allowlisted web + email (SPF/DKIM/DMARC labels)
```

Embeddings: `bge-m3`. Reranker: `bge-reranker-v2-m3` (via sentence-transformers CrossEncoder). Vector store: Chroma. All local; the query path makes no outbound network calls.

## Repository layout

- `Poison-Resistant-RAG-Agent-Design.md` — the design doc: system map, threat model (T1–T7), decisions, architecture, guarantees, integration & deployment.
- `API-Schema.md` + `schemas/` — the transport-agnostic JSON-Schema contract, example payloads, the runtime invariants (I1–I12) that JSON Schema can't express, and `validate.py`.
- `core/` — the deterministic security core: `neutralize.py`, the `invariants.py` checkers, a poisoned corpus, and tests. No model, no network.
- `service/` — the runnable slice: scorer (bge + stdlib fallback), indexer, connectors (web + email), Chroma index, query service, the `rag_search` MCP server, the ingestion/index-build CLIs, calibration, parity check, and tests.
- `client/` — the caller-side client library (lethal-trifecta gating + quarantined-reader escalation) and tests.

Each of `core/`, `service/`, and `client/` has its own README.

## Quickstart

macOS Homebrew Python is externally managed (PEP 668), so use a virtual environment. Run these as separate lines (no trailing comments — some zsh setups don't treat `#` as a comment):

```
cd service
python3 -m venv .venv
source .venv/bin/activate
which python
```

Light path (deterministic fallback scorer, no large download):

```
pip install jsonschema chromadb
python3 test_slice.py
python3 test_connectors.py
python3 test_chroma.py
python3 test_ingest.py
python3 parity_check.py
```

Real models (bge), and confirm in-memory vs Chroma parity:

```
pip install -r requirements.txt
python3 calibrate_threshold.py
python3 parity_check.py
```

Run as an MCP server (the `rag_search` tool over stdio) — see `service/README.md` for the client config:

```
python3 mcp_server.py
```

If `torch` has no wheel for your Python yet (e.g. 3.14), build the venv on Python 3.12: `brew install python@3.12` then `python3.12 -m venv .venv`.

## Status

All suites pass: schema validation, core (16), slice (9), connectors (12), chroma (3), ingest (4), client (7), and in-memory/Chroma parity — confirmed with real `bge-m3` + `bge-reranker-v2-m3` on macOS. Known stub: homoglyph/confusables folding (see `core/README.md`).
