# Design Document: `privategpt-rag-example` (Project #6 of 9)

- **Date:** 2026-12-26
- **Local Directory:** `<RAG-root>/privategpt-rag-example`
- **GitHub Repo:** `https://github.com/AJackTi/privategpt-rag-example` (public, standalone)
- **Upstream Baseline:** `zylon-ai/private-gpt@v1.0.1`

## Intent & Core RAG Concepts
Teaches **Air-Gapped, Privacy-First Local RAG** using PrivateGPT `v1.0.1`'s composable architecture:
1. **Zero-Egress Offline Configuration (`settings-local.yaml`):** `network.offline_mode: true`, local Qdrant (`local_data/qdrant`), local Ollama OpenAI-compatible inference (`qwen2.5:3b` + `nomic-embed-text`), loopback-only `127.0.0.1:8080`.
2. **Logical Multi-Tenant Collections (`/v1/artifacts/ingest`, `/list`, `/delete`):** Strict collection isolation (`clinical_vault` vs `pharmacy_vault`) using Qdrant logical multitenancy.
3. **Composable Retrieval Primitives + Sentence-Window Expansion (`/v1/primitives/search`):** Supports `semantic_search`, `keywords_search`, `hybrid_search`, artifact/collection `context_filter`, and `expand=true` returning `previous_texts` & `next_texts`.
4. **Grounded Messages & Citations (`/v1/messages`):** Passes retrieved context with `system.citations.enabled=true` for verifiable offline citations (supporting both JSON and SSE streaming).
