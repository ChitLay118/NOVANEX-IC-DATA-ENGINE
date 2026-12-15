"""Datasheet metadata indexing and license-respecting PDF checksum collector."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.collectors.base import BaseCollector, CollectorStatus
from src.utils.atomic import atomic_write_bytes, sha256_bytes, utc_now_iso
from src.utils.security import safe_resolve_path, sanitize_filename, validate_url
from src.utils.yaml_loader import load_yaml_file


class DatasheetCollector(BaseCollector):
    """Indexes official datasheet metadata and downloads PDFs only when redistribution is permitted."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        manifest_rel = str(self.config.get("manifest_file") or "imports/datasheets_index.json")
        self.manifest_path = safe_resolve_path(self.base_dir, manifest_rel)
        self.download_when_permitted = bool(self.config.get("download_pdfs_when_permitted", True))
        self.verify_remote_urls = bool(self.config.get("verify_remote_urls", False))
        self.raw_dir = safe_resolve_path(
            self.base_dir,
            str(self.config.get("raw_output_dir") or "data/raw/datasheets"),
        )

    def validate_config(self) -> tuple[bool, list[str]]:
        return True, []

    def check_availability(self) -> CollectorStatus:
        if not self.enabled:
            self._status_reason = "Datasheet collector disabled."
            return CollectorStatus.NOT_CONFIGURED
        self._status_reason = (
            "Datasheet index manifest present."
            if self.manifest_path.is_file()
            else "Datasheet indexer ready (no manifest entries yet)."
        )
        return CollectorStatus.READY

    def fetch_data(self) -> list[dict[str, Any]]:
        if not self.manifest_path.is_file():
            return []

        ext = self.manifest_path.suffix.lower()
        try:
            if ext in (".yaml", ".yml"):
                payload = load_yaml_file(self.manifest_path)
            else:
                payload = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._errors.append(f"Failed parsing datasheet manifest {self.manifest_path.name}: {exc}")
            return []

        entries = payload.get("datasheets", payload) if isinstance(payload, dict) else payload
        if not isinstance(entries, list):
            self._warnings.append("Datasheet manifest must contain a list or {'datasheets': [...]}.")
            return []

        results: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            item = dict(entry)
            original_url = str(item.get("original_url") or item.get("datasheet_url") or "").strip()
            redistribution_allowed = bool(item.get("redistribution_allowed", False))
            item["last_checked"] = utc_now_iso()

            if original_url and validate_url(original_url):
                if redistribution_allowed and self.download_when_permitted:
                    try:
                        resp = self.http.get(original_url, check_robots=True)
                        if resp.status_code == 200 and resp.content:
                            is_pdf = resp.content[:5] == b"%PDF-" or original_url.lower().endswith(".pdf")
                            fmt = "PDF" if is_pdf else str(item.get("file_format") or "UNKNOWN")
                            part = sanitize_filename(str(item.get("part_number") or "datasheet"))
                            local_name = f"{part}.pdf" if fmt == "PDF" else f"{part}.bin"
                            local_path = self.raw_dir / local_name
                            atomic_write_bytes(local_path, resp.content)
                            item["local_file_path"] = str(local_path.relative_to(self.base_dir))
                            item["checksum"] = sha256_bytes(resp.content)
                            item["file_size_bytes"] = len(resp.content)
                            item["file_format"] = fmt
                        else:
                            self._warnings.append(f"Datasheet HTTP {resp.status_code} for {original_url}")
                    except Exception as exc:
                        self._warnings.append(f"Datasheet download skipped for {original_url}: {exc}")
                elif self.verify_remote_urls:
                    try:
                        head_resp = self.http.head(original_url)
                        item["http_status"] = head_resp.status_code
                        clen = head_resp.headers.get("content-length")
                        if clen and clen.isdigit():
                            item["file_size_bytes"] = int(clen)
                        if head_resp.status_code >= 400:
                            item["link_broken"] = True
                    except Exception as exc:
                        item["link_broken"] = True
                        self._warnings.append(f"Datasheet HEAD check failed for {original_url}: {exc}")

            results.append(item)
        return results

    def normalize_data(self, raw_items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        normalized_docs: list[dict[str, Any]] = []
        for item in raw_items:
            enriched = dict(item)
            enriched.setdefault("_source_id", self.source_id)
            enriched.setdefault("_source_name", self.source_name)
            enriched.setdefault("_evidence_type", "OFFICIAL_DATASHEET")
            # Enforce copyright safety: never keep local_file_path if redistribution is disallowed
            if not bool(enriched.get("redistribution_allowed", False)):
                enriched["local_file_path"] = None
            normalized_docs.append(enriched)
        return {
            "integrated_circuits": [],
            "smartphone_devices": [],
            "motherboard_revisions": [],
            "device_ic_relationships": [],
            "datasheets": normalized_docs,
            "bga_pinout_references": [],
            "ic_cross_references": [],
        }
