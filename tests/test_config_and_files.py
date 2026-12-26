import os
from pathlib import Path
import pytest

from privategpt_rag.config import ConfigError, load_settings
from privategpt_rag.files import UnsafePathError, collect_safe_files, resolve_safe_file


def test_load_settings_defaults_and_non_mutating_dotenv(monkeypatch, tmp_path):
    for key in [
        "RAG_ENV_FILE",
        "PGPT_BASE_URL",
        "PGPT_AUTH_HEADER",
        "PGPT_DEFAULT_COLLECTION",
        "PGPT_VAULT_DIR",
        "PGPT_TIMEOUT_SECONDS",
        "PGPT_MAX_UPLOAD_MB",
    ]:
        monkeypatch.delenv(key, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text("PGPT_BASE_URL=http://127.0.0.1:8080/\nPGPT_TIMEOUT_SECONDS=40\n", encoding="utf-8")
    settings = load_settings(env_file=env_file)
    assert settings.base_url == "http://127.0.0.1:8080"
    assert settings.timeout_seconds == 40.0
    assert settings.auth_header is None
    assert "PGPT_TIMEOUT_SECONDS" not in os.environ

    example = load_settings(env_file=Path(".env.example"))
    assert example.auth_header is None


@pytest.mark.parametrize(
    ("key", "value", "match"),
    [
        ("PGPT_BASE_URL", "ftp://127.0.0.1:8080", "PGPT_BASE_URL"),
        ("PGPT_BASE_URL", "http://user:pass@127.0.0.1:8080", "PGPT_BASE_URL"),
        ("PGPT_BASE_URL", "http://:8080", "PGPT_BASE_URL"),
        ("PGPT_TIMEOUT_SECONDS", "0", "PGPT_TIMEOUT_SECONDS"),
        ("PGPT_MAX_UPLOAD_MB", "inf", "PGPT_MAX_UPLOAD_MB"),
    ],
)
def test_load_settings_rejects_invalid_values(monkeypatch, tmp_path, key, value, match):
    monkeypatch.setenv(key, value)
    with pytest.raises(ConfigError, match=match):
        load_settings(env_file=tmp_path / ".env.missing")


def test_file_safety_guards_traversal_symlink_loop_and_size(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("SECRET", encoding="utf-8")

    with pytest.raises(UnsafePathError):
        resolve_safe_file(vault / ".." / "outside.md", vault, max_bytes=1024)

    ok = vault / "policy.md"
    ok.write_text("# Policy\nHIPAA-SEC-04\n", encoding="utf-8")
    (vault / "alias.md").symlink_to(ok)
    assert [p.name for p in collect_safe_files(vault, max_bytes=1024)] == ["policy.md"]

    # Size limit, empty file, hidden file, disallowed ext
    big = vault / "big.txt"
    big.write_text("x" * 2048, encoding="utf-8")
    with pytest.raises(UnsafePathError, match="size"):
        resolve_safe_file(big, vault, max_bytes=1024)
    big.unlink()

    empty = vault / "empty.md"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(UnsafePathError, match="empty"):
        resolve_safe_file(empty, vault, max_bytes=1024)
    empty.unlink()

    hidden = vault / ".secret.md"
    hidden.write_text("hidden", encoding="utf-8")
    with pytest.raises(UnsafePathError, match="Hidden"):
        resolve_safe_file(hidden, vault, max_bytes=1024)
    hidden.unlink()

    bad_ext = vault / "run.exe"
    bad_ext.write_bytes(b"MZ")
    with pytest.raises(UnsafePathError, match="extension"):
        resolve_safe_file(bad_ext, vault, max_bytes=1024)
    bad_ext.unlink()

    # Broken escaping symlink must raise UnsafePathError in collect_safe_files
    dangling = vault / "dangling.md"
    dangling.symlink_to(tmp_path / "nonexistent_outside.md")
    with pytest.raises(UnsafePathError):
        collect_safe_files(vault, max_bytes=1024)
    dangling.unlink()

    loop_a = vault / "a.md"
    loop_b = vault / "b.md"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    with pytest.raises(UnsafePathError, match="symlink"):
        resolve_safe_file(loop_a, vault, max_bytes=1024)
