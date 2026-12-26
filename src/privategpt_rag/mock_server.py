"""Loopback-only (127.0.0.1) PrivateGPT v1.0.1 HTTP+SSE simulator for offline labs & tests."""

from __future__ import annotations

import base64
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

_TOKEN_RE = re.compile(r"[\w]+(?:[.-][\w]+)*", re.UNICODE)
_MAX_REQUEST_BYTES = 15 * 1024 * 1024
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "what", "when", "where", "who", "how", "why", "can", "does", "did", "have",
        "has", "had", "not", "but", "you", "your", "our", "all", "any", "into",
        "is", "of", "in", "on", "to", "at", "by", "an", "be", "or", "it", "as",
    }
)


def _tokens(text: str) -> set[str]:
    return {
        t.lower()
        for t in _TOKEN_RE.findall(text)
        if len(t) >= 2 and t.lower() not in _STOPWORDS
    }


class _MockPrivateGPTState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        # collection -> artifact -> {"metadata": dict, "chunks": list[str]}
        self.collections: dict[str, dict[str, dict[str, Any]]] = {}

    def ingest(self, collection: str, artifact: str, input_obj: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
        inp_type = str(input_obj.get("type") or "text")
        raw_val = str(input_obj.get("value") or "")
        if inp_type == "file":
            try:
                text = base64.b64decode(raw_val).decode("utf-8", errors="replace")
            except ValueError:
                text = raw_val
        else:
            text = raw_val
        paras = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
        with self.lock:
            col = self.collections.setdefault(collection, {})
            col[artifact] = {"metadata": dict(metadata), "chunks": paras}
        return {
            "object": "ingest.document",
            "artifact": artifact,
            "doc_metadata": dict(metadata),
        }

    def list_artifacts(self, collection: str | None) -> list[dict[str, Any]]:
        with self.lock:
            if collection:
                col = self.collections.get(collection, {})
                return [
                    {"object": "ingest.document", "artifact": art, "doc_metadata": dict(rec["metadata"])}
                    for art, rec in sorted(col.items())
                ]
            out = []
            for col in self.collections.values():
                for art, rec in sorted(col.items()):
                    out.append({"object": "ingest.document", "artifact": art, "doc_metadata": dict(rec["metadata"])})
            return out

    def delete_artifact(self, collection: str, artifact: str) -> None:
        with self.lock:
            self.collections.get(collection, {}).pop(artifact, None)

    def search(
        self,
        query: str,
        *,
        collection: str | None,
        artifacts: list[str] | None,
        limit: int,
        expand: bool,
    ) -> list[dict[str, Any]]:
        q_toks = _tokens(query)
        art_filter = set(artifacts) if artifacts else None
        candidates: list[tuple[str, dict[str, Any], list[str]]] = []
        with self.lock:
            target_cols = (
                [self.collections.get(collection, {})]
                if collection
                else list(self.collections.values())
            )
            for col in target_cols:
                for art, rec in col.items():
                    if art_filter is not None and art not in art_filter:
                        continue
                    candidates.append((art, dict(rec["metadata"]), list(rec["chunks"])))

        scored: list[tuple[float, dict[str, Any]]] = []
        for art, meta, chunks in candidates:
            for idx, chunk in enumerate(chunks):
                c_toks = _tokens(chunk + " " + art)
                matched = q_toks & c_toks
                if not matched:
                    continue
                weight = sum(2.0 if any(ch.isdigit() for ch in t) else 1.0 for t in matched)
                denom = sum(2.0 if any(ch.isdigit() for ch in t) else 1.0 for t in q_toks)
                score = min(0.99, round(weight / max(1.0, denom) * 0.85 + 0.14, 4))
                prev_texts = [chunks[idx - 1]] if expand and idx > 0 else []
                next_texts = [chunks[idx + 1]] if expand and idx + 1 < len(chunks) else []
                scored.append(
                    (
                        score,
                        {
                            "object": "context.chunk",
                            "score": score,
                            "document": {
                                "object": "ingest.document",
                                "artifact": art,
                                "doc_metadata": meta,
                            },
                            "text": chunk,
                            "previous_texts": prev_texts,
                            "next_texts": next_texts,
                        },
                    )
                )
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[: max(1, limit)]]


class MockPrivateGPTServer:
    """Ephemeral loopback-only (127.0.0.1) PrivateGPT v1.0.1 HTTP+SSE simulator."""

    def __init__(self, host: str = "127.0.0.1") -> None:
        if host != "127.0.0.1":
            raise ValueError("MockPrivateGPTServer must bind strictly to 127.0.0.1.")
        self.host = host
        self.port: int = 0
        self.state = _MockPrivateGPTState()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _read_body(self) -> bytes | None:
                if "transfer-encoding" in {k.lower() for k in self.headers.keys()} and not self.headers.get("Content-Length"):
                    self._send_json(411, {"detail": "Content-Length header required"})
                    return None
                raw_len = self.headers.get("Content-Length") or "0"
                try:
                    length = int(raw_len)
                except ValueError:
                    self._send_json(400, {"detail": "Invalid Content-Length header"})
                    return None
                if length < 0:
                    self._send_json(400, {"detail": "Negative Content-Length header"})
                    return None
                if length > _MAX_REQUEST_BYTES:
                    self._send_json(413, {"detail": "Payload too large"})
                    return None
                return self.rfile.read(length) if length > 0 else b""

            def _read_json(self, body: bytes) -> dict[str, Any] | None:
                if not body:
                    return {}
                try:
                    parsed = json.loads(body.decode("utf-8"))
                except ValueError:
                    self._send_json(400, {"detail": "Invalid JSON body"})
                    return None
                if not isinstance(parsed, dict):
                    self._send_json(400, {"detail": "Expected JSON object body"})
                    return None
                return parsed

            def _send_json(self, code: int, payload: Any) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)
                if path == "/health":
                    self._send_json(200, {"status": "ok"})
                    return
                if path == "/v1/artifacts/list":
                    col = qs.get("collection", [None])[0]
                    self._send_json(200, {"object": "list", "model": "private-gpt", "data": state.list_artifacts(col)})
                    return
                self._send_json(404, {"detail": f"Unknown endpoint: {path}"})

            def do_POST(self) -> None:
                path = urlparse(self.path).path
                body = self._read_body()
                if body is None:
                    return
                data = self._read_json(body)
                if data is None:
                    return

                if path == "/v1/artifacts/ingest":
                    col = str(data.get("collection") or "pgpt_collection").strip()
                    art = str(data.get("artifact") or "").strip()
                    inp = data.get("input") if isinstance(data.get("input"), dict) else {}
                    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
                    if not art:
                        self._send_json(422, {"detail": "artifact is required"})
                        return
                    rec = state.ingest(col, art, inp, meta)
                    self._send_json(200, {"object": "list", "model": "private-gpt", "data": [rec]})
                    return

                if path == "/v1/artifacts/delete":
                    col = str(data.get("collection") or "").strip()
                    art = str(data.get("artifact") or "").strip()
                    state.delete_artifact(col, art)
                    self.send_response(204)
                    self.end_headers()
                    return

                if path == "/v1/primitives/search":
                    ctx = data.get("context_filter")
                    if not isinstance(ctx, dict):
                        self._send_json(422, {"detail": "context_filter is required"})
                        return
                    col = ctx.get("collection")
                    if col is not None and (not isinstance(col, str) or not col.strip()):
                        self._send_json(422, {"detail": "context_filter.collection must be a non-empty string"})
                        return
                    raw_limit = data.get("limit", 5)
                    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or raw_limit <= 0:
                        self._send_json(422, {"detail": "limit must be a positive integer"})
                        return
                    parts: list[str] = []
                    if data.get("text"):
                        parts.append(str(data["text"]))
                    if data.get("keywords"):
                        parts.append(" ".join(str(k) for k in data["keywords"]))
                    q_text = " ".join(parts).strip()
                    hits = state.search(
                        q_text,
                        collection=col.strip() if isinstance(col, str) else None,
                        artifacts=ctx.get("artifacts"),
                        limit=raw_limit,
                        expand=bool(data.get("expand", False)),
                    )
                    self._send_json(200, {"object": "list", "model": "private-gpt", "data": hits})
                    return

                if path == "/v1/messages":
                    msgs = data.get("messages") or []
                    last_content = str(msgs[-1].get("content") or "") if msgs and isinstance(msgs[-1], dict) else ""
                    sys_cfg = data.get("system")
                    cites_enabled = True
                    if isinstance(sys_cfg, dict) and isinstance(sys_cfg.get("citations"), dict):
                        cites_enabled = bool(sys_cfg["citations"].get("enabled", False))
                    lines = [ln for ln in last_content.splitlines() if ln.startswith("[1]")]
                    citations: list[dict[str, Any]] = []
                    if lines:
                        first_ctx = lines[0]
                        m = re.match(r"\[1\]\s+\(([^)]+)\)\s+(.*)", first_ctx)
                        art_name = m.group(1) if m else "local_vault"
                        excerpt = m.group(2) if m else first_ctx
                        reply = f"Local air-gapped answer (cited [{art_name}]): {excerpt[:480]}"
                        if cites_enabled:
                            citations.append({"artifact": art_name, "quote": excerpt[:120]})
                    else:
                        reply = "No matching context was provided in the selected collection; refusing to guess."

                    msg_id = f"msg-{uuid.uuid4().hex[:8]}"
                    if data.get("stream"):
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        start_evt = {"type": "message_start", "message": {"id": msg_id, "role": "assistant"}}
                        self.wfile.write(
                            f"event: message_start\ndata: {json.dumps(start_evt, ensure_ascii=False)}\n\n".encode("utf-8")
                        )
                        words = reply.split(" ")
                        for idx, word in enumerate(words):
                            piece = word if idx == len(words) - 1 else word + " "
                            delta_obj: dict[str, Any] = {"type": "text_delta", "text": piece}
                            if idx == len(words) - 1 and citations:
                                delta_obj["citations"] = citations
                            evt = {"type": "content_block_delta", "delta": delta_obj}
                            self.wfile.write(
                                f"event: content_block_delta\ndata: {json.dumps(evt, ensure_ascii=False)}\n\n".encode("utf-8")
                            )
                        stop_evt = {"type": "message_stop"}
                        self.wfile.write(
                            f"event: message_stop\ndata: {json.dumps(stop_evt, ensure_ascii=False)}\n\n".encode("utf-8")
                        )
                        self.wfile.flush()
                        return

                    self._send_json(
                        200,
                        {
                            "id": msg_id,
                            "role": "assistant",
                            "content": [{"type": "text", "text": reply, "citations": citations}],
                        },
                    )
                    return

                self._send_json(404, {"detail": f"Unknown endpoint: {path}"})

        return Handler

    def start(self) -> None:
        self._httpd = ThreadingHTTPServer((self.host, 0), self._make_handler())
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> MockPrivateGPTServer:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
