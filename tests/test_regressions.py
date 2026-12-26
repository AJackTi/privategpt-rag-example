"""Regression tests for offline guards, proxy handling, SSE parsing and artifact identity."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from privategpt_rag import cli
from privategpt_rag.client import PrivateGPTAPIError, PrivateGPTClient
from privategpt_rag.config import ConfigError, Settings, load_settings
from privategpt_rag.mock_server import MockPrivateGPTServer

STOP = 'data: {"type":"message_stop"}\n\n'


def _delta(text: str) -> str:
    event = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _stream(*chunks: bytes) -> str:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=iter(chunks), headers={"content-type": "text/event-stream"})

    settings = Settings()
    http_client = httpx.Client(base_url=settings.base_url, transport=httpx.MockTransport(handler))
    return PrivateGPTClient(settings, http_client=http_client).stream_message("q").text


@pytest.fixture
def proxy_hits(monkeypatch):
    """Point every proxy variable at a local server that records what it receives."""
    hits: list[str] = []

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            hits.append(self.path)
            self.send_response(502)
            self.end_headers()

        do_POST = do_GET

    server = HTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{server.server_port}")
    yield hits
    server.shutdown()
    server.server_close()


def test_loopback_requests_bypass_the_environment_proxy(proxy_hits):
    with MockPrivateGPTServer() as srv, PrivateGPTClient(Settings(base_url=srv.base_url)) as client:
        assert client.health() == "ok"
    assert proxy_hits == []


def test_remote_requests_keep_the_environment_proxy(proxy_hits):
    settings = Settings(base_url="http://pgpt.example.com", offline_mode=False)
    with PrivateGPTClient(settings) as client, pytest.raises(PrivateGPTAPIError, match="502"):
        client.health()
    assert proxy_hits == ["http://pgpt.example.com/health"]


def test_demo_fails_when_a_connection_leaves_the_mock_server(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("RAG_ENV_FILE", str(tmp_path / ".env.missing"))
    original = PrivateGPTClient.health

    with MockPrivateGPTServer() as other:

        def leaking_health(self):
            httpx.get(f"{other.base_url}/health", trust_env=False)
            return original(self)

        monkeypatch.setattr(PrivateGPTClient, "health", leaking_health)
        assert cli.main(["demo-offline"]) == 1
    assert "Zero-Egress Check -> FAILED" in capsys.readouterr().err


@pytest.mark.parametrize("url", ["https://cloud.example.com", "http://192.168.1.5:8080", "http://127.0.0.1.example.com"])
def test_offline_mode_refuses_remote_hosts(monkeypatch, tmp_path, url):
    missing = tmp_path / ".env.missing"
    monkeypatch.setenv("PGPT_BASE_URL", url)
    monkeypatch.delenv("PGPT_OFFLINE_MODE", raising=False)
    with pytest.raises(ConfigError, match="PGPT_OFFLINE_MODE"):
        load_settings(env_file=missing)
    monkeypatch.setenv("PGPT_OFFLINE_MODE", "false")
    assert load_settings(env_file=missing).base_url == url
    monkeypatch.setenv("PGPT_OFFLINE_MODE", "maybe")
    with pytest.raises(ConfigError, match="PGPT_OFFLINE_MODE"):
        load_settings(env_file=missing)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080", "http://localhost:8080", "http://[::1]:8080"])
def test_offline_mode_allows_loopback_hosts(url):
    assert Settings(base_url=url).base_url == url


@pytest.mark.parametrize("url", ["http://admin:hunter2@127.0.0.1", "http://127.0.0.1:hunter2", "http://[hunter2"])
def test_invalid_base_url_is_a_config_error_that_does_not_echo_the_value(url):
    with pytest.raises(ConfigError) as exc_info:
        Settings(base_url=url)
    assert "hunter2" not in str(exc_info.value)


@pytest.mark.parametrize("body", ["", _delta("Do NOT give")])
def test_truncated_stream_raises(body):
    with pytest.raises(PrivateGPTAPIError, match="message_stop"):
        _stream(body.encode())


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85"])
def test_stream_keeps_unicode_line_separators_inside_json(separator):
    assert _stream((_delta(f"a{separator}b") + STOP).encode()) == f"a{separator}b"


@pytest.mark.parametrize("eol", ["\n", "\r\n", "\r"])
def test_stream_accepts_every_sse_line_ending_split_anywhere(eol):
    raw = (_delta("one ") + _delta("two") + STOP).replace("\n", eol).encode()
    assert _stream(*(raw[i : i + 1] for i in range(len(raw)))) == "one two"


def test_same_named_files_become_separate_artifacts(tmp_path):
    for name in ("x/readme.md", "y/readme.md", "x/readme.txt"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(name, encoding="utf-8")
    with MockPrivateGPTServer() as srv, PrivateGPTClient(Settings(base_url=srv.base_url)) as client:
        for path in sorted(tmp_path.rglob("readme.*")):
            client.ingest_file("docs", path, base_dir=tmp_path)
        assert [a.artifact for a in client.list_artifacts("docs")] == ["x/readme.md", "x/readme.txt", "y/readme.md"]


def test_artifact_filter_stays_inside_the_default_collection():
    with MockPrivateGPTServer() as srv, PrivateGPTClient(Settings(base_url=srv.base_url)) as client:
        client.ingest_text("clinical_vault", "notes", "aspirin clinical", file_name="notes.md")
        client.ingest_text("pharmacy_vault", "notes", "aspirin restricted", file_name="notes.md")
        assert [h.text for h in client.search("aspirin", artifacts=["notes"])] == ["aspirin clinical"]
        with pytest.raises(ValueError, match="artifacts"):
            client.search("aspirin", artifacts=["  "])
