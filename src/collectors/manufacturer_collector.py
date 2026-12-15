"""Official semiconductor manufacturer source collector."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.collectors.base import BaseCollector, CollectorStatus
from src.collectors.parsers import (
    FormatParseError,
    parse_by_extension,
    parse_html_tables,
    route_payload_to_bundle,
)
from src.utils.atomic import atomic_write_text
from src.utils.security import sanitize_filename, validate_url


class OfficialManufacturerCollector(BaseCollector):
    """Adapter for official semiconductor manufacturer product feeds (Samsung, SK hynix, Micron, Kioxia, WD, Kingston, YMTC)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.manufacturer_name = str(
            self.config.get("manufacturer") or self.source_config.get("source_name") or self.source_id
        )
        self.feed_url = str(self.config.get("feed_url") or "").strip()
        self.feed_format = str(self.config.get("feed_format") or "json").strip().lower()
        self.raw_dir = (
            self.base_dir
            / self.settings.get("paths", {}).get("raw_dir", "data/raw")
            / "manufacturers"
            / sanitize_filename(self.source_id)
        )

    def validate_config(self) -> tuple[bool, list[str]]:
        issues: list[str] = []
        if not self.feed_url:
            issues.append(
                f"No public catalog feed_url configured for {self.manufacturer_name}. "
                "Do not bypass auth/anti-bot controls; configure an authorized public feed URL to enable."
            )
            return False, issues
        if not validate_url(self.feed_url):
            issues.append(f"Invalid feed_url for {self.manufacturer_name}: {self.feed_url}")
            return False, issues
        return True, issues

    def check_availability(self) -> CollectorStatus:
        if not self.feed_url:
            self._status_reason = f"{self.manufacturer_name} feed_url is not configured."
            return CollectorStatus.NOT_CONFIGURED
        if not self.enabled:
            self._status_reason = f"{self.manufacturer_name} adapter is disabled in registry."
            return CollectorStatus.NOT_CONFIGURED
        if not self.http.is_allowed_by_robots(self.feed_url):
            self._status_reason = f"robots.txt disallows automated access to {self.feed_url}."
            return CollectorStatus.ACCESS_RESTRICTED

        try:
            resp = self.http.head(self.feed_url)
        except Exception as exc:
            self._status_reason = f"Endpoint unreachable: {exc}"
            return CollectorStatus.API_UNAVAILABLE

        if resp.status_code == 401:
            self._status_reason = "Authentication required (HTTP 401)."
            return CollectorStatus.AUTH_REQUIRED
        if resp.status_code in (403, 429):
            self._status_reason = f"Access restricted or rate-limited (HTTP {resp.status_code})."
            return CollectorStatus.ACCESS_RESTRICTED
        if resp.status_code == 404:
            self._status_reason = "Configured feed endpoint returned HTTP 404."
            return CollectorStatus.API_UNAVAILABLE
        if resp.status_code >= 500:
            self._status_reason = f"Manufacturer server error (HTTP {resp.status_code})."
            return CollectorStatus.SOURCE_UNAVAILABLE

        self._status_reason = f"{self.manufacturer_name} endpoint is accessible."
        return CollectorStatus.READY

    def fetch_data(self) -> list[dict[str, Any]]:
        resp = self.http.get(self.feed_url, check_robots=True)
        if resp.status_code != 200:
            self._warnings.append(f"Fetch failed for {self.feed_url}: HTTP {resp.status_code}")
            return []

        ext = f".{self.feed_format.lstrip('.')}"
        raw_path = self.raw_dir / f"catalog{ext}"
        atomic_write_text(raw_path, resp.text)
        return [
            {
                "url": self.feed_url,
                "format": self.feed_format,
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
            fmt = item["format"]
            try:
                if fmt in ("html", "htm"):
                    parsed: Any = parse_html_tables(item["content"])
                else:
                    parsed, warns = parse_by_extension(item["content"], f".{fmt}")
                    self._warnings.extend(warns)
            except FormatParseError as exc:
                self._errors.append(f"Manufacturer payload parse error: {exc}")
                continue

            sub_bundle = route_payload_to_bundle(
                parsed,
                source_id=self.source_id,
                source_name=self.source_name,
                source_url=item["url"],
                evidence_type="MANUFACTURER_PRODUCT_PAGE",
                default_kind="ic",
            )
            for row in sub_bundle["integrated_circuits"]:
                row.setdefault("manufacturer", self.manufacturer_name)
            for key, rows in sub_bundle.items():
                merged[key].extend(rows)
        return merged
