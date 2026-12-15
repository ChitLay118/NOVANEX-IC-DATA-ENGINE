"""Smartphone device model, configuration, and identifier normalization."""

from __future__ import annotations

import hashlib
import re
from typing import Any


def normalize_model_name(raw: Any) -> str:
    if raw is None:
        return ""
    return re.sub(r"\s+", " ", str(raw).strip())


def normalize_model_number(raw: Any) -> str:
    if raw is None:
        return ""
    return re.sub(r"\s+", "", str(raw).strip().upper())


def normalize_codename(raw: Any) -> str:
    if raw is None:
        return ""
    return re.sub(r"\s+", "_", str(raw).strip().lower())


def normalize_config_list(raw: Any) -> list[str]:
    """Normalize RAM or storage configurations into a sorted unique list."""
    if not raw:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[,;/|]+", raw) if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(p).strip() for p in raw if str(p).strip()]
    else:
        parts = [str(raw).strip()]
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        cleaned = re.sub(r"\s+", "", p).upper()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def normalize_release_year(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    match = re.search(r"(20\d{2}|199\d)", str(raw))
    if match:
        return int(match.group(1))
    return None


def make_device_id(brand: str, model_name: str, model_number: str = "") -> str:
    key = f"{brand.strip().lower()}::{normalize_model_name(model_name).lower()}::{normalize_model_number(model_number).lower()}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"dev_{digest}"
