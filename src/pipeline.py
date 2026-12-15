"""Core orchestration pipeline for NOVANEX IC DATA ENGINE."""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from pathlib import Path
from typing import Any

from src.collectors.base import CollectorResult, CollectorStatus
from src.collectors.csv_import_collector import CSVImportCollector
from src.collectors.json_import_collector import JSONImportCollector
from src.collectors.registry import SourceRegistry
from src.database.repository import DatabaseRepository
from src.exporters.export_manager import ExportManager
from src.indexers.dataset_indexer import DatasetIndexer
from src.normalizers.record_normalizer import RecordNormalizer
from src.reporters.report_generator import ReportGenerator
from src.utils.atomic import utc_now_iso
from src.utils.http_client import HttpClient
from src.utils.security import safe_resolve_path
from src.utils.yaml_loader import load_yaml_file
from src.validators.deduplicator import Deduplicator, VerificationEngine
from src.validators.schema_validator import SchemaValidator

logger = logging.getLogger("novanex.pipeline")


class NovanexPipeline:
    """Coordinates collection, normalization, validation, SQLite storage, indexing, export, and reporting."""

    def __init__(
        self,
        base_dir: Path | None = None,
        http_client: HttpClient | None = None,
        readonly: bool = False,
    ) -> None:
        self.base_dir = (base_dir or Path(".")).resolve()
        self.http_client = http_client

        config_dir = self.base_dir / "config"
        self.settings: dict[str, Any] = (
            load_yaml_file(config_dir / "settings.yaml") if (config_dir / "settings.yaml").is_file() else {}
        )
        self.schema_cfg: dict[str, Any] = (
            load_yaml_file(config_dir / "schema.yaml") if (config_dir / "schema.yaml").is_file() else {}
        )
        self.sources_path = config_dir / "sources.yaml"

        paths_cfg = self.settings.get("paths", {})
        self.raw_dir = safe_resolve_path(self.base_dir, str(paths_cfg.get("raw_dir", "data/raw")))
        self.normalized_dir = safe_resolve_path(
            self.base_dir, str(paths_cfg.get("normalized_dir", "data/normalized"))
        )
        self.master_db_path = safe_resolve_path(
            self.base_dir, str(paths_cfg.get("master_db", "data/master/novanex_ic_database.sqlite"))
        )
        self.exports_dir = safe_resolve_path(self.base_dir, str(paths_cfg.get("exports_dir", "data/exports")))
        self.reports_dir = safe_resolve_path(self.base_dir, str(paths_cfg.get("reports_dir", "reports")))

        if not readonly:
            self._ensure_directory_skeleton()

        db_cfg = self.settings.get("database", {})
        self.repo = DatabaseRepository(
            self.master_db_path,
            busy_timeout_ms=int(db_cfg.get("busy_timeout_ms", 5000)),
        )
        self.registry = SourceRegistry(self.sources_path, self.settings, base_dir=self.base_dir)
        if not readonly:
            self.repo.initialize()
            self.repo.sync_sources_registry(self.registry.list_sources())
            self.repo.checkpoint_wal()

        self.normalizer = RecordNormalizer()
        self.validator = SchemaValidator()
        self.verifier = VerificationEngine(self.schema_cfg)
        self.deduplicator = Deduplicator(self.verifier)
        self.indexer = DatasetIndexer(self.normalized_dir)
        self.exporter = ExportManager(self.exports_dir, self.settings, db_path=self.master_db_path)
        self.reporter = ReportGenerator(self.reports_dir)

    def _ensure_directory_skeleton(self) -> None:
        for rel in (
            "data/raw/github",
            "data/raw/manufacturers",
            "data/raw/repair_databases",
            "data/raw/smartphone_specs",
            "data/raw/datasheets",
            "data/normalized/emmc",
            "data/normalized/emcp",
            "data/normalized/ufs",
            "data/normalized/umcp",
            "data/normalized/nand",
            "data/normalized/lpddr",
            "data/normalized/ram",
            "data/normalized/smartphones",
            "data/normalized/motherboards",
            "data/normalized/manufacturers",
            "data/normalized/datasheets",
            "data/master",
            "data/exports/metadata",
            "imports/templates",
            "reports",
        ):
            (self.base_dir / rel).mkdir(parents=True, exist_ok=True)

    def sync(
        self,
        source_filter: str | None = None,
        type_filter: str | None = None,
        full_scan: bool = False,
        rebuild: bool = False,
    ) -> dict[str, Any]:
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        started_at = utc_now_iso()

        if self.settings.get("database", {}).get("backup_before_sync", True) and self.master_db_path.is_file():
            retention = int(self.settings.get("database", {}).get("backup_retention_count", 5))
            self.repo.create_backup(retention_count=retention)

        if rebuild:
            self._rebuild_master_database_staging()

        selected_sources = self.registry.filter_sources(source_filter)
        if not selected_sources and source_filter:
            logger.warning("No sources matched filter '%s'.", source_filter)

        combined_raw_bundle: dict[str, list[dict[str, Any]]] = {
            "integrated_circuits": [],
            "smartphone_devices": [],
            "motherboard_revisions": [],
            "device_ic_relationships": [],
            "datasheets": [],
            "bga_pinout_references": [],
            "ic_cross_references": [],
        }

        source_statuses: list[dict[str, Any]] = []
        failed_sources: list[str] = []

        for src_entry in selected_sources:
            collector = self.registry.build_collector(src_entry, http_client=self.http_client)
            if full_scan and hasattr(collector, "_state"):
                # Force fresh revision evaluation on full scan
                collector._state = {"repositories": {}, "files": {}}  # type: ignore[attr-defined]
            if full_scan and src_entry.get("connector_type") == "DatasheetCollector":
                collector.verify_remote_urls = True  # type: ignore[attr-defined]

            result: CollectorResult = collector.run()
            self.repo.update_source_status(result.source_id, result.status.value, result.finished_at)

            if result.errors or (
                collector.enabled
                and result.status
                in (CollectorStatus.API_UNAVAILABLE, CollectorStatus.SOURCE_UNAVAILABLE)
            ):
                failed_sources.append(result.source_id)

            source_statuses.append(
                {
                    "source_id": result.source_id,
                    "source_name": result.source_name,
                    "connector_type": result.connector_type,
                    "enabled": collector.enabled,
                    "status": result.status.value,
                    "reason": result.metadata.get("status_reason", ""),
                    "records_collected": result.total_normalized,
                    "skipped_unchanged": result.skipped_unchanged,
                    "warnings": result.warnings,
                    "errors": result.errors,
                    "checked_at": result.finished_at,
                }
            )

            for bucket, rows in result.normalized_bundle.items():
                combined_raw_bundle[bucket].extend(rows)

        if type_filter:
            target_mt = type_filter.strip().lower()
            combined_raw_bundle["integrated_circuits"] = [
                r
                for r in combined_raw_bundle["integrated_circuits"]
                if str(r.get("memory_type") or r.get("type") or "").strip().lower() == target_mt
                or target_mt in str(r.get("interface") or "").strip().lower()
            ]

        return self._process_and_publish(
            run_id=run_id,
            mode="full-scan" if full_scan else "sync",
            started_at=started_at,
            raw_bundle=combined_raw_bundle,
            source_statuses=source_statuses,
            failed_sources=failed_sources,
            type_filter=type_filter,
        )

    def import_file(self, file_path: Path) -> dict[str, Any]:
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        started_at = utc_now_iso()
        resolved = safe_resolve_path(self.base_dir, file_path)
        ext = resolved.suffix.lower()

        if ext == ".csv":
            src_cfg = {
                "source_id": "manual_csv_imports",
                "source_name": f"Manual CSV Import ({resolved.name})",
                "source_type": "manual_csv",
                "connector_type": "CSVImportCollector",
                "enabled": True,
                "configuration": {"import_dir": str(resolved.parent)},
            }
            collector = CSVImportCollector(
                src_cfg, settings=self.settings, http_client=self.http_client, base_dir=self.base_dir, target_file=resolved
            )
        elif ext in (".json", ".yaml", ".yml"):
            src_cfg = {
                "source_id": "manual_json_imports",
                "source_name": f"Manual JSON/YAML Import ({resolved.name})",
                "source_type": "manual_json",
                "connector_type": "JSONImportCollector",
                "enabled": True,
                "configuration": {"import_dir": str(resolved.parent)},
            }
            collector = JSONImportCollector(
                src_cfg, settings=self.settings, http_client=self.http_client, base_dir=self.base_dir, target_file=resolved
            )
        else:
            raise ValueError(f"Unsupported import file format '{ext}'. Expected .csv, .json, .yaml, or .yml.")

        result = collector.run()
        if result.errors:
            raise ValueError(f"Import validation failed: {'; '.join(result.errors)}")

        status_entry = {
            "source_id": result.source_id,
            "source_name": result.source_name,
            "connector_type": result.connector_type,
            "enabled": True,
            "status": result.status.value,
            "reason": result.metadata.get("status_reason", ""),
            "records_collected": result.total_normalized,
            "skipped_unchanged": 0,
            "warnings": result.warnings,
            "errors": result.errors,
            "checked_at": result.finished_at,
        }

        return self._process_and_publish(
            run_id=run_id,
            mode=f"import:{resolved.name}",
            started_at=started_at,
            raw_bundle=result.normalized_bundle,
            source_statuses=[status_entry],
            failed_sources=[],
        )

    def _process_and_publish(
        self,
        run_id: str,
        mode: str,
        started_at: str,
        raw_bundle: dict[str, list[dict[str, Any]]],
        source_statuses: list[dict[str, Any]],
        failed_sources: list[str],
        type_filter: str | None = None,
    ) -> dict[str, Any]:
        normalized = self.normalizer.normalize_bundle(raw_bundle)
        validation = self.validator.validate_bundle(normalized)
        deduped = self.deduplicator.process_bundle(validation.valid_bundle)

        db_changes = self.repo.persist_deduplicated_data(
            ics=deduped.integrated_circuits,
            smartphones=deduped.smartphone_devices,
            motherboards=deduped.motherboard_revisions,
            relationships=deduped.device_ic_relationships,
            datasheets=deduped.datasheets,
            bga_pinouts=deduped.bga_pinout_references,
            cross_references=deduped.ic_cross_references,
            conflicts=deduped.conflicts,
        )

        finished_at = utc_now_iso()
        run_summary = {
            "run_id": run_id,
            "mode": mode,
            "started_at": started_at,
            "finished_at": finished_at,
            "status": "COMPLETED_WITH_SOURCE_WARNINGS" if failed_sources else "SUCCESS",
            "sources_processed": len(source_statuses),
            "sources_failed": len(failed_sources),
            "failed_sources": failed_sources,
            "new_records": db_changes["new_records"],
            "updated_records": db_changes["updated_records"],
            "unchanged_records": db_changes["unchanged_records"],
            "duplicate_records": len(deduped.duplicates),
            "conflict_records": len(deduped.conflicts),
            "validation_errors": validation.error_count,
            "validation_warnings": validation.warning_count,
            "manifest_datasets": [],
        }
        self.repo.record_collection_run(run_summary)
        self.repo.checkpoint_wal()

        snapshot = self.repo.fetch_all_for_export()
        stats = self.repo.get_statistics()
        self.indexer.write_normalized_datasets(snapshot)
        self.repo.checkpoint_wal()
        manifest = self.exporter.export_all(snapshot, stats, dataset_filter=type_filter)
        run_summary["manifest_datasets"] = list(manifest.get("datasets", {}).keys())

        self.reporter.write_sync_reports(
            run_summary=run_summary,
            source_statuses=source_statuses,
            validation_report=validation.to_report_dict(),
            duplicates=deduped.duplicates,
            conflicts=deduped.conflicts,
            db_conflicts=snapshot["data_conflicts"],
            collection_runs=snapshot["collection_runs"],
        )
        return run_summary

    def _rebuild_master_database_staging(self) -> None:
        """Rebuild empty canonical SQLite atomically in a temp location before re-syncing."""
        tmp_db = self.master_db_path.parent / f".{self.master_db_path.name}.rebuild.tmp"
        if tmp_db.exists():
            tmp_db.unlink()
        staging_repo = DatabaseRepository(tmp_db)
        staging_repo.initialize()
        staging_repo.sync_sources_registry(self.registry.list_sources())
        import os

        os.replace(tmp_db, self.master_db_path)
        self.repo = DatabaseRepository(self.master_db_path)

    def validate(self) -> dict[str, Any]:
        ok, db_msgs = self.repo.check_integrity()
        snapshot = self.repo.fetch_all_for_export()
        val_result = self.validator.validate_bundle(
            {
                "integrated_circuits": snapshot["integrated_circuits"],
                "smartphone_devices": snapshot["smartphone_devices"],
                "motherboard_revisions": snapshot["motherboard_revisions"],
                "device_ic_relationships": snapshot["device_ic_relationships"],
                "datasheets": snapshot["datasheets"],
                "bga_pinout_references": snapshot["bga_pinout_references"],
                "ic_cross_references": snapshot["ic_cross_references"],
            }
        )
        report = {
            "sqlite_integrity_ok": ok,
            "sqlite_messages": db_msgs,
            **val_result.to_report_dict(),
        }
        self.reporter.write_validation_report(report)
        return report

    def export(self, dataset_type: str | None = None) -> dict[str, Any]:
        snapshot = self.repo.fetch_all_for_export()
        stats = self.repo.get_statistics()
        self.indexer.write_normalized_datasets(snapshot)
        return self.exporter.export_all(snapshot, stats, dataset_filter=dataset_type)

    def stats(self) -> dict[str, Any]:
        return self.repo.get_statistics()

    def list_sources(self) -> list[dict[str, Any]]:
        return self.repo.fetch_all_for_export()["sources"]

    def health_check(self) -> dict[str, Any]:
        statuses: list[dict[str, Any]] = []
        for entry in self.registry.list_sources():
            collector = self.registry.build_collector(entry, http_client=self.http_client)
            valid, issues = collector.validate_config()
            if not valid:
                collector._status = CollectorStatus.NOT_CONFIGURED
                collector._status_reason = "; ".join(issues)
            else:
                collector._status = collector.check_availability()
            self.repo.update_source_status(collector.source_id, collector._status.value, utc_now_iso())
            statuses.append(collector.report_status())

        self.reporter.write_health_report(statuses)
        db_ok, db_msgs = self.repo.check_integrity()
        return {
            "checked_at": utc_now_iso(),
            "sqlite_integrity_ok": db_ok,
            "sqlite_messages": db_msgs,
            "sources": statuses,
        }
