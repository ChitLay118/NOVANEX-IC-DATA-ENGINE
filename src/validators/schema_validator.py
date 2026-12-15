"""Canonical schema validator for IC, smartphone, relationship, and datasheet records."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.utils.security import validate_url

VALID_MEMORY_TYPES = {"eMMC", "eMCP", "UFS", "uMCP", "NAND", "LPDDR", "RAM"}
VALID_VERIFICATION_STATES = {
    "UNVERIFIED",
    "SOURCE_CONFIRMED",
    "DATASHEET_VERIFIED",
    "BOARD_VERIFIED",
    "CONFLICTING",
    "REJECTED",
}


@dataclass
class ValidationIssue:
    entity_type: str
    record_id: str
    severity: str  # "ERROR" | "WARNING"
    field: str
    message: str


@dataclass
class ValidationResult:
    valid_bundle: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    rejected_records: list[dict[str, Any]] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "ERROR")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "WARNING")

    def to_report_dict(self) -> dict[str, Any]:
        return {
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "rejected_count": len(self.rejected_records),
            "issues": [
                {
                    "entity_type": i.entity_type,
                    "record_id": i.record_id,
                    "severity": i.severity,
                    "field": i.field,
                    "message": i.message,
                }
                for i in self.issues
            ],
        }


class SchemaValidator:
    """Validates normalized NOVANEX records prior to persistence."""

    def validate_bundle(self, bundle: dict[str, list[dict[str, Any]]]) -> ValidationResult:
        result = ValidationResult(
            valid_bundle={
                "integrated_circuits": [],
                "smartphone_devices": [],
                "motherboard_revisions": [],
                "device_ic_relationships": [],
                "datasheets": [],
                "bga_pinout_references": [],
                "ic_cross_references": [],
            }
        )

        for ic in bundle.get("integrated_circuits", []):
            ok = self._validate_ic(ic, result)
            if ok:
                result.valid_bundle["integrated_circuits"].append(ic)
            else:
                result.rejected_records.append({"entity_type": "integrated_circuit", "record": ic})

        for dev in bundle.get("smartphone_devices", []):
            ok = self._validate_smartphone(dev, result)
            if ok:
                result.valid_bundle["smartphone_devices"].append(dev)
            else:
                result.rejected_records.append({"entity_type": "smartphone_device", "record": dev})

        for mb in bundle.get("motherboard_revisions", []):
            if mb.get("board_code") or mb.get("motherboard_id"):
                result.valid_bundle["motherboard_revisions"].append(mb)

        for rel in bundle.get("device_ic_relationships", []):
            ok = self._validate_relationship(rel, result)
            if ok:
                result.valid_bundle["device_ic_relationships"].append(rel)
            else:
                result.rejected_records.append({"entity_type": "device_ic_relationship", "record": rel})

        for doc in bundle.get("datasheets", []):
            ok = self._validate_datasheet(doc, result)
            if ok:
                result.valid_bundle["datasheets"].append(doc)
            else:
                result.rejected_records.append({"entity_type": "datasheet", "record": doc})

        for bga in bundle.get("bga_pinout_references", []):
            if bga.get("part_number"):
                result.valid_bundle["bga_pinout_references"].append(bga)

        for xref in bundle.get("ic_cross_references", []):
            if xref.get("primary_part_number") and xref.get("equivalent_part_number"):
                result.valid_bundle["ic_cross_references"].append(xref)

        return result

    def _validate_ic(self, ic: dict[str, Any], result: ValidationResult) -> bool:
        rid = str(ic.get("ic_id") or ic.get("part_number") or "unknown")
        valid = True
        if not ic.get("part_number"):
            result.issues.append(
                ValidationIssue("integrated_circuit", rid, "ERROR", "part_number", "Missing IC part_number.")
            )
            valid = False
        if not ic.get("source_ids"):
            result.issues.append(
                ValidationIssue("integrated_circuit", rid, "ERROR", "source_ids", "Missing source attribution.")
            )
            valid = False

        mem_type = ic.get("memory_type", "")
        if not mem_type or mem_type not in VALID_MEMORY_TYPES:
            result.issues.append(
                ValidationIssue(
                    "integrated_circuit",
                    rid,
                    "ERROR",
                    "memory_type",
                    f"Invalid or missing memory_type '{mem_type}'. Must be one of {sorted(VALID_MEMORY_TYPES)}.",
                )
            )
            valid = False

        if ic.get("capacity") is None:
            result.issues.append(
                ValidationIssue("integrated_circuit", rid, "WARNING", "capacity", "Missing capacity value.")
            )

        ds_url = ic.get("datasheet_url", "")
        if ds_url and not validate_url(ds_url):
            result.issues.append(
                ValidationIssue("integrated_circuit", rid, "WARNING", "datasheet_url", f"Invalid datasheet URL '{ds_url}'; cleared.")
            )
            ic["datasheet_url"] = ""

        if ic.get("verification_status") not in VALID_VERIFICATION_STATES:
            ic["verification_status"] = "UNVERIFIED"

        return valid

    def _validate_smartphone(self, dev: dict[str, Any], result: ValidationResult) -> bool:
        rid = str(dev.get("device_id") or dev.get("model_name") or "unknown")
        valid = True
        if not dev.get("model_name"):
            result.issues.append(
                ValidationIssue("smartphone_device", rid, "ERROR", "model_name", "Missing smartphone model_name.")
            )
            valid = False
        if not dev.get("source_ids"):
            result.issues.append(
                ValidationIssue("smartphone_device", rid, "ERROR", "source_ids", "Missing source attribution.")
            )
            valid = False
        if not dev.get("brand"):
            result.issues.append(
                ValidationIssue("smartphone_device", rid, "WARNING", "brand", "Missing brand; defaulted to Other.")
            )
            dev["brand"] = "Other"
        if dev.get("verification_status") not in VALID_VERIFICATION_STATES:
            dev["verification_status"] = "UNVERIFIED"
        return valid

    def _validate_relationship(self, rel: dict[str, Any], result: ValidationResult) -> bool:
        rid = str(rel.get("relationship_id") or "unknown")
        valid = True
        if not rel.get("device_id") or not rel.get("ic_id"):
            result.issues.append(
                ValidationIssue(
                    "device_ic_relationship",
                    rid,
                    "ERROR",
                    "device_id/ic_id",
                    "Phone-to-IC relationship requires both device_id and ic_id.",
                )
            )
            valid = False
        if not rel.get("source_id"):
            result.issues.append(
                ValidationIssue("device_ic_relationship", rid, "ERROR", "source_id", "Missing source_id.")
            )
            valid = False
        if rel.get("evidence_type") == "DEVICE_SPEC_SHEET":
            result.issues.append(
                ValidationIssue(
                    "device_ic_relationship",
                    rid,
                    "ERROR",
                    "evidence_type",
                    "General smartphone specs cannot be used as proof of physical phone-to-IC relationship.",
                )
            )
            valid = False
        return valid

    def _validate_datasheet(self, doc: dict[str, Any], result: ValidationResult) -> bool:
        rid = str(doc.get("document_id") or doc.get("part_number") or "unknown")
        valid = True
        if not doc.get("part_number"):
            result.issues.append(
                ValidationIssue("datasheet", rid, "ERROR", "part_number", "Datasheet missing part_number.")
            )
            valid = False
        url = doc.get("original_url", "")
        if not url or not validate_url(url):
            result.issues.append(
                ValidationIssue("datasheet", rid, "ERROR", "original_url", f"Invalid datasheet original_url '{url}'.")
            )
            valid = False
        if not doc.get("source_id"):
            result.issues.append(
                ValidationIssue("datasheet", rid, "ERROR", "source_id", "Datasheet missing source_id.")
            )
            valid = False
        return valid
