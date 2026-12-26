"""Typed PrivateGPT v1.0.1 Artifacts, Primitives Search & Messages REST/SSE client."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

from privategpt_rag.config import Settings, is_loopback_url
from privategpt_rag.files import resolve_safe_file

_AUTH_RE = re.compile(r"(Bearer|Basic)\s+\S+", re.IGNORECASE)
_SSE_EOL_RE = re.compile(r"\r\n|\n|\r")
_VALID_SEARCH_TYPES = frozenset({"semantic_search", "keywords_search", "hybrid_search"})


class PrivateGPTAPIError(RuntimeError):
    """Raised when PrivateGPT returns an HTTP/SSE error, non-JSON payload, or network failure."""

    def __init__(self, status_code: int, endpoint: str, detail: str) -> None:
        self.status_code = status_code
        self.endpoint = endpoint
        self.detail = detail
        super().__init__(f"PrivateGPT API error ({status_code}) on {endpoint}: {detail}")


@dataclass(frozen=True)
class IngestedArtifact:
    artifact: str
    doc_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ContextChunk:
    score: float
    text: str
    artifact: str
    doc_metadata: dict[str, Any] = field(default_factory=dict)
    previous_texts: list[str] = field(default_factory=list)
    next_texts: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MessageResult:
    text: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    message_id: str | None = None


def _iter_sse_lines(chunks: Iterable[str]) -> Iterator[str]:
    r"""Split SSE text on \n, \r\n or \r only.

    `httpx.Response.iter_lines()` also splits on characters such as U+2028, which are legal inside JSON.
    """
    buffer = ""
    for chunk in chunks:
        buffer += chunk
        # A trailing \r may be the first half of a \r\n, so keep it for the next chunk.
        held = "\r" if buffer.endswith("\r") else ""
        *lines, rest = _SSE_EOL_RE.split(buffer.removesuffix("\r"))
        yield from lines
        buffer = rest + held
    yield from _SSE_EOL_RE.split(buffer)


class PrivateGPTClient:
    """Synchronous typed client aligned with `zylon-ai/private-gpt@v1.0.1`."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self._owns_client = http_client is None
        self._client = (
            http_client
            if http_client is not None
            else httpx.Client(
                base_url=settings.base_url,
                timeout=httpx.Timeout(settings.timeout_seconds),
                # Loopback traffic must never be sent to a proxy from HTTP_PROXY / ALL_PROXY.
                trust_env=not is_loopback_url(settings.base_url),
            )
        )

    def __enter__(self) -> PrivateGPTClient:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _headers(self, *, authenticated: bool = True) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if authenticated and self.settings.auth_header:
            headers["Authorization"] = self.settings.auth_header
        return headers

    def _redact(self, text: str) -> str:
        sanitized = _AUTH_RE.sub(r"\1 [REDACTED]", text)
        if self.settings.auth_header:
            sanitized = sanitized.replace(self.settings.auth_header, "[REDACTED]")
            parts = self.settings.auth_header.split(None, 1)
            if len(parts) == 2 and parts[1]:
                sanitized = sanitized.replace(parts[1], "[REDACTED]")
        return sanitized

    def _raise_for_response(self, response: httpx.Response, endpoint: str) -> None:
        if response.is_success:
            return
        detail = response.text.strip()
        try:
            payload = response.json()
            if isinstance(payload, dict):
                detail = str(payload.get("detail") or payload.get("message") or detail)
        except ValueError:
            pass
        raise PrivateGPTAPIError(
            response.status_code,
            endpoint,
            self._redact(detail or response.reason_phrase or "HTTP error"),
        )

    def _request_json(
        self,
        method: str,
        endpoint: str,
        *,
        authenticated: bool = True,
        allow_empty: bool = False,
        **kwargs: Any,
    ) -> Any:
        headers = self._headers(authenticated=authenticated)
        extra = kwargs.pop("headers", None)
        if extra:
            headers.update(extra)
        try:
            response = self._client.request(method, endpoint, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise PrivateGPTAPIError(0, endpoint, self._redact(str(exc))) from None
        self._raise_for_response(response, endpoint)
        if allow_empty and (response.status_code == 204 or not response.content):
            return None
        try:
            return response.json()
        except ValueError:
            raise PrivateGPTAPIError(
                response.status_code,
                endpoint,
                "Expected JSON response body from PrivateGPT API.",
            ) from None

    def health(self) -> str:
        """GET /health — unauthenticated PrivateGPT v1.0.1 liveness check."""
        data = self._request_json("GET", "/health", authenticated=False)
        return str((data if isinstance(data, dict) else {}).get("status") or "unknown")

    def ingest_text(
        self,
        collection: str,
        artifact: str,
        text: str,
        *,
        file_name: str,
        extra_metadata: dict[str, Any] | None = None,
    ) -> list[IngestedArtifact]:
        """POST /v1/artifacts/ingest with plain text input."""
        if not collection.strip() or not artifact.strip():
            raise ValueError("collection and artifact must not be empty.")
        if not text.strip():
            raise ValueError("text must not be empty.")
        meta = dict(extra_metadata or {})
        meta["file_name"] = file_name
        body = {
            "artifact": artifact.strip(),
            "collection": collection.strip(),
            "input": {"type": "text", "value": text},
            "metadata": meta,
        }
        data = self._request_json("POST", "/v1/artifacts/ingest", json=body)
        return self._parse_artifacts(data)

    def ingest_file(
        self,
        collection: str,
        file_path: Path,
        *,
        base_dir: Path | None = None,
        artifact: str | None = None,
    ) -> list[IngestedArtifact]:
        """POST /v1/artifacts/ingest safely encoding local file contents."""
        cleaned_col = collection.strip()
        if not cleaned_col:
            raise ValueError("collection must not be empty.")
        allowed = base_dir if base_dir is not None else self.settings.vault_dir
        safe_path = resolve_safe_file(file_path, allowed, max_bytes=self.settings.max_upload_bytes)
        # The vault-relative path keeps x/readme.md, y/readme.md and x/readme.txt distinct.
        default_id = safe_path.relative_to(allowed.resolve()).as_posix()
        art_id = (artifact if artifact is not None else default_id).strip()
        if not art_id:
            raise ValueError("artifact must not be empty.")
        if safe_path.suffix.lower() == ".pdf":
            encoded = base64.b64encode(safe_path.read_bytes()).decode("ascii")
            body = {
                "artifact": art_id,
                "collection": cleaned_col,
                "input": {"type": "file", "value": encoded},
                "metadata": {"file_name": safe_path.name},
            }
            data = self._request_json("POST", "/v1/artifacts/ingest", json=body)
            return self._parse_artifacts(data)
        text = safe_path.read_text(encoding="utf-8")
        return self.ingest_text(cleaned_col, art_id, text, file_name=safe_path.name)

    @staticmethod
    def _parse_artifacts(payload: Any) -> list[IngestedArtifact]:
        items = payload.get("data", []) if isinstance(payload, dict) else []
        return [
            IngestedArtifact(
                artifact=str(item.get("artifact") or ""),
                doc_metadata=dict(item.get("doc_metadata") or {}),
            )
            for item in items
            if isinstance(item, dict)
        ]

    def list_artifacts(self, collection: str) -> list[IngestedArtifact]:
        """GET /v1/artifacts/list?collection=... — list artifacts in a logical collection."""
        cleaned = collection.strip()
        if not cleaned:
            raise ValueError("collection must not be empty.")
        data = self._request_json("GET", "/v1/artifacts/list", params={"collection": cleaned})
        return self._parse_artifacts(data)

    def delete_artifact(self, collection: str, artifact: str) -> bool:
        """POST /v1/artifacts/delete — delete an artifact from a collection."""
        if not collection.strip() or not artifact.strip():
            raise ValueError("collection and artifact must not be empty.")
        self._request_json(
            "POST",
            "/v1/artifacts/delete",
            allow_empty=True,
            json={"collection": collection.strip(), "artifact": artifact.strip()},
        )
        return True

    def search(
        self,
        query: str,
        *,
        collection: str | None = None,
        artifacts: list[str] | None = None,
        search_type: str = "semantic_search",
        limit: int = 5,
        expand: bool = True,
    ) -> list[ContextChunk]:
        """POST /v1/primitives/search — retrieve chunks with optional sentence-window expansion."""
        if not query or not query.strip():
            raise ValueError("Query must not be empty.")
        if search_type not in _VALID_SEARCH_TYPES:
            raise ValueError(
                f"Invalid search_type={search_type!r}. Expected one of {sorted(_VALID_SEARCH_TYPES)}."
            )
        if limit <= 0:
            raise ValueError("limit must be > 0.")

        cleaned_col = (collection if collection is not None else self.settings.default_collection).strip()
        if not cleaned_col:
            raise ValueError("collection must not be empty.")
        ctx_filter: dict[str, Any] = {"collection": cleaned_col}
        if artifacts:
            cleaned_artifacts = [a.strip() for a in artifacts if a.strip()]
            if not cleaned_artifacts:
                raise ValueError("artifacts must contain at least one non-empty ID.")
            ctx_filter["artifacts"] = cleaned_artifacts

        body: dict[str, Any] = {
            "type": search_type,
            "limit": limit,
            "context_filter": ctx_filter,
        }
        if search_type == "keywords_search":
            body["keywords"] = [w for w in query.strip().split() if w]
        elif search_type == "hybrid_search":
            body["text"] = query.strip()
            body["keywords"] = [w for w in query.strip().split() if w]
            body["expand"] = bool(expand)
        else:
            body["text"] = query.strip()
            body["expand"] = bool(expand)

        data = self._request_json("POST", "/v1/primitives/search", json=body)
        items = data.get("data", []) if isinstance(data, dict) else []
        out: list[ContextChunk] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            doc = item.get("document") if isinstance(item.get("document"), dict) else {}
            out.append(
                ContextChunk(
                    score=float(item.get("score") or 0.0),
                    text=str(item.get("text") or ""),
                    artifact=str(doc.get("artifact") or ""),
                    doc_metadata=dict(doc.get("doc_metadata") or {}),
                    previous_texts=[str(t) for t in (item.get("previous_texts") or [])],
                    next_texts=[str(t) for t in (item.get("next_texts") or [])],
                )
            )
        return out

    @staticmethod
    def _build_message_payload(
        question: str,
        context_chunks: list[ContextChunk],
        *,
        model: str,
        citations: bool,
        stream: bool,
    ) -> dict[str, Any]:
        if not question or not question.strip():
            raise ValueError("Question must not be empty.")
        context_lines: list[str] = []
        for idx, ch in enumerate(context_chunks, start=1):
            window = " ".join(" ".join([*ch.previous_texts, ch.text, *ch.next_texts]).split())
            context_lines.append(f"[{idx}] ({ch.artifact}) {window}")
        context_block = "\n".join(context_lines)
        user_content = (
            f"Context:\n{context_block}\n\nQuestion: {question.strip()}"
            if context_block
            else question.strip()
        )
        return {
            "model": model,
            "stream": stream,
            "messages": [{"role": "user", "content": user_content}],
            "system": {
                "text": (
                    "You are a strictly grounded local assistant. Answer ONLY from the provided "
                    "Context and cite artifact names."
                ),
                "citations": {"enabled": bool(citations)},
            },
        }

    def send_message(
        self,
        question: str,
        *,
        context_chunks: list[ContextChunk] | None = None,
        citations: bool = True,
    ) -> MessageResult:
        """POST /v1/messages — non-streaming grounded answer with citations."""
        body = self._build_message_payload(
            question,
            list(context_chunks or []),
            model=self.settings.model,
            citations=citations,
            stream=False,
        )
        data = self._request_json("POST", "/v1/messages", json=body)
        d = data if isinstance(data, dict) else {}
        texts: list[str] = []
        cites: list[dict[str, Any]] = []
        for block in d.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                texts.append(str(block.get("text") or ""))
                for c in block.get("citations") or []:
                    if isinstance(c, dict):
                        cites.append(c)
        return MessageResult(
            text="".join(texts),
            citations=cites,
            message_id=str(d["id"]) if d.get("id") is not None else None,
        )

    def stream_message(
        self,
        question: str,
        *,
        context_chunks: list[ContextChunk] | None = None,
        citations: bool = True,
        on_token: Callable[[str], None] | None = None,
    ) -> MessageResult:
        """POST /v1/messages (stream=true) — SSE token stream & citation collection."""
        endpoint = "/v1/messages"
        body = self._build_message_payload(
            question,
            list(context_chunks or []),
            model=self.settings.model,
            citations=citations,
            stream=True,
        )
        headers = self._headers()
        headers["Accept"] = "text/event-stream"

        tokens: list[str] = []
        cites: list[dict[str, Any]] = []
        message_id: str | None = None
        current_event: str | None = None
        data_lines: list[str] = []
        saw_stop = False

        def _dispatch(status_code: int) -> None:
            nonlocal message_id, current_event, saw_stop
            if not data_lines:
                current_event = None
                return
            raw = "\n".join(data_lines)
            data_lines.clear()
            ev_header = current_event
            current_event = None
            if not raw or raw == "[DONE]":
                return
            try:
                evt = json.loads(raw)
            except json.JSONDecodeError:
                raise PrivateGPTAPIError(
                    status_code, endpoint, f"Malformed SSE JSON frame: {self._redact(raw)[:120]}"
                ) from None
            if not isinstance(evt, dict):
                return
            ev_type = str(evt.get("type") or ev_header or "")
            if ev_type == "error":
                raise PrivateGPTAPIError(
                    status_code, endpoint, self._redact(str(evt.get("error") or evt.get("message") or "SSE error"))
                )
            if ev_type == "message_stop":
                saw_stop = True
            if ev_type == "message_start":
                msg_obj = evt.get("message")
                if isinstance(msg_obj, dict) and msg_obj.get("id") is not None:
                    message_id = str(msg_obj["id"])
            delta = evt.get("delta")
            if isinstance(delta, dict):
                dtype = delta.get("type")
                if dtype == "text_delta":
                    piece = delta.get("text")
                    if piece is not None:
                        s = str(piece)
                        if s:
                            tokens.append(s)
                            if on_token is not None:
                                on_token(s)
                    for c in delta.get("citations") or []:
                        if isinstance(c, dict):
                            cites.append(c)
                elif dtype == "citations_delta":
                    cit = delta.get("citation")
                    if isinstance(cit, dict):
                        cites.append(cit)
            for c in evt.get("citations") or []:
                if isinstance(c, dict):
                    cites.append(c)

        try:
            with self._client.stream("POST", endpoint, headers=headers, json=body) as resp:
                if not resp.is_success:
                    resp.read()
                    self._raise_for_response(resp, endpoint)
                ctype = resp.headers.get("content-type", "").lower()
                if "text/event-stream" not in ctype:
                    resp.read()
                    raise PrivateGPTAPIError(
                        resp.status_code,
                        endpoint,
                        f"Expected text/event-stream SSE response, got {ctype or 'unknown'}.",
                    )
                for raw_line in _iter_sse_lines(resp.iter_text()):
                    if raw_line == "":
                        _dispatch(resp.status_code)
                        continue
                    if raw_line.startswith(":"):
                        continue
                    if raw_line.startswith("event:"):
                        val = raw_line[6:]
                        if val.startswith(" "):
                            val = val[1:]
                        current_event = val.strip()
                        continue
                    if raw_line.startswith("data:"):
                        val = raw_line[5:]
                        if val.startswith(" "):
                            val = val[1:]
                        data_lines.append(val)
                _dispatch(resp.status_code)
                if not saw_stop:
                    raise PrivateGPTAPIError(
                        resp.status_code,
                        endpoint,
                        "Incomplete SSE stream: ended before message_stop event.",
                    )
        except httpx.HTTPError as exc:
            raise PrivateGPTAPIError(0, endpoint, self._redact(str(exc))) from None

        return MessageResult(text="".join(tokens), citations=cites, message_id=message_id)
