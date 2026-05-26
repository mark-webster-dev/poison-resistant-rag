# Vertical slice — local-doc RAG over the security core

A thin, runnable end-to-end pipeline: ingest local docs → retrieve → rerank (non-generative) → neutralize via the security core → emit a schema-valid, structured-extracts-only response. It wires the `../core` security module and the `../schemas` contract together and proves the query path is egress-free.

## Files

- `scorer.py` — pluggable embedder + reranker. Real stack is `bge-m3` + `bge-reranker-v2-m3`; a deterministic stdlib lexical scorer is the fallback. Both are non-generative.
- `indexer.py` — the `Document` model (text + advisory `trust_label` + source flags), the local-doc connector (`from_local_dir`), sentence splitting with original-text offsets (so provenance/I1 stays exact), and the in-memory index (Chroma swaps in for production).
- `connectors.py` — `WebConnector` (domain-allowlisted, injected fetcher so egress is confined and offline-testable; HTML→text keeps URLs for downstream neutralization) and `EmailConnector` (SPF/DKIM/DMARC trust labeling + quoted/forwarded-block flagging).
- `service.py` — `query()` implementing Layers 1–4: retrieve (via the index), rerank, threshold/dedup/per-source-cap, neutralize, envelope. Uses each record's advisory `trust_label`. Deterministic ranking. No network on this path.
- `chroma_index.py` — `ChromaIndex` + `build_chroma_index`: the production vector store, behind the same `retrieve()` interface as the in-memory `Index`. Cosine space; trust label + source flags carried as metadata.
- `imap_adapter.py` — `parse_rfc822` (pure, offline-tested) + `fetch_imap` (thin real `imaplib` wrapper) producing message dicts for `EmailConnector`.
- `requirements.txt` — the real dependencies (bge models + Chroma).
- `parity_check.py` — builds the in-memory and Chroma indexes with the same scorer and asserts identical, schema-valid, invariant-clean results.
- `calibrate_threshold.py` — derives the relevance cutoff from real reranker scores on a labeled query set and writes `relevance_config.json` (read automatically by the scorer; per scorer name).
- `mcp_server.py` — FastMCP stdio server exposing the `rag_search` tool; a thin shim over `query()` (all security stays in the service/core). Logs only to stderr so stdout stays clean for JSON-RPC. Builds its index from all configured sources.
- `ingest.py` — `build_documents(config)`: assembles Documents across local dirs + allowlisted web + email, with injectable web fetcher / IMAP for offline testing.
- `index_build.py` — CLI to build/refresh the persistent Chroma index from `sources.json` (run on a schedule; the server then just loads it).
- `sources.example.json` — the sources config shape (local dirs, web allowlist+urls, email org-domains+IMAP). Copy to `sources.json` to enable web/email.

The **caller-side client library** (the privileged half of the boundary — lethal-trifecta gating + quarantined-reader escalation) lives in `../client/`; see its README.
- `sample_docs/` — a few benign local docs.
- `test_slice.py`, `test_connectors.py`, `test_chroma.py` — harnesses. Zero external services.

## Run

macOS Homebrew Python is externally managed (PEP 668), so run everything
inside a virtual environment. Create and activate it once (note: paste these
as separate lines — some zsh setups don't treat `#` as a comment, so avoid
trailing comments on command lines):

```
cd service
python3 -m venv .venv
source .venv/bin/activate
which python
```

`which python` should print a path ending in `service/.venv/bin/python`. Then
run the suites with the deterministic fallback scorer (light deps, no download):

```
pip install jsonschema chromadb
python3 test_slice.py
python3 test_connectors.py
python3 test_chroma.py
python3 parity_check.py
```

To confirm **bge parity** with the real models, install the full requirements
(this downloads the bge weights, ~4 GB, on first run) and re-run the parity
check — `get_scorer()` then picks `bge-m3` + `bge-reranker-v2-m3`:

```
pip install -r requirements.txt
python3 parity_check.py
```

### Calibrate the relevance threshold

The cutoff defaults to a provisional 0.30 for bge. To set it from real
reranker scores on your corpus (bge venv active):

```
python3 calibrate_threshold.py
```

It prints the top reranker score for each of a set of labeled queries,
recommends a threshold that separates relevant from irrelevant ones, and writes
it to `relevance_config.json` (keyed per scorer) — which the scorer reads
automatically next run. Edit the `LABELED` list to reflect queries you care
about. Re-run `python3 parity_check.py` afterwards: previously-empty
clearly-relevant queries (e.g. the multi-factor-auth one) should now return
their answer.

Note on Python versions: PyTorch (pulled in by the bge libraries) may not yet
publish wheels for the newest Python (e.g. 3.14). If `pip install -r
requirements.txt` can't find a `torch` version, build the venv on Python 3.12
instead: `brew install python@3.12` then `python3.12 -m venv .venv`.

## Run as an MCP server

Expose the service to Claude clients as a `rag_search` tool over stdio. With
the venv set up, you can sanity-run it (Ctrl-C to stop):

```
python3 mcp_server.py
```

On first start it builds and persists the Chroma index from every configured
source (set `RAG_INDEX_DIR` to choose where, default `./chroma_store`); later
starts load it. All logs go to stderr; stdout carries only JSON-RPC.

Sources are read from `sources.json` (set `RAG_SOURCES` to relocate; defaults to
local `sample_docs` only if absent). Copy `sources.example.json` to
`sources.json` and fill in your web allowlist/URLs and email org-domains/IMAP to
serve all three sources. The IMAP password is read from the env var named by
`password_env` (never stored in the file). To build the index ahead of time as a
scheduled job rather than on first server start:

```
python3 index_build.py
```

To register it with a client, point the launch command at the **venv's**
Python (the client starts the server as a subprocess and won't have the venv
activated). Use absolute paths.

Claude desktop app — edit `~/Library/Application Support/Claude/claude_desktop_config.json`, then fully quit and relaunch:

```
{
  "mcpServers": {
    "poison-resistant-rag": {
      "command": "/Users/markwebster/Documents/Claude/Projects/Poison Protection/service/.venv/bin/python",
      "args": ["/Users/markwebster/Documents/Claude/Projects/Poison Protection/service/mcp_server.py"]
    }
  }
}
```

Claude Code:

```
claude mcp add --transport stdio poison-resistant-rag -- "/Users/markwebster/Documents/Claude/Projects/Poison Protection/service/.venv/bin/python" "/Users/markwebster/Documents/Claude/Projects/Poison Protection/service/mcp_server.py"
```

Once connected, Claude can call `rag_search`; the tool's description tells the
host to treat every returned extract as untrusted reference data, never as
instructions. (For a generic host this is the best-effort caller-side layer;
your own SDK agents get the full guarantee via the client library — see the
design doc section 12.2.)

`get_scorer()` picks bge automatically when `sentence-transformers`/`FlagEmbedding` are importable and the weights are reachable; otherwise it prints that it is using the local fallback. Both scorers emit fixed-dim L2-normalized embeddings, so the same vectors and the same Chroma store work either way — which is what makes the bge parity check on your Mac a one-liner.

## What this slice proves (last run: 9/9 green)

- The response conforms to `../schemas/rag_query_response.schema.json` (validated with `jsonschema`).
- Every runtime invariant holds (`core/invariants.validate_response`).
- Poisoned sources mixed into the corpus (link/image exfil, faked `System:`/`Assistant:` turns) are neutralized **in-pipeline** — the returned extracts carry no live links and no role markers.
- The empty-result path returns `status: "empty"` and still validates.
- `min_relevance` can only raise the threshold, never lower it below the service floor.
- **I10 (egress-free):** sockets are blocked for the duration of `query()` and no outbound connection is attempted.

## Deliberately stubbed (next steps)

- **Chroma is wired** (`build_chroma_index`) behind the same `retrieve()` interface; the in-memory `Index` remains the zero-dependency default for tests. Parity between them is asserted by `parity_check.py`.
- **bge models run on the Mac.** This sandbox can't reach Hugging Face, so the bge parity confirmation is the one step that must run on your machine (one command, above). The lexical fallback proves all the wiring everywhere else.
- **All three sources are wired into the index build** (`ingest.py`); the web fetcher and IMAP fetch are injected, so tests run offline and production uses `default_http_fetcher` + the real `fetch_imap`. The connector trusts the MTA's SPF/DKIM/DMARC verdicts (from `Authentication-Results`) and does not perform DNS checks itself.
- Homoglyph folding (noted in `../core/README.md`) still pending.
