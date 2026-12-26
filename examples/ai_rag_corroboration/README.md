# AI / RAG Evidence-Dependency Layer Examples

AI synthesis agents and Retrieval-Augmented Generation (RAG) pipelines routinely treat 5 retrieved papers as 5 independent confirmations — even when 3 of them evaluate on subsets of the same benchmark (`SWE-bench-Lite`, `SWE-bench-Verified`, `SWE-bench-Multimodal`), 1 has redacted provenance, and shared funding is merely contextual.

These two standalone examples (Python and zero-dependency Node.js) demonstrate how to insert EstCheck as a lightweight **evidence-dependency verification gate** before an agent synthesizes a claim:

- **Input:** Retrieved papers with stated origins, optional withdrawal notices (`as_of_date`-filtered), and contextual funding metadata.
- **Output:** Apparent paper count vs. guaranteed-PSD Kish $N_{\text{eff}}$ (resolved-only), Manski partial-identification interval `[L, U]` for opaque retrieved sources, contextual quarantine count, and a validated `EDX v0.3.0` (`rfc8785-jcs`) provenance bundle.

## Run

```bash
# Python (uses EstCheck SDK)
python examples/ai_rag_corroboration/rag_dependency_check.py

# Node.js ESM (zero external dependencies; uses packages/edx-js)
node examples/ai_rag_corroboration/rag_dependency_check.mjs
```

## MCP Server Integration

EstCheck exposes the same core primitives directly via `estcheck-mcp` (`estcheck_edx_validate`, `estcheck_edx_migrate`, `estcheck_edx_assess`, `estcheck_ancestry_resolve`, plus 15 ledger/verification tools — 19 tools total; no redundant chatbot wrapper tools added).
