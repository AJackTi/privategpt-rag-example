"""Path-safe vault file validation for PrivateGPT artifact ingestion."""

from __future__ import annotations

import errno
from pathlib import Path

ALLOWED_EXTENSIONS = frozenset({".md", ".txt", ".pdf"})


class UnsafePathError(ValueError):
    """Raised when a vault document violates containment, symlink, extension, or size rules."""


def _safe_resolve(path: Path, *, strict: bool = False) -> Path:
    try:
        return path.resolve(strict=strict)
    except RuntimeError as exc:
        raise UnsafePathError(f"Circular symlink detected for {path}: {exc}") from None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UnsafePathError(f"Circular symlink detected for {path}: {exc}") from None
        raise


def resolve_safe_file(path: Path, base_dir: Path, max_bytes: int) -> Path:
    """Validate that `path` resolves inside `base_dir`, has an allowed type, and fits `max_bytes`."""
    base_resolved = _safe_resolve(base_dir, strict=True)
    try:
        resolved = _safe_resolve(path, strict=True)
    except FileNotFoundError:
        candidate = _safe_resolve(path, strict=False)
        if not candidate.is_relative_to(base_resolved):
            raise UnsafePathError(f"Path {path} resolves outside allowed directory {base_dir}.") from None
        raise FileNotFoundError(f"Vault file not found: {path}") from None

    if not resolved.is_relative_to(base_resolved):
        raise UnsafePathError(f"Path {path} resolves outside allowed directory {base_dir}.")
    if not resolved.is_file():
        raise FileNotFoundError(f"Vault file not found: {path}")

    rel_parts = resolved.relative_to(base_resolved).parts
    if any(part.startswith(".") for part in rel_parts):
        raise UnsafePathError(f"Hidden files are not permitted: {path}")
    if resolved.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise UnsafePathError(
            f"Unsupported extension {resolved.suffix!r} for {path}. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}."
        )
    size = resolved.stat().st_size
    if size == 0:
        raise UnsafePathError(f"File is empty: {path}")
    if size > max_bytes:
        raise UnsafePathError(f"File {path.name} exceeds max upload size ({size} > {max_bytes} bytes).")
    return resolved


def collect_safe_files(vault_dir: Path, max_bytes: int) -> list[Path]:
    """Collect deduplicated, validated vault files under `vault_dir`."""
    if not vault_dir.exists() or not vault_dir.is_dir():
        raise FileNotFoundError(f"Vault directory not found: {vault_dir}")

    base_resolved = _safe_resolve(vault_dir, strict=True)
    collected: list[Path] = []
    seen: set[Path] = set()

    for entry in sorted(vault_dir.rglob("*")):
        rel_parts = entry.relative_to(vault_dir).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        if entry.is_dir() and not entry.is_symlink():
            continue
        if entry.suffix.lower() not in ALLOWED_EXTENSIONS:
            continue

        try:
            resolved = _safe_resolve(entry, strict=True)
        except FileNotFoundError:
            candidate = _safe_resolve(entry, strict=False)
            if not candidate.is_relative_to(base_resolved):
                raise UnsafePathError(f"Path {entry} resolves outside allowed directory {vault_dir}.") from None
            continue
        if not resolved.is_relative_to(base_resolved):
            raise UnsafePathError(f"Path {entry} resolves outside allowed directory {vault_dir}.")
        if not resolved.is_file() or resolved in seen:
            continue
        resolved_rel = resolved.relative_to(base_resolved)
        if any(part.startswith(".") for part in resolved_rel.parts):
            continue
        if resolved.suffix.lower() not in ALLOWED_EXTENSIONS:
            continue

        validated = resolve_safe_file(resolved, base_resolved, max_bytes=max_bytes)
        seen.add(validated)
        collected.append(validated)
    return collected
