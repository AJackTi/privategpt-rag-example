> 🌐 **Language:** **English** | [Tiếng Việt](README.vi.md)

# PrivateGPT v1.0.1 Air-Gapped Local RAG Example (`privategpt-rag-example`)

> **Project #6 / 9 in the hands-on RAG Mastery Series (one standalone repo per framework):**
> Master **Privacy-First, Zero-Egress Local RAG** with **PrivateGPT v1.0.1** (`zylon-ai/private-gpt`) — logical **multi-tenant Qdrant collections** (`clinical_vault` vs `pharmacy_vault`), **sentence-window context expansion** (`expand=true` returning `previous_texts` + `next_texts`), and **composable retrieval primitives** (`/v1/primitives/search` → `/v1/messages` with citations). Includes a ready-to-use offline profile (`settings-local.yaml`) and a **7-step offline demo (`make demo-offline`)**.

```text
data/vault/*.md (Aegis Health Clinic — HIPAA Air-Gapped Vault)
   │
   ▼  POST /v1/artifacts/ingest     (logical collections: clinical_vault | pharmacy_vault)
   ▼  POST /v1/primitives/search    (semantic/keyword/hybrid + expand=true window)
   ▼  POST /v1/messages             (Anthropic-style Messages API + SSE + Citations)
```

---

## 1. Five Core Privacy-First RAG Concepts You Will Master

1. **Zero-Egress Air-Gapped Posture (`settings-local.yaml`):** Sets `network.offline_mode: true`, local Qdrant (`local_data/qdrant`), and local Ollama (`http://127.0.0.1:11434/v1`) so prompts, embeddings and documents are configured to stay on localhost. The CLI refuses a non-loopback `PGPT_BASE_URL` while `PGPT_OFFLINE_MODE=true` (the default) and never uses `HTTP_PROXY` for loopback calls.
2. **Logical Multi-Tenant Collections (`/v1/artifacts/*`):** Isolate regulated departments (`clinical_vault` vs `pharmacy_vault`) inside one vector store so clinical searches never leak restricted pharmacy formulary records.
3. **Context Window Expansion (`expand=true`):** `/v1/primitives/search` returns `previous_texts` and `next_texts` adjacent to every matched chunk — fixing broken cross-paragraph facts without bloating chunk sizes.
4. **Composable Two-Step RAG (`/v1/primitives/search` → `/v1/messages`):** Retrieve and audit context chunks before generation, then invoke `/v1/messages` with `system.citations.enabled: true`. *(Note: upstream `v1.0.1` executes `semantic_search` today while `keywords_search`/`hybrid_search` are schema-reserved and simulated in offline mock mode; plain-text context grounding cites artifacts in prose, whereas server-side `ZylonCitation` objects are emitted when using PrivateGPT's `SourceBlock` / `tool_context` pipeline.)*
5. **PrivateGPT v1.0.1 Modernization:** Uses the current `v1.0.1` `/health`, `/v1/artifacts/*`, `/v1/primitives/search`, and `/v1/messages` contracts rather than legacy v0.6 routes.

---

## 2. Try It in 5 Seconds (Offline Mode — Zero Heavy Models Needed)

```bash
# 1. Create a lightweight .venv (httpx + python-dotenv only)
make setup

# 2. Run the full 7-step air-gapped multi-collection & window-expansion demo
make demo-offline
```

---

## 3. Running Real PrivateGPT v1.0.1 Locally with Ollama (16 GB Mac)

1. Start local Ollama with compact models:
   ```bash
   ollama serve
   ollama pull qwen2.5:3b
   ollama pull nomic-embed-text
   ```
2. Clone and run upstream [zylon-ai/private-gpt](https://github.com/zylon-ai/private-gpt) (`v1.0.1`) using this repo's [settings-local.yaml](settings-local.yaml):
   ```bash
   git clone --branch v1.0.1 --depth 1 https://github.com/zylon-ai/private-gpt.git
   cp /path/to/privategpt-rag-example/settings-local.yaml private-gpt/settings-local.yaml
   cd private-gpt
   # Run once while online: caches the tokenizer encoding (see the note below)
   uv run --python 3.11 --extra core python -c "import private_gpt, tiktoken; tiktoken.get_encoding('cl100k_base')"
   # NO_PROXY keeps the server's own calls to Ollama away from any configured proxy
   NO_PROXY=127.0.0.1,localhost PGPT_PROFILES=local uv run --python 3.11 --extra core private-gpt serve --host 127.0.0.1
   ```
   > **First run needs internet.** Besides the packages and Ollama models, PrivateGPT v1.0.1 falls back to a `tiktoken` encoding for models without a configured tokenizer, and `offline_mode` does not cover that download. Run the caching command above before you disconnect the machine. This comes from reading the upstream source; test it on your own machine before relying on it with sensitive data.
3. Run the 5 CLI labs from this repo against `http://127.0.0.1:8080`:
   ```bash
   cp .env.example .env
   make health
   .venv/bin/python -m privategpt_rag ingest --collection clinical_vault --file data/vault/hipaa_access_policy.md
   .venv/bin/python -m privategpt_rag list --collection clinical_vault
   .venv/bin/python -m privategpt_rag search "HIPAA-SEC-04 idle lock" --collection clinical_vault --expand
   .venv/bin/python -m privategpt_rag ask "What does HIPAA-SEC-04 require?" --collection clinical_vault --stream
   ```

---

## 4. Testing & Security Practices

```bash
make test
```

* `make setup` installs the exact versions in `requirements.lock` and checks their hashes. Run `make lock` after changing dependencies.
* `settings-local.yaml` sets `offline_mode: true` and hard-codes the Ollama URL to `127.0.0.1`, so an `OLLAMA_API_BASE` in your shell cannot redirect it. Auth is off by default; to turn it on, set `auth.enabled: true` **and** `PGPT_AUTH_SECRET`, then put the same value in `PGPT_AUTH_HEADER`.
* Step 7 of `make demo-offline` records every socket the demo opens and fails if any goes somewhere other than the local mock server.
* Each file's artifact ID is its path inside the vault (`hipaa_access_policy.md`, `x/readme.md`), so files with the same name do not overwrite each other.
* A stream that ends before `message_stop` raises an error instead of returning a partial answer.
* `PrivateGPTAPIError` redacts both `Bearer` and `Basic` credentials (`[REDACTED]`) and suppresses raw `httpx` exception chains.
* Vault file ingestion enforces directory containment (`Path.resolve().is_relative_to`), circular-symlink rejection, canonical deduplication, and a 10 MB size limit.

---

## 5. Official References & Series Navigation

* **Official PrivateGPT Repository (`v1.0.1`):** [zylon-ai/private-gpt](https://github.com/zylon-ai/private-gpt)
* **Official PrivateGPT Documentation:** [docs.privategpt.dev](https://docs.privategpt.dev/)
* **Previous (#5/9):** [pathway-rag-example](https://github.com/AJackTi/pathway-rag-example) · **Next (#7/9):** [dify-rag-example](https://github.com/AJackTi/dify-rag-example)

## License

[MIT](LICENSE)
