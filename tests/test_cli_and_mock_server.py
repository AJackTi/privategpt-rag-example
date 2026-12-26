import socket
import pytest

from privategpt_rag.cli import main
from privategpt_rag.mock_server import MockPrivateGPTServer


def test_mock_server_binds_loopback_and_closes_on_error():
    with pytest.raises(ValueError, match="127.0.0.1"):
        MockPrivateGPTServer(host="0.0.0.0")
    port = 0
    with pytest.raises(RuntimeError, match="boom"):
        with MockPrivateGPTServer() as srv:
            assert srv.host == "127.0.0.1"
            port = srv.port
            raise RuntimeError("boom")
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1)


def test_cli_demo_offline_proves_collection_isolation_and_window_expansion(monkeypatch, tmp_path, capsys):
    for key in ["RAG_ENV_FILE", "PGPT_BASE_URL", "PGPT_AUTH_HEADER", "PGPT_DEFAULT_COLLECTION", "PGPT_VAULT_DIR"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RAG_ENV_FILE", str(tmp_path / ".env.missing"))

    assert main(["demo-offline"]) == 0
    out = capsys.readouterr().out
    assert "ok" in out.lower()
    assert "clinical_vault" in out
    assert "pharmacy_vault" in out
    assert "HIPAA-SEC-04" in out
    assert "previous_texts=1, next_texts=1" in out
    assert "0 hit(s)" in out  # proves pharmacy_vault doc does NOT leak into clinical_vault!
    assert "remaining in pharmacy_vault=0" in out
    assert "all to the mock at 127.0.0.1:" in out

    with MockPrivateGPTServer() as srv:
        monkeypatch.setenv("PGPT_BASE_URL", srv.base_url)
        assert main(["health"]) == 0
        assert "ok" in capsys.readouterr().out.lower()

        assert main(["ingest", "--collection", "clinical_vault", "--file", "data/vault/hipaa_access_policy.md"]) == 0
        capsys.readouterr()

        assert main(["list", "--collection", "clinical_vault"]) == 0
        assert "hipaa_access_policy" in capsys.readouterr().out

        assert main(["search", "HIPAA-SEC-04", "--collection", "clinical_vault", "--expand"]) == 0
        assert "15-minute" in capsys.readouterr().out

        assert main(["ask", "What is HIPAA-SEC-04?", "--collection", "clinical_vault", "--stream"]) == 0
        assert "15-minute" in capsys.readouterr().out

        assert main(["delete", "--collection", "clinical_vault", "--artifact", "hipaa_access_policy.md"]) == 0
        capsys.readouterr()

        assert main(["search", "   "]) != 0
        assert "empty" in capsys.readouterr().err.lower()
