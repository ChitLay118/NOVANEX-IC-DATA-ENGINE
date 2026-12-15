"""Manufacturer and smartphone brand canonicalization."""

from __future__ import annotations

import hashlib
import re
from typing import Any

IC_MANUFACTURER_ALIASES: dict[str, str] = {
    "samsung": "Samsung Semiconductor",
    "samsung electronics": "Samsung Semiconductor",
    "samsung semiconductor": "Samsung Semiconductor",
    "sec": "Samsung Semiconductor",
    "sk hynix": "SK hynix",
    "skhynix": "SK hynix",
    "hynix": "SK hynix",
    "micron": "Micron",
    "micron technology": "Micron",
    "kioxia": "Kioxia",
    "kioxia corporation": "Kioxia",
    "toshiba": "Kioxia",
    "toshiba memory": "Kioxia",
    "western digital": "Western Digital / SanDisk",
    "wd": "Western Digital / SanDisk",
    "sandisk": "Western Digital / SanDisk",
    "western digital / sandisk": "Western Digital / SanDisk",
    "kingston": "Kingston",
    "kingston technology": "Kingston",
    "ymtc": "YMTC",
    "yangtze memory": "YMTC",
    "yangtze memory technologies": "YMTC",
    "winbond": "Winbond",
    "macronix": "Macronix",
    "gigadevice": "GigaDevice",
    "nanya": "Nanya",
    "nanya technology": "Nanya",
}

PHONE_BRAND_ALIASES: dict[str, str] = {
    "samsung": "Samsung",
    "xiaomi": "Xiaomi",
    "redmi": "Redmi",
    "poco": "POCO",
    "oppo": "OPPO",
    "realme": "Realme",
    "vivo": "Vivo",
    "iqoo": "iQOO",
    "oneplus": "OnePlus",
    "one plus": "OnePlus",
    "huawei": "Huawei",
    "honor": "Honor",
    "tecno": "Tecno",
    "infinix": "Infinix",
    "itel": "itel",
    "motorola": "Motorola",
    "moto": "Motorola",
    "lenovo": "Lenovo",
    "nokia": "Nokia",
    "hmd": "Nokia",
    "google": "Google Pixel",
    "google pixel": "Google Pixel",
    "pixel": "Google Pixel",
    "sony": "Sony",
    "sony xperia": "Sony",
    "asus": "ASUS",
    "rog": "ASUS",
    "zte": "ZTE",
    "nubia": "ZTE",
}


def normalize_ic_manufacturer(raw: Any) -> str:
    """Normalize semiconductor IC manufacturer name."""
    if raw is None:
        return "Other"
    cleaned = re.sub(r"\s+", " ", str(raw).strip())
    if not cleaned:
        return "Other"
    key = cleaned.lower()
    if key in IC_MANUFACTURER_ALIASES:
        return IC_MANUFACTURER_ALIASES[key]
    for alias, canonical in IC_MANUFACTURER_ALIASES.items():
        if alias in key:
            return canonical
    return cleaned


def normalize_phone_brand(raw: Any) -> str:
    """Normalize smartphone manufacturer/brand name."""
    if raw is None:
        return "Other"
    cleaned = re.sub(r"\s+", " ", str(raw).strip())
    if not cleaned:
        return "Other"
    key = cleaned.lower()
    if key in PHONE_BRAND_ALIASES:
        return PHONE_BRAND_ALIASES[key]
    for alias, canonical in PHONE_BRAND_ALIASES.items():
        if key.startswith(alias):
            return canonical
    return cleaned


def make_manufacturer_id(canonical_name: str) -> str:
    digest = hashlib.sha256(canonical_name.strip().lower().encode("utf-8")).hexdigest()[:12]
    return f"mfr_{digest}"
