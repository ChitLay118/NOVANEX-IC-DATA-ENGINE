"""Duplicate detection, non-destructive conflict tracking, and deterministic verification scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.utils.atomic import utc_now_iso

DEFAULT_CONFIDENCE_RULES: dict[str, Any] = {
    "base_by_evidence": {
        "COMMUNITY_CONTRIBUTION": 0.35,
        "OPEN_REPOSITORY": 0.45,
        "PUBLIC_REPAIR_REFERENCE": 0.55,
        "DEVICE_SPEC_SHEET": 0.40,
        "MANUFACTURER_PRODUCT_PAGE": 0.80,
        "OFFICIAL_DATASHEET": 0.92,
        "BOARD_TEARDOWN_LOG": 0.90,
        "ISP_PINOUT_VERIFIED": 0.95,
        "MANUAL_MAINTAINER_IMPORT": 0.65,
    },
    "bonuses": {
        "has_official_datasheet_url": 0.05,
        "has_complete_electrical_specs": 0.03,
    },
    "penalties": {
        "has_unresolved_conflict": -0.30,
        "missing_capacity_or_interface": -0.10,
    },
}

IC_CONFLICT_FIELDS = (
    "memory_type",
    "capacity",
    "capacity_unit",
    "interface",
    "interface_version",
    "pin_count",
    "voltage",
)

SMARTPHONE_CONFLICT_FIELDS = ("soc", "storage_type", "release_year")


class VerificationEngine:
    """Computes deterministic evidence-based verification status and confidence scores."""

    def __init__(self, schema_config: dict[str, Any] | None = None) -> None:
        rules = (schema_config or {}).get("confidence_rules") or DEFAULT_CONFIDENCE_RULES
        self.base_scores: dict[str, float] = dict(
            rules.get("base_by_evidence", DEFAULT_CONFIDENCE_RULES["base_by_evidence"])
        )
        self.bonuses: dict[str, float] = dict(
            rules.get("bonuses", DEFAULT_CONFIDENCE_RULES["bonuses"])
        )
        self.penalties: dict[str, float] = dict(
            rules.get("penalties", DEFAULT_CONFIDENCE_RULES["penalties"])
        )

    def score_ic(self, record: dict[str, Any], has_conflict: bool = False) -> tuple[str, float]:
        """Determine verification_status and confidence_score from documented evidence only."""
        source_records = record.get("source_records") or []
        evidence_types = {
            str(sr.get("evidence_type") or record.get("evidence_type") or "COMMUNITY_CONTRIBUTION")
            for sr in source_records
        }
        if not evidence_types:
            evidence_types = {str(record.get("evidence_type") or "COMMUNITY_CONTRIBUTION")}

        best_base = max((self.base_scores.get(ev, 0.30) for ev in evidence_types), default=0.30)
        score = best_base

        if record.get("datasheet_url"):
            score += float(self.bonuses.get("has_official_datasheet_url", 0.05))
        if record.get("voltage") and record.get("package_type") and record.get("pin_count"):
            score += float(self.bonuses.get("has_complete_electrical_specs", 0.03))
        if record.get("capacity") is None or not record.get("interface"):
            score += float(self.penalties.get("missing_capacity_or_interface", -0.10))
        if has_conflict:
            score += float(self.penalties.get("has_unresolved_conflict", -0.30))

        clamped = round(max(0.0, min(1.0, score)), 4)

        if has_conflict:
            status = "CONFLICTING"
        elif record.get("verification_status") == "REJECTED":
            status = "REJECTED"
        elif "ISP_PINOUT_VERIFIED" in evidence_types or "BOARD_TEARDOWN_LOG" in evidence_types:
            status = "BOARD_VERIFIED"
        elif "OFFICIAL_DATASHEET" in evidence_types:
            status = "DATASHEET_VERIFIED"
        elif "MANUFACTURER_PRODUCT_PAGE" in evidence_types:
            status = "SOURCE_CONFIRMED"
        else:
            # Critical rule: never promote repeated unverified web scrapes to DATASHEET_VERIFIED/BOARD_VERIFIED
            status = "UNVERIFIED"

        return status, clamped

    def score_relationship(self, rel: dict[str, Any]) -> tuple[str, float]:
        ev = str(rel.get("evidence_type") or "PUBLIC_REPAIR_REFERENCE")
        score = round(max(0.0, min(1.0, self.base_scores.get(ev, 0.40))), 4)
        if ev in ("ISP_PINOUT_VERIFIED", "BOARD_TEARDOWN_LOG"):
            status = "BOARD_VERIFIED"
        elif ev == "OFFICIAL_DATASHEET":
            status = "DATASHEET_VERIFIED"
        elif ev == "PUBLIC_REPAIR_REFERENCE":
            status = "SOURCE_CONFIRMED"
        else:
            status = "UNVERIFIED"
        return status, score


@dataclass
class DeduplicationOutput:
    integrated_circuits: list[dict[str, Any]] = field(default_factory=list)
    smartphone_devices: list[dict[str, Any]] = field(default_factory=list)
    motherboard_revisions: list[dict[str, Any]] = field(default_factory=list)
    device_ic_relationships: list[dict[str, Any]] = field(default_factory=list)
    datasheets: list[dict[str, Any]] = field(default_factory=list)
    bga_pinout_references: list[dict[str, Any]] = field(default_factory=list)
    ic_cross_references: list[dict[str, Any]] = field(default_factory=list)
    duplicates: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)


class Deduplicator:
    """Detects duplicates across sources and preserves conflicting source claims without deleting them."""

    def __init__(self, verification_engine: VerificationEngine | None = None) -> None:
        self.verifier = verification_engine or VerificationEngine()

    def process_bundle(self, bundle: dict[str, list[dict[str, Any]]]) -> DeduplicationOutput:
        out = DeduplicationOutput()

        out.integrated_circuits = self._deduplicate_ics(
            bundle.get("integrated_circuits", []), out.duplicates, out.conflicts
        )
        out.smartphone_devices = self._deduplicate_smartphones(
            bundle.get("smartphone_devices", []), out.duplicates, out.conflicts
        )
        out.motherboard_revisions = self._deduplicate_by_key(
            bundle.get("motherboard_revisions", []), "motherboard_id"
        )
        out.device_ic_relationships = self._deduplicate_relationships(
            bundle.get("device_ic_relationships", []), out.duplicates
        )
        out.datasheets = self._deduplicate_by_key(bundle.get("datasheets", []), "document_id")
        out.bga_pinout_references = self._deduplicate_by_key(
            bundle.get("bga_pinout_references", []), "pinout_id"
        )
        out.ic_cross_references = self._deduplicate_by_key(
            bundle.get("ic_cross_references", []), "xref_id"
        )
        return out

    def _deduplicate_ics(
        self,
        records: list[dict[str, Any]],
        duplicates_log: list[dict[str, Any]],
        conflicts_log: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}

        for rec in records:
            ic_id = rec["ic_id"]
            if ic_id not in by_id:
                merged = dict(rec)
                merged["source_ids"] = list(dict.fromkeys(rec.get("source_ids", [])))
                merged["source_records"] = list(rec.get("source_records", []))
                merged["alternate_part_numbers"] = list(dict.fromkeys(rec.get("alternate_part_numbers", [])))
                by_id[ic_id] = merged
                continue

            existing = by_id[ic_id]
            duplicates_log.append(
                {
                    "entity_type": "integrated_circuit",
                    "record_id": ic_id,
                    "part_number": rec["part_number"],
                    "existing_sources": list(existing["source_ids"]),
                    "incoming_sources": list(rec.get("source_ids", [])),
                    "detected_at": utc_now_iso(),
                }
            )

            # Always preserve incoming source_records separately
            for sid in rec.get("source_ids", []):
                if sid not in existing["source_ids"]:
                    existing["source_ids"].append(sid)
            existing["source_records"].extend(rec.get("source_records", []))
            for alt in rec.get("alternate_part_numbers", []):
                if alt not in existing["alternate_part_numbers"]:
                    existing["alternate_part_numbers"].append(alt)

            # Check for non-empty field conflicts without overwriting or deleting claims
            for field_name in IC_CONFLICT_FIELDS:
                old_val = existing.get(field_name)
                new_val = rec.get(field_name)
                if old_val not in (None, "") and new_val not in (None, "") and old_val != new_val:
                    conflicts_log.append(
                        {
                            "entity_type": "integrated_circuit",
                            "record_id": ic_id,
                            "part_number": existing["part_number"],
                            "field_name": field_name,
                            "existing_value": old_val,
                            "existing_sources": list(existing["source_ids"]),
                            "conflicting_value": new_val,
                            "conflicting_sources": list(rec.get("source_ids", [])),
                            "resolution_status": "OPEN",
                            "detected_at": utc_now_iso(),
                        }
                    )
                elif old_val in (None, "") and new_val not in (None, ""):
                    existing[field_name] = new_val

            # Fill missing descriptive metadata safely
            for opt_field in ("package_type", "package_dimensions", "speed_information", "datasheet_url", "product_status"):
                if not existing.get(opt_field) and rec.get(opt_field):
                    existing[opt_field] = rec[opt_field]

        conflicted_ids = {c["record_id"] for c in conflicts_log if c["entity_type"] == "integrated_circuit"}
        result: list[dict[str, Any]] = []
        for ic_id, rec in by_id.items():
            status, score = self.verifier.score_ic(rec, has_conflict=(ic_id in conflicted_ids))
            rec["verification_status"] = status
            rec["confidence_score"] = score
            result.append(rec)
        return result

    def _deduplicate_smartphones(
        self,
        records: list[dict[str, Any]],
        duplicates_log: list[dict[str, Any]],
        conflicts_log: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        for rec in records:
            dev_id = rec["device_id"]
            if dev_id not in by_id:
                merged = dict(rec)
                merged["source_ids"] = list(dict.fromkeys(rec.get("source_ids", [])))
                merged["source_records"] = list(rec.get("source_records", []))
                by_id[dev_id] = merged
                continue

            existing = by_id[dev_id]
            duplicates_log.append(
                {
                    "entity_type": "smartphone_device",
                    "record_id": dev_id,
                    "model_name": rec["model_name"],
                    "existing_sources": list(existing["source_ids"]),
                    "incoming_sources": list(rec.get("source_ids", [])),
                    "detected_at": utc_now_iso(),
                }
            )
            for sid in rec.get("source_ids", []):
                if sid not in existing["source_ids"]:
                    existing["source_ids"].append(sid)
            existing["source_records"].extend(rec.get("source_records", []))

            for cfg_field in ("ram_configurations", "storage_configurations"):
                merged_cfg = list(dict.fromkeys((existing.get(cfg_field) or []) + (rec.get(cfg_field) or [])))
                existing[cfg_field] = merged_cfg

            for field_name in SMARTPHONE_CONFLICT_FIELDS:
                old_val = existing.get(field_name)
                new_val = rec.get(field_name)
                if old_val not in (None, "") and new_val not in (None, "") and old_val != new_val:
                    conflicts_log.append(
                        {
                            "entity_type": "smartphone_device",
                            "record_id": dev_id,
                            "model_name": existing["model_name"],
                            "field_name": field_name,
                            "existing_value": old_val,
                            "existing_sources": list(existing["source_ids"]),
                            "conflicting_value": new_val,
                            "conflicting_sources": list(rec.get("source_ids", [])),
                            "resolution_status": "OPEN",
                            "detected_at": utc_now_iso(),
                        }
                    )
                elif old_val in (None, "") and new_val not in (None, ""):
                    existing[field_name] = new_val

        conflicted_ids = {c["record_id"] for c in conflicts_log if c["entity_type"] == "smartphone_device"}
        for dev_id, rec in by_id.items():
            if dev_id in conflicted_ids:
                rec["verification_status"] = "CONFLICTING"
        return list(by_id.values())

    def _deduplicate_relationships(
        self,
        records: list[dict[str, Any]],
        duplicates_log: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        for rec in records:
            rid = rec["relationship_id"]
            if rid in by_id:
                duplicates_log.append(
                    {
                        "entity_type": "device_ic_relationship",
                        "record_id": rid,
                        "detected_at": utc_now_iso(),
                    }
                )
                continue
            status, score = self.verifier.score_relationship(rec)
            item = dict(rec)
            item["verification_status"] = status
            item["confidence_score"] = score
            by_id[rid] = item
        return list(by_id.values())

    @staticmethod
    def _deduplicate_by_key(records: list[dict[str, Any]], key_field: str) -> list[dict[str, Any]]:
        by_key: dict[str, dict[str, Any]] = {}
        for rec in records:
            k = str(rec.get(key_field) or "")
            if not k:
                continue
            by_key[k] = dict(rec)
        return list(by_key.values())
