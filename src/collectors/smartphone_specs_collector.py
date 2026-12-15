"""Smartphone specifications collector (strictly separated from physical board-IC proof)."""

from __future__ import annotations

from typing import Any

from src.collectors.base import BaseCollector, CollectorStatus
from src.collectors.parsers import FormatParseError, parse_by_extension, route_payload_to_bundle
from src.utils.atomic import atomic_write_text
from src.utils.security import sanitize_filename, validate_url


class SmartphoneSpecsCollector(BaseCollector):
    """Collects smartphone hardware specifications without inferring unsupported IC relationships."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.dataset_url = str(self.config.get("dataset_url") or self.source_config.get("source_url") or "").strip()
        self.dataset_format = str(self.config.get("dataset_format") or "json").strip().lower()
        self.raw_dir = (
            self.base_dir
            / self.settings.get("paths", {}).get("raw_dir", "data/raw")
            / "smartphone_specs"
            / sanitize_filename(self.source_id)
        )

    def validate_config(self) -> tuple[bool, list[str]]:
        if not self.dataset_url:
            return False, ["Smartphone specs dataset_url is not configured."]
        if not validate_url(self.dataset_url):
            return False, [f"Invalid smartphone specs dataset_url: {self.dataset_url}"]
        return True, []

    def check_availability(self) -> CollectorStatus:
        if not self.dataset_url:
            self._status_reason = "Smartphone specifications feed URL is not configured."
            return CollectorStatus.NOT_CONFIGURED
        if not self.enabled:
            self._status_reason = "Smartphone specs collector is disabled."
            return CollectorStatus.NOT_CONFIGURED
        try:
            resp = self.http.head(self.dataset_url)
        except Exception as exc:
            self._status_reason = f"Endpoint unreachable: {exc}"
            return CollectorStatus.SOURCE_UNAVAILABLE

        if resp.status_code == 401:
            return CollectorStatus.AUTH_REQUIRED
        if resp.status_code in (403, 429):
            return CollectorStatus.ACCESS_RESTRICTED
        if resp.status_code >= 500:
            return CollectorStatus.SOURCE_UNAVAILABLE
        if resp.status_code >= 400:
            return CollectorStatus.API_UNAVAILABLE
        self._status_reason = "Smartphone specifications feed reachable."
        return CollectorStatus.READY

    def fetch_data(self) -> list[dict[str, Any]]:
        resp = self.http.get(self.dataset_url, check_robots=True)
        if resp.status_code != 200:
            self._warnings.append(f"Failed to fetch smartphone specs: HTTP {resp.status_code}")
            return []
        ext = f".{self.dataset_format.lstrip('.')}"
        atomic_write_text(self.raw_dir / f"specs{ext}", resp.text)
        return [{"url": self.dataset_url, "format": self.dataset_format, "content": resp.text}]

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
                self._errors.append(f"Smartphone specs parse error: {exc}")
                continue

            sub_bundle = route_payload_to_bundle(
                parsed,
                source_id=self.source_id,
                source_name=self.source_name,
                source_url=item["url"],
                evidence_type="DEVICE_SPEC_SHEET",
                default_kind="smartphone",
            )
            merged["smartphone_devices"].extend(sub_bundle["smartphone_devices"])
            merged["motherboard_revisions"].extend(sub_bundle["motherboard_revisions"])
            # Policy enforcement: general phone specs must NEVER fabricate device_ic_relationships
            if sub_bundle["device_ic_relationships"]:
                self._warnings.append(
                    "Ignored device_ic_relationships from general smartphone specification feed; "
                    "physical board evidence is required."
                )
        return merged
