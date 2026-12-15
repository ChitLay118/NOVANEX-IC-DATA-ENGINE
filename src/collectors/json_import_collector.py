"""JSON and YAML import collector for maintainer-supplied and offline datasets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.collectors.base import BaseCollector, CollectorStatus
from src.collectors.parsers import (
    FormatParseError,
    parse_json_payload,
    parse_yaml_payload,
    route_payload_to_bundle,
)
from src.utils.security import enforce_file_size, safe_resolve_path


class JSONImportCollector(BaseCollector):
    """Collects validated JSON and YAML files from imports/ or a specific CLI --file path."""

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
                return False, [f"JSON/YAML import file not found: {resolved}"]
            return True, []
        return True, []

    def check_availability(self) -> CollectorStatus:
        if not self.enabled and self.target_file is None:
            self._status_reason = "JSON/YAML import collector disabled."
            return CollectorStatus.NOT_CONFIGURED
        if self.target_file is not None:
            resolved = safe_resolve_path(self.base_dir, self.target_file)
            if not resolved.is_file():
                self._status_reason = f"Missing import file: {resolved}"
                return CollectorStatus.SOURCE_UNAVAILABLE
        self._status_reason = "JSON/YAML import pipeline ready."
        return CollectorStatus.READY

    def _discover_files(self) -> list[Path]:
        if self.target_file is not None:
            return [safe_resolve_path(self.base_dir, self.target_file)]
        if not self.import_dir.is_dir():
            return []
        files: list[Path] = []
        for pattern in ("*.json", "*.yaml", "*.yml"):
            for path in sorted(self.import_dir.glob(pattern)):
                if self.exclude_dir and self.exclude_dir in path.parts:
                    continue
                if path.name == "datasheets_index.json":
                    # Handled specifically by DatasheetCollector
                    continue
                if path.is_file():
                    files.append(path)
        return files

    def fetch_data(self) -> list[dict[str, Any]]:
        max_download = int(self.settings.get("http", {}).get("max_download_bytes", 52_428_800))
        payloads: list[dict[str, Any]] = []
        for path in self._discover_files():
            try:
                enforce_file_size(path, max_download)
                text = path.read_text(encoding="utf-8")
                ext = path.suffix.lower()
                if ext == ".json":
                    parsed = parse_json_payload(text)
                else:
                    parsed = parse_yaml_payload(text)
                payloads.append(
                    {
                        "file": str(path.relative_to(self.base_dir)),
                        "parsed": parsed,
                    }
                )
            except (FormatParseError, UnicodeDecodeError) as exc:
                self._errors.append(f"Invalid JSON/YAML '{path.name}': {exc}")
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
                item["parsed"],
                source_id=self.source_id,
                source_name=f"{self.source_name} ({item['file']})",
                source_url=f"file://{item['file']}",
                evidence_type="MANUAL_MAINTAINER_IMPORT",
                default_kind="ic",
            )
            for key, rows in sub.items():
                merged[key].extend(rows)
        return merged
