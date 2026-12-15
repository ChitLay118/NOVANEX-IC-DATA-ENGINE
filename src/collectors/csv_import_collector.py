"""CSV import collector for maintainer-supplied and offline datasets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.collectors.base import BaseCollector, CollectorStatus
from src.collectors.parsers import FormatParseError, parse_csv_payload, route_payload_to_bundle
from src.utils.security import enforce_file_size, safe_resolve_path


class CSVImportCollector(BaseCollector):
    """Collects validated UTF-8 CSV files from imports/ or a specific CLI --file path."""

    def __init__(self, *args: Any, target_file: Path | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.import_dir = safe_resolve_path(
            self.base_dir, str(self.config.get("import_dir") or "imports")
        )
        self.exclude_dir = str(self.config.get("exclude_dir") or "templates")
        self.target_file = target_file

    def validate_config(self) -> tuple[bool, list[str]]:
        if self.target_file is not None:
            resolved = safe_resolve_path(self.base_dir, self.target_file)
            if not resolved.is_file():
                return False, [f"CSV import file not found: {resolved}"]
            return True, []
        return True, []

    def check_availability(self) -> CollectorStatus:
        if not self.enabled and self.target_file is None:
            self._status_reason = "CSV import collector disabled."
            return CollectorStatus.NOT_CONFIGURED
        if self.target_file is not None:
            resolved = safe_resolve_path(self.base_dir, self.target_file)
            if not resolved.is_file():
                self._status_reason = f"Missing CSV file: {resolved}"
                return CollectorStatus.SOURCE_UNAVAILABLE
        self._status_reason = "CSV import pipeline ready."
        return CollectorStatus.READY

    def _discover_files(self) -> list[Path]:
        if self.target_file is not None:
            return [safe_resolve_path(self.base_dir, self.target_file)]
        if not self.import_dir.is_dir():
            return []
        files: list[Path] = []
        for path in sorted(self.import_dir.glob("*.csv")):
            if self.exclude_dir and self.exclude_dir in path.parts:
                continue
            if path.is_file():
                files.append(path)
        return files

    def fetch_data(self) -> list[dict[str, Any]]:
        sec_cfg = self.settings.get("security", {})
        max_download = int(self.settings.get("http", {}).get("max_download_bytes", 52_428_800))
        max_cell = int(sec_cfg.get("max_csv_field_bytes", 1_048_576))
        max_rows = int(sec_cfg.get("max_import_records_per_file", 100_000))

        payloads: list[dict[str, Any]] = []
        for csv_path in self._discover_files():
            try:
                enforce_file_size(csv_path, max_download)
                text = csv_path.read_text(encoding="utf-8")
                rows, warns = parse_csv_payload(
                    text,
                    delimiter=",",
                    max_field_bytes=max_cell,
                    max_records=max_rows,
                )
                self._warnings.extend([f"{csv_path.name}: {w}" for w in warns])
                payloads.append(
                    {
                        "file": str(csv_path.relative_to(self.base_dir)),
                        "rows": rows,
                    }
                )
            except (FormatParseError, UnicodeDecodeError) as exc:
                self._errors.append(f"Invalid CSV '{csv_path.name}': {exc}")
        self._metadata["files_processed"] = len(payloads)
        return payloads

    def normalize_data(self, raw_items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        merged = {
            "integrated_circuits": [],
            "smartphone_devices": [],
            "motherboard_revisions": [],
            "device_ic_relationships": [],
            "datasheets": [],
            "bga_pinout_references": [],
            "ic_cross_references": [],
        }
        for item in raw_items:
            sub = route_payload_to_bundle(
                item["rows"],
                source_id=self.source_id,
                source_name=f"{self.source_name} ({item['file']})",
                source_url=f"file://{item['file']}",
                evidence_type="MANUAL_MAINTAINER_IMPORT",
                default_kind="ic",
            )
            for key, rows in sub.items():
                merged[key].extend(rows)
        return merged
