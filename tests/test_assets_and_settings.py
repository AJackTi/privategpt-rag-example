from pathlib import Path
import yaml


def test_settings_local_yaml_is_offline_local_qdrant_and_secret_free():
    raw = Path("settings-local.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    assert data["server"]["port"] == 8080
    assert data["server"]["network"]["offline_mode"] is True
    assert data["vectorstore"]["database"] == "qdrant"
    assert data["vectorstore"]["multitenancy"] == "logical"
    assert data["qdrant"]["url"] is None
    # Literal loopback URLs: an environment override could send data to a remote host
    assert data["openai"]["api_base"] == "http://127.0.0.1:11434/v1"
    assert data["openai"]["embedding_api_base"] == "http://127.0.0.1:11434/v1"
    assert data["qdrant"]["path"] == "local_data/qdrant"
    assert data["chat"]["allow_generate_citations"] is True
    # When auto_discover_models is false, models must register both default LLM and embedding models
    if not data["llm"].get("auto_discover_models") or not data["embedding"].get("auto_discover_models"):
        names = {m["name"] for m in (data.get("models") or [])}
        assert data["llm"]["default_model"] in names
        assert data["embedding"]["default_model"] in names
    assert "sk-" not in raw
    assert "0.0.0.0" not in raw

    readme_en = Path("README.md").read_text(encoding="utf-8")
    readme_vi = Path("README.vi.md").read_text(encoding="utf-8")
    assert "--host 127.0.0.1" in readme_en and "--extra core" in readme_en
    assert "--host 127.0.0.1" in readme_vi and "--extra core" in readme_vi


def test_aegis_health_vault_docs_exist():
    expected = {
        "hipaa_access_policy.md": "HIPAA-SEC-04",
        "triage_protocol.md": "TRIAGE-RED",
        "lab_specimen_guide.md": "LAB-COLD-2C",
        "pharmacy_formulary.md": "FORM-2026",
    }
    for name, marker in expected.items():
        path = Path("data/vault") / name
        assert path.is_file()
        text = path.read_text(encoding="utf-8")
        assert marker in text and len(text) > 220
