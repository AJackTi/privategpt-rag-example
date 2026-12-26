import json
import httpx
import pytest

from privategpt_rag.client import PrivateGPTAPIError, PrivateGPTClient
from privategpt_rag.config import Settings


def _make_client(handler, auth_header: str | None = "Basic c2VjcmV0OmtleQ=="):
    settings = Settings(base_url="http://127.0.0.1:8080", auth_header=auth_header)
    http_client = httpx.Client(base_url=settings.base_url, transport=httpx.MockTransport(handler))
    return PrivateGPTClient(settings, http_client=http_client)


def test_health_ingest_list_search_expand_messages_and_delete():
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path != "/health":
            seen_auth.append(request.headers.get("Authorization", ""))
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/v1/artifacts/ingest":
            body = json.loads(request.content.decode())
            assert body["collection"] == "clinical_vault"
            assert body["artifact"] == "hipaa_access_policy"
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "model": "private-gpt",
                    "data": [
                        {
                            "object": "ingest.document",
                            "artifact": "hipaa_access_policy",
                            "doc_metadata": {"file_name": "hipaa_access_policy.md"},
                        }
                    ],
                },
            )
        if path == "/v1/artifacts/list":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "model": "private-gpt",
                    "data": [
                        {
                            "object": "ingest.document",
                            "artifact": "hipaa_access_policy",
                            "doc_metadata": {"file_name": "hipaa_access_policy.md"},
                        }
                    ],
                },
            )
        if path == "/v1/primitives/search":
            body = json.loads(request.content.decode())
            assert body["type"] == "semantic_search"
            assert body["expand"] is True
            assert body["context_filter"]["collection"] == "clinical_vault"
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "model": "private-gpt",
                    "data": [
                        {
                            "object": "context.chunk",
                            "score": 0.92,
                            "document": {
                                "object": "ingest.document",
                                "artifact": "hipaa_access_policy",
                                "doc_metadata": {"file_name": "hipaa_access_policy.md"},
                            },
                            "text": "HIPAA-SEC-04 requires 15-minute idle session lock.",
                            "previous_texts": ["# Aegis Health HIPAA Policy"],
                            "next_texts": ["All PHI is encrypted with AES-256-GCM."],
                        }
                    ],
                },
            )
        if path == "/v1/messages":
            body = json.loads(request.content.decode())
            assert body["system"]["citations"]["enabled"] is True
            if body.get("stream"):
                sse = (
                    'event: content_block_delta\n'
                    'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"HIPAA-SEC-04 locks idle sessions "}}\n\n'
                    'event: content_block_delta\n'
                    'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"after 15 minutes."}}\n\n'
                    'event: message_stop\n'
                    'data: {"type":"message_stop","citations":[{"artifact":"hipaa_access_policy","quote":"15-minute idle lock"}]}\n\n'
                )
                return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
            return httpx.Response(
                200,
                json={
                    "id": "msg-1",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "text",
                            "text": "HIPAA-SEC-04 requires a 15-minute idle lock.",
                            "citations": [{"artifact": "hipaa_access_policy", "quote": "15-minute idle lock"}],
                        }
                    ],
                },
            )
        if path == "/v1/artifacts/delete":
            body = json.loads(request.content.decode())
            assert body == {"collection": "clinical_vault", "artifact": "hipaa_access_policy"}
            return httpx.Response(204)
        return httpx.Response(404)

    with _make_client(handler) as client:
        assert client.health() == "ok"
        ing = client.ingest_text("clinical_vault", "hipaa_access_policy", "HIPAA-SEC-04 ...", file_name="hipaa_access_policy.md")
        assert ing[0].artifact == "hipaa_access_policy"
        listed = client.list_artifacts("clinical_vault")
        assert len(listed) == 1
        chunks = client.search("HIPAA-SEC-04", collection="clinical_vault", expand=True)
        assert chunks[0].previous_texts == ["# Aegis Health HIPAA Policy"]
        assert chunks[0].next_texts == ["All PHI is encrypted with AES-256-GCM."]

        msg = client.send_message("What is HIPAA-SEC-04?", context_chunks=chunks, citations=True)
        assert "15-minute" in msg.text and len(msg.citations) == 1

        toks: list[str] = []
        smsg = client.stream_message("What is HIPAA-SEC-04?", context_chunks=chunks, on_token=toks.append)
        assert "".join(toks) == "HIPAA-SEC-04 locks idle sessions after 15 minutes."
        assert len(smsg.citations) == 1

        assert client.delete_artifact("clinical_vault", "hipaa_access_policy") is True

    assert all(h == "Basic c2VjcmV0OmtleQ==" for h in seen_auth)


def test_errors_redact_credentials_and_validate_inputs():
    secret = "Basic c2VjcmV0LXRva2VuLTEyMw=="

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/artifacts/list":
            return httpx.Response(401, json={"detail": f"Unauthorized {secret}"})
        return httpx.Response(200, text="<html>Oops</html>")

    with _make_client(handler, auth_header=secret) as client:
        with pytest.raises(PrivateGPTAPIError) as exc_info:
            client.list_artifacts("clinical_vault")
        assert "c2VjcmV0LXRva2VuLTEyMw==" not in str(exc_info.value)

        with pytest.raises(PrivateGPTAPIError, match="JSON"):
            client.health()

        with pytest.raises(ValueError, match="search_type"):
            client.search("test", search_type="invalid")
