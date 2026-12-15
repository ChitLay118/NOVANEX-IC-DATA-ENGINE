"""Part number normalization and deterministic IC identifier generation."""

from __future__ import annotations

import hashlib
import re
from typing import Any


def normalize_part_number(raw: Any) -> str:
    """Canonicalize an IC part number (uppercase, collapsed whitespace, standardized hyphens)."""
    if raw is None:
        return ""
    text = str(raw).strip().upper()
    # Collapse spaces around hyphens and remove internal whitespace
    text = re.sub(r"\s*-\s*", "-", text)
    text = re.sub(r"\s+", "", text)
    # Strip trailing punctuation noise
    text = text.strip(",.;:/\\")
    return text


def parse_alternate_part_numbers(raw: Any, primary_part: str = "") -> list[str]:
    """Normalize a list or delimited string of alternate/marking part numbers."""
    if not raw:
        return []
    if isinstance(raw, str):
        items = re.split(r"[;,|\n]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x) for x in raw]
    else:
        items = [str(raw)]

    primary_norm = normalize_part_number(primary_part)
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        norm = normalize_part_number(item)
        if norm and norm != primary_norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def infer_manufacturer_from_part_number(part_number: str) -> str | None:
    """Conservative prefix hint only when manufacturer is missing."""
    pn = normalize_part_number(part_number)
    if not pn:
        return None
    if pn.startswith(("KLM", "KMQ", "KLU", "KMD", "KM3", "K3L", "K4U", "K9")):
        return "Samsung Semiconductor"
    if pn.startswith(("H9", "H26", "H28", "HN8", "H58", "H54")):
        return "SK hynix"
    if pn.startswith(("MT29", "MTFC", "MT53", "MT62", "MT68", "JZ")):
        return "Micron"
    if pn.startswith(("THGB", "THGA", "THG", "TC58")):
        return "Kioxia"
    if pn.startswith(("SDIN", "SDUN")):
        return "Western Digital / SanDisk"
    if pn.startswith(("EMMC", "OM")):
        return "Kingston"
    if pn.startswith(("YMN", "YME", "YMU")):
        return "YMTC"
    return None


def make_ic_id(manufacturer: str, part_number: str) -> str:
    """Create a stable deterministic ID from canonical manufacturer + part number."""
    key = f"{manufacturer.strip().lower()}::{normalize_part_number(part_number)}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"ic_{digest}"
