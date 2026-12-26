from pathlib import Path
import yaml


def test_settings_local_yaml_is_offline_local_qdrant_and_secret_free():
    raw = Path("settings-local.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    assert data["server"]["port"] == 8080
    assert data["server"]["network"]["offline_mode"] is True
    assert data["vectorstore"]["database"] == "qdrant"
    assert data["vectorstore"]["multitenancy"] == "logical"
    assert data["chat"]["allow_generate_citations"] is True
    assert "sk-" not in raw
    assert "0.0.0.0" not in raw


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
