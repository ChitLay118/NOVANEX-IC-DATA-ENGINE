"""Base interface and status contracts for all NOVANEX source collectors."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from src.utils.atomic import utc_now_iso
from src.utils.http_client import HttpClient


class CollectorStatus(str, Enum):
    READY = "READY"
    NOT_CONFIGURED = "NOT_CONFIGURED"
    API_UNAVAILABLE = "API_UNAVAILABLE"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ACCESS_RESTRICTED = "ACCESS_RESTRICTED"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"


@dataclass
class CollectorResult:
    source_id: str
    source_name: str
    connector_type: str
    status: CollectorStatus
    started_at: str
    finished_at: str = ""
    raw_items: list[dict[str, Any]] = field(default_factory=list)
    normalized_bundle: dict[str, list[dict[str, Any]]] = field(
        default_factory=lambda: {
            "integrated_circuits": [],
            "smartphone_devices": [],
            "motherboard_revisions": [],
            "device_ic_relationships": [],
            "datasheets": [],
            "bga_pinout_references": [],
            "ic_cross_references": [],
        }
    )
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_unchanged: int = 0

    @property
    def total_normalized(self) -> int:
        return sum(len(v) for v in self.normalized_bundle.values())


class BaseCollector(ABC):
    """Common abstract interface required for every source adapter."""

    def __init__(
        self,
        source_config: dict[str, Any],
        settings: dict[str, Any] | None = None,
        http_client: HttpClient | None = None,
        base_dir: Path | None = None,
    ) -> None:
        self.source_config = source_config
        self.settings = settings or {}
        self.base_dir = base_dir or Path(".")
        self.source_id: str = str(source_config.get("source_id", "unknown_source"))
        self.source_name: str = str(source_config.get("source_name", self.source_id))
        self.connector_type: str = str(source_config.get("connector_type", self.__class__.__name__))
        self.enabled: bool = bool(source_config.get("enabled", False))
        self.config: dict[str, Any] = dict(source_config.get("configuration") or {})
        self.logger = logging.getLogger(f"novanex.collector.{self.source_id}")

        if http_client is not None:
            self.http = http_client
        else:
            http_cfg = self.settings.get("http", {})
            self.http = HttpClient(
                user_agent=str(http_cfg.get("user_agent", "NOVANEX-IC-DATA-ENGINE/1.0")),
                timeout_seconds=int(http_cfg.get("timeout_seconds", 20)),
                max_retries=int(http_cfg.get("max_retries", 3)),
                backoff_base_seconds=float(http_cfg.get("backoff_base_seconds", 1.5)),
                max_download_bytes=int(http_cfg.get("max_download_bytes", 52_428_800)),
                respect_robots_txt=bool(http_cfg.get("respect_robots_txt", True)),
                rate_limit_min_remaining=int(http_cfg.get("rate_limit_min_remaining", 5)),
            )

        self._status: CollectorStatus = CollectorStatus.NOT_CONFIGURED
        self._status_reason: str = ""
        self._warnings: list[str] = []
        self._errors: list[str] = []
        self._metadata: dict[str, Any] = {}
        self._skipped_unchanged: int = 0

    @abstractmethod
    def validate_config(self) -> tuple[bool, list[str]]:
        """Validate source configuration before network or file IO."""

    @abstractmethod
    def check_availability(self) -> CollectorStatus:
        """Probe whether the configured source is accessible and permitted."""

    @abstractmethod
    def fetch_data(self) -> list[dict[str, Any]]:
        """Retrieve raw payloads from the source without modifying master state."""

    @abstractmethod
    def normalize_data(self, raw_items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        """Map raw source payloads into canonical NOVANEX record dictionaries."""

    def collect_metadata(self) -> dict[str, Any]:
        """Return attribution, licensing, and collection diagnostics for this source."""
        return {
            "source_id": self.source_id,
            "source_name": self.source_name,
            "source_type": self.source_config.get("source_type", ""),
            "source_url": self.source_config.get("source_url", ""),
            "connector_type": self.connector_type,
            "enabled": self.enabled,
            "license": self.source_config.get("license", ""),
            "attribution_required": bool(self.source_config.get("attribution_required", True)),
            "redistribution_allowed": bool(self.source_config.get("redistribution_allowed", False)),
            "authentication_required": bool(self.source_config.get("authentication_required", False)),
            "status": self._status.value,
            "status_reason": self._status_reason,
            "skipped_unchanged": self._skipped_unchanged,
            **self._metadata,
        }

    def report_status(self) -> dict[str, Any]:
        """Return a structured status snapshot for reporting and health-check CLI."""
        return {
            "source_id": self.source_id,
            "source_name": self.source_name,
            "connector_type": self.connector_type,
            "enabled": self.enabled,
            "status": self._status.value,
            "reason": self._status_reason,
            "warnings": list(self._warnings),
            "errors": list(self._errors),
            "checked_at": utc_now_iso(),
        }

    def run(self) -> CollectorResult:
        """Execute full isolated collector lifecycle; never raises uncaught errors out of a single source."""
        started = utc_now_iso()
        self._warnings = []
        self._errors = []
        self._skipped_unchanged = 0
        raw_items: list[dict[str, Any]] = []
        bundle = {
            "integrated_circuits": [],
            "smartphone_devices": [],
            "motherboard_revisions": [],
            "device_ic_relationships": [],
            "datasheets": [],
            "bga_pinout_references": [],
            "ic_cross_references": [],
        }

        try:
            valid, config_issues = self.validate_config()
            if not valid:
                self._status = CollectorStatus.NOT_CONFIGURED
                self._status_reason = "; ".join(config_issues) or "Source configuration incomplete."
                self._warnings.extend(config_issues)
            elif not self.enabled:
                avail = self.check_availability()
                self._status = avail
                if not self._status_reason:
                    self._status_reason = "Source is disabled in config/sources.yaml."
            else:
                avail = self.check_availability()
                self._status = avail
                if avail == CollectorStatus.READY:
                    raw_items = self.fetch_data()
                    bundle = self.normalize_data(raw_items)
        except Exception as exc:
            self._status = CollectorStatus.SOURCE_UNAVAILABLE
            self._status_reason = f"Unhandled collector exception: {exc}"
            self._errors.append(str(exc))
            self.logger.exception("Collector '%s' failed safely", self.source_id)

        return CollectorResult(
            source_id=self.source_id,
            source_name=self.source_name,
            connector_type=self.connector_type,
            status=self._status,
            started_at=started,
            finished_at=utc_now_iso(),
            raw_items=raw_items,
            normalized_bundle=bundle,
            metadata=self.collect_metadata(),
            warnings=list(self._warnings),
            errors=list(self._errors),
            skipped_unchanged=self._skipped_unchanged,
        )
