"""Public IC and mobile repair database collector (AIFlasher, NANDDB, open repair datasets)."""

from __future__ import annotations

from typing import Any

from src.collectors.base import BaseCollector, CollectorStatus
from src.collectors.parsers import FormatParseError, parse_by_extension, route_payload_to_bundle
from src.utils.atomic import atomic_write_text
from src.utils.security import sanitize_filename, validate_url


class PublicDatabaseCollector(BaseCollector):
    """Modular adapter for permitted public IC and mobile repair reference databases."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.adapter_name = str(self.config.get("adapter_name") or self.source_id)
        self.dataset_url = str(self.config.get("dataset_url") or self.source_config.get("source_url") or "").strip()
        self.dataset_format = str(self.config.get("dataset_format") or "json").strip().lower()
        self.raw_dir = (
            self.base_dir
            / self.settings.get("paths", {}).get("raw_dir", "data/raw")
            / "repair_databases"
            / sanitize_filename(self.adapter_name)
        )

    def validate_config(self) -> tuple[bool, list[str]]:
        if not self.dataset_url:
            return False, [
                f"Public database '{self.source_name}' has no permitted dataset_url configured."
            ]
        if not validate_url(self.dataset_url):
            return False, [f"Invalid dataset_url for {self.source_id}: {self.dataset_url}"]
        return True, []

    def check_availability(self) -> CollectorStatus:
        if not self.dataset_url:
            self._status_reason = "No permitted dataset_url or API endpoint configured."
            return CollectorStatus.NOT_CONFIGURED
        if not self.enabled:
            self._status_reason = "Source disabled in config/sources.yaml."
            return CollectorStatus.NOT_CONFIGURED
        if not self.http.is_allowed_by_robots(self.dataset_url):
            self._status_reason = "robots.txt disallows automated collection."
            return CollectorStatus.ACCESS_RESTRICTED

        try:
            resp = self.http.head(self.dataset_url)
        except Exception as exc:
            self._status_reason = f"Public database unreachable: {exc}"
            return CollectorStatus.SOURCE_UNAVAILABLE

        if resp.status_code == 401:
            self._status_reason = "Authentication required (HTTP 401)."
            return CollectorStatus.AUTH_REQUIRED
        if resp.status_code in (403, 429):
            self._status_reason = f"Access restricted (HTTP {resp.status_code})."
            return CollectorStatus.ACCESS_RESTRICTED
        if resp.status_code == 404:
            self._status_reason = "Dataset endpoint unavailable (HTTP 404)."
            return CollectorStatus.API_UNAVAILABLE
        if resp.status_code >= 500:
            self._status_reason = f"Server error (HTTP {resp.status_code})."
            return CollectorStatus.SOURCE_UNAVAILABLE

        self._status_reason = f"Public dataset endpoint ready ({self.adapter_name})."
        return CollectorStatus.READY

    def fetch_data(self) -> list[dict[str, Any]]:
        resp = self.http.get(self.dataset_url, check_robots=True)
        if resp.status_code != 200:
            self._warnings.append(f"Download failed for {self.dataset_url}: HTTP {resp.status_code}")
            return []
        ext = f".{self.dataset_format.lstrip('.')}"
        atomic_write_text(self.raw_dir / f"dataset{ext}", resp.text)
        return [
            {
                "url": self.dataset_url,
                "format": self.dataset_format,
                "content": resp.text,
            }
        ]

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
            try:
                parsed, warns = parse_by_extension(item["content"], f".{item['format']}")
                self._warnings.extend(warns)
            except FormatParseError as exc:
                self._errors.append(f"Parse error in {self.source_id}: {exc}")
                continue

            sub_bundle = route_payload_to_bundle(
                parsed,
                source_id=self.source_id,
                source_name=self.source_name,
                source_url=item["url"],
                evidence_type="PUBLIC_REPAIR_REFERENCE",
                default_kind="ic",
            )
            for key, rows in sub_bundle.items():
                merged[key].extend(rows)
        return merged
