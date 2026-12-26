> 🌐 **Language:** [English](README.md) | **Tiếng Việt**

# PrivateGPT v1.0.1 Air-Gapped Local RAG Example (`privategpt-rag-example`)

> **Dự án #6 / 9 trong lộ trình học thực chiến RAG (mỗi thư viện một repo độc lập):**
> Làm chủ mô hình **Local RAG bảo mật tuyệt đối (Zero-Egress / Air-Gapped)** với **PrivateGPT v1.0.1** (`zylon-ai/private-gpt`) — cô lập dữ liệu đa phòng ban bằng **logical multi-tenant collections** (`clinical_vault` vs `pharmacy_vault`), mở rộng cửa sổ ngữ cảnh (**Context Window Expansion** `expand=true` trả kèm `previous_texts` + `next_texts`), và RAG hai bước có kiểm soát (`/v1/primitives/search` → `/v1/messages` kèm trích dẫn). Có sẵn cấu hình `settings-local.yaml` và **demo offline 7 bước (`make demo-offline`)**.

```text
data/vault/*.md (Aegis Health Clinic — Kho tài liệu HIPAA nội bộ)
   │
   ▼  POST /v1/artifacts/ingest     (cô lập collection: clinical_vault | pharmacy_vault)
   ▼  POST /v1/primitives/search    (semantic/keyword/hybrid + mở rộng ngữ cảnh expand=true)
   ▼  POST /v1/messages             (Messages API + SSE streaming + Citations)
```

---

## 1. Năm kiến thức cốt lõi của PrivateGPT v1.0.1 bạn sẽ nắm vững

1. **Cấu hình Air-Gapped Zero-Egress (`settings-local.yaml`):** Bật `network.offline_mode: true`, Qdrant local (`local_data/qdrant`) và Ollama local (`http://127.0.0.1:11434/v1`) — cấu hình để prompt, embedding và tài liệu ở lại trên máy. CLI từ chối `PGPT_BASE_URL` không phải loopback khi `PGPT_OFFLINE_MODE=true` (mặc định) và không bao giờ dùng `HTTP_PROXY` cho lời gọi loopback.
2. **Cô lập Collection đa tenant (`/v1/artifacts/*`):** Tách biệt `clinical_vault` và `pharmacy_vault` trên cùng Vector DB để truy vấn lâm sàng không bao giờ rò rỉ tài liệu dược phẩm hạn chế.
3. **Mở rộng cửa sổ ngữ cảnh (`expand=true`):** `/v1/primitives/search` trả kèm đoạn liền trước (`previous_texts`) và liền sau (`next_texts`) giúp khắc phục tình trạng cắt đứt ý giữa hai chunk.
4. **RAG 2 bước có kiểm soát (`/v1/primitives/search` → `/v1/messages`):** Kiểm tra trực tiếp các chunk truy xuất được trước khi đưa vào LLM với `system.citations.enabled: true`. *(Lưu ý: bản upstream `v1.0.1` hiện thực thi `semantic_search`, còn `keywords_search`/`hybrid_search` là schema dự phòng được mô phỏng ở chế độ offline; ngữ cảnh văn bản thuần cho phép LLM trích dẫn tên artifact trong câu trả lời, còn đối tượng `ZylonCitation` phía server kích hoạt khi dùng `SourceBlock` / `tool_context`.)*
5. **Đúng chuẩn PrivateGPT v1.0.1 mới nhất:** Sử dụng đúng bộ endpoint `/health`, `/v1/artifacts/*`, `/v1/primitives/search` và `/v1/messages` (thay thế các đường dẫn cũ thời v0.6).

---

## 2. Chạy thử ngay trong 5 giây (Chế độ Offline)

```bash
make setup
make demo-offline
```

---

## 3. Chạy PrivateGPT v1.0.1 thật với Ollama local (Mac 16 GB RAM)

1. Bật Ollama local:
   ```bash
   ollama serve
   ollama pull qwen2.5:3b
   ollama pull nomic-embed-text
   ```
2. Khởi chạy [zylon-ai/private-gpt](https://github.com/zylon-ai/private-gpt) bản `v1.0.1` cùng file [settings-local.yaml](settings-local.yaml):
   ```bash
   git clone --branch v1.0.1 --depth 1 https://github.com/zylon-ai/private-gpt.git
   cp /path/to/privategpt-rag-example/settings-local.yaml private-gpt/settings-local.yaml
   cd private-gpt
   # Chạy một lần khi còn mạng: lưu sẵn encoding của tokenizer (xem ghi chú bên dưới)
   uv run --python 3.11 --extra core python -c "import private_gpt, tiktoken; tiktoken.get_encoding('cl100k_base')"
   # NO_PROXY giữ lời gọi từ server tới Ollama không đi qua proxy đã cấu hình
   NO_PROXY=127.0.0.1,localhost PGPT_PROFILES=local uv run --python 3.11 --extra core private-gpt serve --host 127.0.0.1
   ```
   > **Lần chạy đầu cần internet.** Ngoài các package và model Ollama, PrivateGPT v1.0.1 dùng encoding `tiktoken` dự phòng cho model không khai báo tokenizer, và `offline_mode` không chặn lượt tải này. Hãy chạy lệnh lưu cache ở trên trước khi ngắt mạng. Kết luận này đến từ việc đọc mã nguồn upstream; hãy tự kiểm tra trên máy của bạn trước khi dùng với dữ liệu nhạy cảm.
3. Thực hành 5 lệnh CLI từ repo này tới `http://127.0.0.1:8080`:
   ```bash
   cp .env.example .env
   make health
   .venv/bin/python -m privategpt_rag ingest --collection clinical_vault --file data/vault/hipaa_access_policy.md
   .venv/bin/python -m privategpt_rag list --collection clinical_vault
   .venv/bin/python -m privategpt_rag search "HIPAA-SEC-04 idle lock" --collection clinical_vault --expand
   .venv/bin/python -m privategpt_rag ask "What does HIPAA-SEC-04 require?" --collection clinical_vault --stream
   ```

---

## 4. Kiểm thử & Bảo mật

```bash
make test
```

* `make setup` cài đúng các phiên bản trong `requirements.lock` và kiểm tra hash. Chạy `make lock` sau khi đổi dependency.
* `settings-local.yaml` đặt `offline_mode: true` và ghi cứng URL Ollama là `127.0.0.1`, nên biến `OLLAMA_API_BASE` trong shell không thể chuyển hướng nó. Auth mặc định tắt; muốn bật, đặt `auth.enabled: true` **và** `PGPT_AUTH_SECRET`, rồi điền cùng giá trị vào `PGPT_AUTH_HEADER`.
* Bước 7 của `make demo-offline` ghi lại mọi socket mà demo mở và báo lỗi nếu có kết nối tới nơi khác ngoài mock server local.
* Artifact ID của mỗi file là đường dẫn trong vault (`hipaa_access_policy.md`, `x/readme.md`), nên các file trùng tên không ghi đè nhau.
* Stream kết thúc trước `message_stop` sẽ báo lỗi thay vì trả về câu trả lời dở dang.
* `PrivateGPTAPIError` tự động che cả `Bearer` và `Basic` auth header (`[REDACTED]`).
* Nạp file kiểm tra ranh giới thư mục (`Path.resolve().is_relative_to`), chặn vòng lặp symlink và giới hạn 10 MB.

---

## 5. Tham chiếu chính thức & Điều hướng chuỗi dự án

* **Mã nguồn chính thức PrivateGPT (`v1.0.1`):** [zylon-ai/private-gpt](https://github.com/zylon-ai/private-gpt)
* **Tài liệu chính thức:** [docs.privategpt.dev](https://docs.privategpt.dev/)
* **Dự án trước (#5/9):** [pathway-rag-example](https://github.com/AJackTi/pathway-rag-example) · **Tiếp theo (#7/9):** [dify-rag-example](https://github.com/AJackTi/dify-rag-example)

## Giấy phép

[MIT](LICENSE)
