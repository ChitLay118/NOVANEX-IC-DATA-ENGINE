"""Security, path safety, URL validation, and secret-masking utilities."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse


class SecurityError(ValueError):
    """Raised when a security policy check fails."""


def safe_resolve_path(base_dir: Path, target_path: str | Path) -> Path:
    """Resolve target_path strictly within base_dir to prevent path traversal."""
    base_resolved = base_dir.resolve()
    candidate = Path(target_path)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (base_resolved / candidate).resolve()
    try:
        resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise SecurityError(
            f"Unsafe path '{target_path}' escapes allowed base directory '{base_resolved}'."
        ) from exc
    return resolved


def sanitize_filename(name: str, fallback: str = "file") -> str:
    """Return a filesystem-safe filename preserving extensions."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip())
    cleaned = cleaned.strip("._")
    return cleaned or fallback


def validate_url(
    url: str,
    allowed_schemes: Iterable[str] = ("https", "http"),
    require_netloc: bool = True,
) -> bool:
    """Validate URL format, scheme, and absence of unsafe control characters."""
    if not url or not isinstance(url, str):
        return False
    url = url.strip()
    if any(ch in url for ch in ("\r", "\n", "\t", " ")):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {s.lower() for s in allowed_schemes}:
        return False
    if require_netloc and not parsed.netloc:
        return False
    return True


def enforce_file_size(path: Path, max_bytes: int) -> int:
    """Verify file exists and does not exceed max_bytes."""
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    size = path.stat().st_size
    if size > max_bytes:
        raise SecurityError(
            f"File '{path.name}' size ({size} bytes) exceeds maximum allowed ({max_bytes} bytes)."
        )
    return size


def mask_secrets(text: str) -> str:
    """Redact known environment tokens and bearer credentials from log text."""
    if not text:
        return text
    masked = text
    for env_key in ("GITHUB_TOKEN", "GH_TOKEN", "GEMINI_API_KEY", "API_KEY"):
        secret_val = os.environ.get(env_key, "").strip()
        if secret_val and len(secret_val) >= 4:
            masked = masked.replace(secret_val, "***REDACTED***")
    masked = re.sub(
        r"(Bearer\s+|token\s+)[A-Za-z0-9._\-+/=]{8,}",
        r"\1***REDACTED***",
        masked,
        flags=re.IGNORECASE,
    )
    return masked
