# Caller-side client library

The privileged half of the trust boundary (design section 8, decision 6). A calling agent uses this instead of touching the RAG service directly, so the lethal-trifecta gate is enforced for it rather than reinvented by every team.

## Why

The lethal trifecta = **untrusted content + private data + an exfiltration-capable tool**, all live at once. RAG results are always untrusted content, so the trifecta is complete whenever the caller currently holds *both* private data and an exfil tool. When it is, untrusted retrieved text must not reach the privileged caller, because an injected instruction in that text could drive the exfil tool.

## API

```python
from rag_client import RagClient, Capabilities, extractive_reader

client = RagClient(
    search_fn=lambda q, k=8: my_rag_call(q, k),   # wrap the MCP tool / HTTP / service.query
    capabilities=Capabilities(has_private_data=True, has_exfil_tool=False),
    quarantined_reader=extractive_reader,          # optional; tool-less mediator
)
result = client.search("what is our data retention policy?")
```

`search_fn` returns the response contract (`rag_query_response.schema.json`). The library only reads that contract, so it is fully decoupled from the service.

## Policy

| Risk | Condition | Result mode | Untrusted text exposed? |
|---|---|---|---|
| LOW | trifecta incomplete | `data-region` (spotlighted, labeled block) | yes — but no exfil leg, so bounded |
| MEDIUM | extract flagged `possible-injection`, no exfil leg | `data-region` with warning, or `quarantined-answer` if a reader is set | yes / no |
| HIGH | full trifecta armed | `quarantined-answer` if a reader is set, else `citations-only` | **no** |

`citations` (source_uri, offsets, trust_label, relevance, flags — never text) are returned in every mode.

## Guarantee (tested)

In HIGH mode, no untrusted byte reaches the caller: `citations-only` withholds all text, and the reference `extractive_reader` is deterministic and emits a structured verdict (`answer_supported`, `supporting_citations`) with no untrusted text. `test_client.py` plants a marker string in an extract and asserts it never appears in the result in the escalated modes.

## The quarantined reader

`extractive_reader` is a no-LLM reference. To get natural-language synthesis under escalation, supply your own reader — but it MUST be tool-less (e.g. an Agent SDK subagent with an empty tool allowlist and JSON-schema output) and should avoid echoing untrusted text into fields the privileged caller acts on. It reads the untrusted extracts in an isolated context and returns only a verdict.

## Run

```
python3 test_client.py
```
