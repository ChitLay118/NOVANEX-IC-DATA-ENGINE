"""Collector registry mapping config/sources.yaml entries to concrete adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Type

from src.collectors.base import BaseCollector
from src.collectors.csv_import_collector import CSVImportCollector
from src.collectors.datasheet_collector import DatasheetCollector
from src.collectors.github_collector import GitHubCollector
from src.collectors.json_import_collector import JSONImportCollector
from src.collectors.manufacturer_collector import OfficialManufacturerCollector
from src.collectors.public_db_collector import PublicDatabaseCollector
from src.collectors.smartphone_specs_collector import SmartphoneSpecsCollector
from src.utils.http_client import HttpClient
from src.utils.yaml_loader import load_yaml_file

CONNECTOR_CLASSES: dict[str, Type[BaseCollector]] = {
    "GitHubCollector": GitHubCollector,
    "OfficialManufacturerCollector": OfficialManufacturerCollector,
    "PublicDatabaseCollector": PublicDatabaseCollector,
    "SmartphoneSpecsCollector": SmartphoneSpecsCollector,
    "DatasheetCollector": DatasheetCollector,
    "CSVImportCollector": CSVImportCollector,
    "JSONImportCollector": JSONImportCollector,
}


class SourceRegistry:
    """Loads source definitions from config/sources.yaml and resolves adapters."""

    def __init__(self, sources_path: Path, settings: dict[str, Any], base_dir: Path | None = None) -> None:
        self.sources_path = sources_path
        self.settings = settings
        self.base_dir = base_dir or Path(".")
        self.sources: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if not self.sources_path.is_file():
            return []
        raw = load_yaml_file(self.sources_path)
        if isinstance(raw, dict) and isinstance(raw.get("sources"), list):
            return [s for s in raw["sources"] if isinstance(s, dict)]
        return []

    def list_sources(self) -> list[dict[str, Any]]:
        return list(self.sources)

    def build_collector(
        self,
        source_entry: dict[str, Any],
        http_client: HttpClient | None = None,
    ) -> BaseCollector:
        connector_type = str(source_entry.get("connector_type", ""))
        cls = CONNECTOR_CLASSES.get(connector_type)
        if cls is None:
            raise ValueError(f"Unknown connector_type '{connector_type}' in source '{source_entry.get('source_id')}'.")
        return cls(
            source_config=source_entry,
            settings=self.settings,
            http_client=http_client,
            base_dir=self.base_dir,
        )

    def filter_sources(self, source_filter: str | None = None) -> list[dict[str, Any]]:
        if not source_filter:
            return list(self.sources)
        needle = source_filter.strip().lower()
        matched: list[dict[str, Any]] = []
        for entry in self.sources:
            sid = str(entry.get("source_id", "")).lower()
            sname = str(entry.get("source_name", "")).lower()
            stype = str(entry.get("source_type", "")).lower()
            ctype = str(entry.get("connector_type", "")).lower()
            if needle in sid or needle in sname or needle == stype or needle in ctype:
                matched.append(entry)
        return matched
