"""Capacity, memory type, and interface normalization helpers."""

from __future__ import annotations

import re
from typing import Any

CANONICAL_MEMORY_TYPES = {"eMMC", "eMCP", "UFS", "uMCP", "NAND", "LPDDR", "RAM"}


def normalize_memory_type(raw: Any, interface_hint: Any = None) -> str:
    """Map raw memory descriptions into canonical NOVANEX categories."""
    combined = f"{raw or ''} {interface_hint or ''}".strip().lower()
    if not combined:
        return ""
    if "umcp" in combined:
        return "uMCP"
    if "emcp" in combined:
        return "eMCP"
    if "emmc" in combined or "e.mmc" in combined or "e-mmc" in combined:
        return "eMMC"
    if "ufs" in combined:
        return "UFS"
    if "lpddr" in combined:
        return "LPDDR"
    if "nand" in combined or "slc" in combined or "mlc" in combined or "tlc" in combined or "qlc" in combined:
        return "NAND"
    if "dram" in combined or "sdram" in combined or "ram" in combined:
        return "RAM"
    return str(raw).strip()


def normalize_capacity(raw_capacity: Any, raw_unit: Any = None) -> tuple[float | None, str]:
    """Parse capacity values like '128GB', '64 GiB', '512 Gb', '256' into (numeric, unit)."""
    if raw_capacity is None or raw_capacity == "":
        return None, ""

    unit_str = str(raw_unit or "").strip()
    if isinstance(raw_capacity, (int, float)):
        val = float(raw_capacity)
        return val, _canonical_unit(unit_str)

    text = str(raw_capacity).strip()
    match = re.match(r"^(\d+(?:\.\d+)?)\s*([A-Za-z]+)?$", text)
    if not match:
        return None, _canonical_unit(unit_str)

    value = float(match.group(1))
    detected_unit = match.group(2) or unit_str
    return value, _canonical_unit(detected_unit)


def _canonical_unit(unit: str) -> str:
    if not unit:
        return ""
    u = unit.strip()
    lower = u.lower()
    if lower in ("tb", "tib"):
        return "TB"
    if lower in ("gb", "gib") and u != "Gb":
        return "GB"
    if u in ("Gb", "Gbit", "gbit") or lower in ("gbit", "gbps"):
        return "Gb"
    if lower in ("mb", "mib") and u != "Mb":
        return "MB"
    if u in ("Mb", "Mbit", "mbit") or lower == "mbit":
        return "Mb"
    if lower in ("kb", "kib"):
        return "KB"
    return u


def normalize_interface(raw_interface: Any, raw_version: Any = None, memory_type: str = "") -> tuple[str, str]:
    """Normalize interface name and version (e.g., ('UFS', '3.1'), ('eMMC', '5.1'))."""
    iface = str(raw_interface or "").strip()
    ver = str(raw_version or "").strip()

    if iface and not ver:
        m = re.match(r"^(eMMC|UFS|uMCP|eMCP|LPDDR|NAND|RAM)\s*[-_v]?\s*([0-9]+(?:\.[0-9]+)?[A-Za-z]?)$", iface, re.I)
        if m:
            iface = normalize_memory_type(m.group(1))
            ver = m.group(2).upper()

    if not iface and memory_type:
        iface = memory_type
    elif iface:
        normalized_mt = normalize_memory_type(iface)
        if normalized_mt in CANONICAL_MEMORY_TYPES:
            iface = normalized_mt

    return iface, ver
