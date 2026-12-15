"""Unified record normalizer mapping raw payloads into canonical NOVANEX schemas."""

from __future__ import annotations

import hashlib
from typing import Any

from src.normalizers.capacity import normalize_capacity, normalize_interface, normalize_memory_type
from src.normalizers.manufacturer import normalize_ic_manufacturer, normalize_phone_brand
from src.normalizers.part_number import (
    infer_manufacturer_from_part_number,
    make_ic_id,
    normalize_part_number,
    parse_alternate_part_numbers,
)
from src.normalizers.smartphone import (
    make_device_id,
    normalize_codename,
    normalize_config_list,
    normalize_model_name,
    normalize_model_number,
    normalize_release_year,
)
from src.utils.atomic import utc_now_iso


def _safe_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(float(str(val).strip()))
    except (ValueError, TypeError):
        return None


def _pick(raw: dict[str, Any], *keys: str, default: Any = None) -> Any:
    lowered = {str(k).lower(): v for k, v in raw.items()}
    for key in keys:
        if key in raw and raw[key] not in (None, ""):
            return raw[key]
        lk = key.lower()
        if lk in lowered and lowered[lk] not in (None, ""):
            return lowered[lk]
    return default


class RecordNormalizer:
    """Transforms raw source records into canonical NOVANEX entities preserving source attribution."""

    def normalize_bundle(self, raw_bundle: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
        return {
            "integrated_circuits": [
                self.normalize_ic(r) for r in raw_bundle.get("integrated_circuits", []) if isinstance(r, dict)
            ],
            "smartphone_devices": [
                self.normalize_smartphone(r) for r in raw_bundle.get("smartphone_devices", []) if isinstance(r, dict)
            ],
            "motherboard_revisions": [
                self.normalize_motherboard(r) for r in raw_bundle.get("motherboard_revisions", []) if isinstance(r, dict)
            ],
            "device_ic_relationships": [
                self.normalize_relationship(r)
                for r in raw_bundle.get("device_ic_relationships", [])
                if isinstance(r, dict)
            ],
            "datasheets": [
                self.normalize_datasheet(r) for r in raw_bundle.get("datasheets", []) if isinstance(r, dict)
            ],
            "bga_pinout_references": [
                self.normalize_bga_pinout(r)
                for r in raw_bundle.get("bga_pinout_references", [])
                if isinstance(r, dict)
            ],
            "ic_cross_references": [
                self.normalize_cross_reference(r)
                for r in raw_bundle.get("ic_cross_references", [])
                if isinstance(r, dict)
            ],
        }

    def normalize_ic(self, raw: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        part_number = normalize_part_number(_pick(raw, "part_number", "part", "ic_part", "model", default=""))
        raw_mfr = _pick(raw, "manufacturer", "vendor", "maker", "brand", default="")
        if not raw_mfr and part_number:
            raw_mfr = infer_manufacturer_from_part_number(part_number) or "Other"
        manufacturer = normalize_ic_manufacturer(raw_mfr)
        ic_id = str(_pick(raw, "ic_id", default="")) or make_ic_id(manufacturer, part_number)

        memory_type = normalize_memory_type(
            _pick(raw, "memory_type", "type", "category", default=""),
            _pick(raw, "interface", "bus_interface", default=""),
        )
        capacity, capacity_unit = normalize_capacity(
            _pick(raw, "capacity", "density", "size"),
            _pick(raw, "capacity_unit", "unit"),
        )
        interface, interface_version = normalize_interface(
            _pick(raw, "interface", "bus_interface", default=""),
            _pick(raw, "interface_version", "version", "standard_version", default=""),
            memory_type=memory_type,
        )
        alternates = parse_alternate_part_numbers(
            _pick(raw, "alternate_part_numbers", "alternates", "marking", "aliases"),
            primary_part=part_number,
        )
        source_id = str(_pick(raw, "source_id", "_source_id", default="manual_import"))
        source_ids = list(_pick(raw, "source_ids", default=[]) or [])
        if source_id and source_id not in source_ids:
            source_ids.append(source_id)

        evidence_type = str(_pick(raw, "evidence_type", "_evidence_type", default="COMMUNITY_CONTRIBUTION"))
        source_record_entry = {
            "source_id": source_id,
            "source_name": str(_pick(raw, "_source_name", default=source_id)),
            "source_url": str(_pick(raw, "source_url", "_source_url", default="")),
            "evidence_type": evidence_type,
            "observed_at": now,
            "raw_payload": {k: v for k, v in raw.items() if not str(k).startswith("_")},
        }

        return {
            "ic_id": ic_id,
            "manufacturer": manufacturer,
            "part_number": part_number,
            "alternate_part_numbers": alternates,
            "memory_type": memory_type,
            "capacity": capacity,
            "capacity_unit": capacity_unit,
            "interface": interface,
            "interface_version": interface_version,
            "package_type": str(_pick(raw, "package_type", "package", default="")).strip(),
            "package_dimensions": str(_pick(raw, "package_dimensions", "dimensions", default="")).strip(),
            "pin_count": _safe_int(_pick(raw, "pin_count", "pins", "balls")),
            "voltage": str(_pick(raw, "voltage", "vcc", "operating_voltage", default="")).strip(),
            "speed_information": str(_pick(raw, "speed_information", "speed", "bandwidth", default="")).strip(),
            "datasheet_url": str(_pick(raw, "datasheet_url", "datasheet", default="")).strip(),
            "product_status": str(_pick(raw, "product_status", "status", default="")).strip(),
            "source_ids": source_ids,
            "source_records": [source_record_entry],
            "verification_status": str(_pick(raw, "verification_status", default="UNVERIFIED")).upper(),
            "evidence_type": evidence_type,
            "confidence_score": 0.0,
            "first_seen": str(_pick(raw, "first_seen", default=now)),
            "last_updated": now,
        }

    def normalize_smartphone(self, raw: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        brand = normalize_phone_brand(_pick(raw, "brand", "oem", "manufacturer", default="Other"))
        model_name = normalize_model_name(_pick(raw, "model_name", "model", "device_name", default=""))
        model_number = normalize_model_number(_pick(raw, "model_number", "sku", "model_code", default=""))
        codename = normalize_codename(_pick(raw, "codename", "device_codename", "code", default=""))
        device_id = str(_pick(raw, "device_id", default="")) or make_device_id(brand, model_name, model_number)

        source_id = str(_pick(raw, "source_id", "_source_id", default="manual_import"))
        source_ids = list(_pick(raw, "source_ids", default=[]) or [])
        if source_id and source_id not in source_ids:
            source_ids.append(source_id)

        evidence_type = str(_pick(raw, "evidence_type", "_evidence_type", default="DEVICE_SPEC_SHEET"))
        return {
            "device_id": device_id,
            "brand": brand,
            "model_name": model_name,
            "model_number": model_number,
            "codename": codename,
            "release_year": normalize_release_year(_pick(raw, "release_year", "year", "announced")),
            "soc": str(_pick(raw, "soc", "chipset", "processor", default="")).strip(),
            "ram_configurations": normalize_config_list(_pick(raw, "ram_configurations", "ram", "ram_options")),
            "storage_configurations": normalize_config_list(
                _pick(raw, "storage_configurations", "storage", "storage_options")
            ),
            "storage_type": normalize_memory_type(_pick(raw, "storage_type", "flash_type", default="")),
            "motherboard_id": str(_pick(raw, "motherboard_id", "board_id", "pcb_id", default="")).strip(),
            "source_ids": source_ids,
            "source_records": [
                {
                    "source_id": source_id,
                    "source_name": str(_pick(raw, "_source_name", default=source_id)),
                    "source_url": str(_pick(raw, "source_url", "_source_url", default="")),
                    "evidence_type": evidence_type,
                    "observed_at": now,
                    "raw_payload": {k: v for k, v in raw.items() if not str(k).startswith("_")},
                }
            ],
            "verification_status": str(_pick(raw, "verification_status", default="UNVERIFIED")).upper(),
            "evidence_type": evidence_type,
            "first_seen": str(_pick(raw, "first_seen", default=now)),
            "last_updated": now,
        }

    def normalize_motherboard(self, raw: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        brand = normalize_phone_brand(_pick(raw, "brand", default="Other"))
        board_code = str(_pick(raw, "board_code", "motherboard_id", "pcb_code", default="")).strip().upper()
        revision = str(_pick(raw, "revision", "board_revision", default="")).strip()
        device_id = str(_pick(raw, "device_id", default="")).strip()
        if not device_id and _pick(raw, "model_name"):
            device_id = make_device_id(
                brand,
                normalize_model_name(_pick(raw, "model_name")),
                normalize_model_number(_pick(raw, "model_number", default="")),
            )
        mb_id = str(_pick(raw, "motherboard_id", default="")) or (
            f"mb_{hashlib.sha256(f'{device_id}::{board_code}::{revision}'.encode()).hexdigest()[:14]}"
        )
        return {
            "motherboard_id": mb_id,
            "device_id": device_id,
            "board_code": board_code,
            "revision": revision,
            "region": str(_pick(raw, "region", default="")).strip(),
            "source_id": str(_pick(raw, "source_id", "_source_id", default="manual_import")),
            "notes": str(_pick(raw, "notes", default="")).strip(),
            "last_updated": now,
        }

    def normalize_relationship(self, raw: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        device_id = str(_pick(raw, "device_id", default="")).strip()
        if not device_id and _pick(raw, "model_name"):
            device_id = make_device_id(
                normalize_phone_brand(_pick(raw, "brand", default="Other")),
                normalize_model_name(_pick(raw, "model_name")),
                normalize_model_number(_pick(raw, "model_number", default="")),
            )
        ic_id = str(_pick(raw, "ic_id", default="")).strip()
        if not ic_id and _pick(raw, "part_number"):
            pn = normalize_part_number(_pick(raw, "part_number"))
            mfr = normalize_ic_manufacturer(
                _pick(raw, "manufacturer", default="") or infer_manufacturer_from_part_number(pn) or "Other"
            )
            ic_id = make_ic_id(mfr, pn)

        rel_type = str(_pick(raw, "relationship_type", default="PRIMARY_STORAGE")).strip().upper()
        board_rev = str(_pick(raw, "board_revision", "pcb_revision", default="")).strip()
        region = str(_pick(raw, "region", default="")).strip()
        source_id = str(_pick(raw, "source_id", "_source_id", default="manual_import"))
        rel_key = f"{device_id}::{ic_id}::{rel_type}::{board_rev}::{region}::{source_id}"
        rel_id = str(_pick(raw, "relationship_id", default="")) or (
            f"rel_{hashlib.sha256(rel_key.encode()).hexdigest()[:16]}"
        )

        return {
            "relationship_id": rel_id,
            "device_id": device_id,
            "ic_id": ic_id,
            "relationship_type": rel_type,
            "board_revision": board_rev,
            "region": region,
            "source_id": source_id,
            "evidence_type": str(_pick(raw, "evidence_type", "_evidence_type", default="PUBLIC_REPAIR_REFERENCE")),
            "verification_status": str(_pick(raw, "verification_status", default="UNVERIFIED")).upper(),
            "confidence_score": 0.0,
            "notes": str(_pick(raw, "notes", default="")).strip(),
            "last_updated": now,
        }

    def normalize_datasheet(self, raw: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        part_number = normalize_part_number(_pick(raw, "part_number", "ic_part", default=""))
        raw_mfr = _pick(raw, "manufacturer", default="") or infer_manufacturer_from_part_number(part_number) or "Other"
        manufacturer = normalize_ic_manufacturer(raw_mfr)
        original_url = str(_pick(raw, "original_url", "datasheet_url", "url", default="")).strip()
        doc_title = str(_pick(raw, "document_title", "title", default=f"{part_number} Datasheet")).strip()
        doc_id = str(_pick(raw, "document_id", default="")) or (
            f"doc_{hashlib.sha256(f'{manufacturer}::{part_number}::{original_url}'.encode()).hexdigest()[:16]}"
        )
        redistribution_allowed = bool(_pick(raw, "redistribution_allowed", default=False))
        return {
            "document_id": doc_id,
            "manufacturer": manufacturer,
            "part_number": part_number,
            "document_title": doc_title,
            "original_url": original_url,
            "local_file_path": _pick(raw, "local_file_path") if redistribution_allowed else None,
            "checksum": str(_pick(raw, "checksum", default="")).strip(),
            "file_format": str(_pick(raw, "file_format", default="PDF")).strip().upper(),
            "file_size_bytes": _safe_int(_pick(raw, "file_size_bytes", "file_size")),
            "redistribution_allowed": redistribution_allowed,
            "license_notes": str(_pick(raw, "license_notes", "license", default="")).strip(),
            "source_id": str(_pick(raw, "source_id", "_source_id", default="official_datasheets_index")),
            "last_checked": str(_pick(raw, "last_checked", default=now)),
        }

    def normalize_bga_pinout(self, raw: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        part_number = normalize_part_number(_pick(raw, "part_number", default=""))
        pkg_type = str(_pick(raw, "package_type", "package", default="")).strip()
        pin_count = _safe_int(_pick(raw, "pin_count", "balls"))
        ref_id = str(_pick(raw, "pinout_id", default="")) or (
            f"bga_{hashlib.sha256(f'{part_number}::{pkg_type}::{pin_count}'.encode()).hexdigest()[:14]}"
        )
        return {
            "pinout_id": ref_id,
            "part_number": part_number,
            "package_type": pkg_type,
            "pin_count": pin_count,
            "ball_pitch": str(_pick(raw, "ball_pitch", default="")).strip(),
            "package_dimensions": str(_pick(raw, "package_dimensions", default="")).strip(),
            "pinout_reference_url": str(_pick(raw, "pinout_reference_url", "url", default="")).strip(),
            "pinout_notes": str(_pick(raw, "pinout_notes", "pinout_map", "notes", default="")).strip(),
            "source_id": str(_pick(raw, "source_id", "_source_id", default="manual_import")),
            "last_updated": now,
        }

    def normalize_cross_reference(self, raw: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        primary = normalize_part_number(_pick(raw, "primary_part_number", "part_number", default=""))
        equiv = normalize_part_number(_pick(raw, "equivalent_part_number", "compatible_part_number", default=""))
        xref_id = str(_pick(raw, "xref_id", default="")) or (
            f"xref_{hashlib.sha256(f'{primary}::{equiv}'.encode()).hexdigest()[:14]}"
        )
        return {
            "xref_id": xref_id,
            "primary_part_number": primary,
            "equivalent_part_number": equiv,
            "compatibility_level": str(_pick(raw, "compatibility_level", default="PIN_COMPATIBLE_REVIEW")).upper(),
            "notes": str(_pick(raw, "notes", default="")).strip(),
            "source_id": str(_pick(raw, "source_id", "_source_id", default="manual_import")),
            "last_updated": now,
        }
