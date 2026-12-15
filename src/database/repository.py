"""Transaction-safe SQLite repository with incremental upserts, atomic backups, and FTS5 search."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Iterator

from src.database.migrations import apply_migrations
from src.normalizers.manufacturer import make_manufacturer_id
from src.utils.atomic import sha256_bytes, utc_now_iso


def _record_hash(payload: dict[str, Any], ignore_keys: tuple[str, ...] = ("last_updated", "first_seen", "source_records")) -> str:
    clean = {k: v for k, v in payload.items() if k not in ignore_keys}
    raw = json.dumps(clean, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return sha256_bytes(raw)


class DatabaseRepository:
    """Manages canonical SQLite persistence, incremental diffs, backups, and queries."""

    def __init__(self, db_path: Path, busy_timeout_ms: int = 5000) -> None:
        self.db_path = db_path
        self.busy_timeout_ms = busy_timeout_ms
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    @contextlib.contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=self.busy_timeout_ms / 1000.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms};")
        conn.execute("PRAGMA journal_mode = DELETE;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            apply_migrations(conn)

    def checkpoint_wal(self) -> None:
        """No-op compatibility hook; DELETE journal mode writes directly to main SQLite file."""
        return None

    def create_backup(self, retention_count: int = 5) -> Path | None:
        if not self.db_path.is_file():
            return None
        backup_dir = self.db_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = utc_now_iso().replace(":", "-")
        backup_path = backup_dir / f"{self.db_path.stem}_{stamp}.sqlite"
        tmp_backup = backup_dir / f".{backup_path.name}.tmp"

        with self.connect() as src_conn:
            dst_conn = sqlite3.connect(str(tmp_backup))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()

        os.replace(tmp_backup, backup_path)
        existing = sorted(backup_dir.glob(f"{self.db_path.stem}_*.sqlite"))
        for old in existing[:-retention_count] if retention_count > 0 else []:
            old.unlink(missing_ok=True)
        return backup_path

    def check_integrity(self) -> tuple[bool, list[str]]:
        if not self.db_path.is_file():
            return False, ["Master SQLite database file does not exist."]
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("PRAGMA integrity_check;").fetchall()
            messages = [str(r[0]) for r in rows]
            fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
            if fk_rows:
                messages.extend([f"Foreign key violation: {dict(r)}" for r in fk_rows])
            ok = messages == ["ok"] and not fk_rows
            return ok, messages
        finally:
            conn.close()

    def sync_sources_registry(self, sources: list[dict[str, Any]]) -> None:
        with self.connect() as conn:
            apply_migrations(conn)
            with conn:
                for src in sources:
                    conn.execute(
                        """
                        INSERT INTO sources (
                            source_id, source_name, source_type, source_url, connector_type,
                            enabled, update_frequency, license, attribution_required,
                            redistribution_allowed, authentication_required, configuration_json,
                            last_sync, last_status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source_id) DO UPDATE SET
                            source_name = excluded.source_name,
                            source_type = excluded.source_type,
                            source_url = excluded.source_url,
                            connector_type = excluded.connector_type,
                            enabled = excluded.enabled,
                            update_frequency = excluded.update_frequency,
                            license = excluded.license,
                            attribution_required = excluded.attribution_required,
                            redistribution_allowed = excluded.redistribution_allowed,
                            authentication_required = excluded.authentication_required,
                            configuration_json = excluded.configuration_json,
                            last_sync = COALESCE(excluded.last_sync, sources.last_sync),
                            last_status = COALESCE(excluded.last_status, sources.last_status)
                        """,
                        (
                            src.get("source_id", ""),
                            src.get("source_name", ""),
                            src.get("source_type", ""),
                            src.get("source_url", "") or "",
                            src.get("connector_type", ""),
                            1 if src.get("enabled") else 0,
                            src.get("update_frequency", "weekly"),
                            src.get("license", ""),
                            1 if src.get("attribution_required", True) else 0,
                            1 if src.get("redistribution_allowed", False) else 0,
                            1 if src.get("authentication_required", False) else 0,
                            json.dumps(src.get("configuration") or {}, ensure_ascii=False),
                            src.get("last_sync"),
                            src.get("last_status", "NOT_CONFIGURED"),
                        ),
                    )

    def update_source_status(self, source_id: str, status: str, synced_at: str) -> None:
        with self.connect() as conn:
            with conn:
                conn.execute(
                    "UPDATE sources SET last_status = ?, last_sync = ? WHERE source_id = ?",
                    (status, synced_at, source_id),
                )

    def persist_deduplicated_data(
        self,
        ics: list[dict[str, Any]],
        smartphones: list[dict[str, Any]],
        motherboards: list[dict[str, Any]],
        relationships: list[dict[str, Any]],
        datasheets: list[dict[str, Any]],
        bga_pinouts: list[dict[str, Any]],
        cross_references: list[dict[str, Any]],
        conflicts: list[dict[str, Any]],
    ) -> dict[str, int]:
        """Atomically persist all validated records and return change counters."""
        counts = {"new_records": 0, "updated_records": 0, "unchanged_records": 0}
        now = utc_now_iso()

        with self.connect() as conn:
            apply_migrations(conn)
            with conn:
                # 1. Manufacturers (IC + Smartphone brands)
                for ic in ics:
                    self._ensure_manufacturer(conn, ic["manufacturer"], "SEMICONDUCTOR", now)
                for dev in smartphones:
                    self._ensure_manufacturer(conn, dev["brand"], "SMARTPHONE_OEM", now)

                # 2. Integrated Circuits
                for ic in ics:
                    self._ensure_sources_exist(conn, ic.get("source_ids", []))
                    mfr_id = make_manufacturer_id(ic["manufacturer"])
                    rhash = _record_hash(ic)
                    existing = conn.execute(
                        "SELECT record_hash, verification_status, source_ids_json FROM integrated_circuits WHERE ic_id = ?",
                        (ic["ic_id"],),
                    ).fetchone()
                    if existing is None:
                        counts["new_records"] += 1
                        conn.execute(
                            """
                            INSERT INTO integrated_circuits (
                                ic_id, manufacturer_id, manufacturer, part_number,
                                alternate_part_numbers_json, memory_type, capacity, capacity_unit,
                                interface, interface_version, package_type, package_dimensions,
                                pin_count, voltage, speed_information, datasheet_url, product_status,
                                source_ids_json, verification_status, evidence_type, confidence_score,
                                record_hash, first_seen, last_updated
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                ic["ic_id"],
                                mfr_id,
                                ic["manufacturer"],
                                ic["part_number"],
                                json.dumps(ic.get("alternate_part_numbers", []), ensure_ascii=False),
                                ic["memory_type"],
                                ic.get("capacity"),
                                ic.get("capacity_unit", ""),
                                ic.get("interface", ""),
                                ic.get("interface_version", ""),
                                ic.get("package_type", ""),
                                ic.get("package_dimensions", ""),
                                ic.get("pin_count"),
                                ic.get("voltage", ""),
                                ic.get("speed_information", ""),
                                ic.get("datasheet_url", ""),
                                ic.get("product_status", ""),
                                json.dumps(ic.get("source_ids", []), ensure_ascii=False),
                                ic["verification_status"],
                                ic["evidence_type"],
                                ic["confidence_score"],
                                rhash,
                                ic.get("first_seen", now),
                                now,
                            ),
                        )
                        self._log_verification(
                            conn, "integrated_circuit", ic["ic_id"], None,
                            ic["verification_status"], ic["confidence_score"], ic["evidence_type"],
                            "Initial record ingestion", now,
                        )
                    elif existing["record_hash"] != rhash:
                        counts["updated_records"] += 1
                        merged_sources = list(
                            dict.fromkeys(json.loads(existing["source_ids_json"]) + ic.get("source_ids", []))
                        )
                        conn.execute(
                            """
                            UPDATE integrated_circuits SET
                                manufacturer_id = ?, manufacturer = ?, part_number = ?,
                                alternate_part_numbers_json = ?, memory_type = ?, capacity = ?,
                                capacity_unit = ?, interface = ?, interface_version = ?,
                                package_type = ?, package_dimensions = ?, pin_count = ?,
                                voltage = ?, speed_information = ?, datasheet_url = ?,
                                product_status = ?, source_ids_json = ?, verification_status = ?,
                                evidence_type = ?, confidence_score = ?, record_hash = ?,
                                last_updated = ?
                            WHERE ic_id = ?
                            """,
                            (
                                mfr_id,
                                ic["manufacturer"],
                                ic["part_number"],
                                json.dumps(ic.get("alternate_part_numbers", []), ensure_ascii=False),
                                ic["memory_type"],
                                ic.get("capacity"),
                                ic.get("capacity_unit", ""),
                                ic.get("interface", ""),
                                ic.get("interface_version", ""),
                                ic.get("package_type", ""),
                                ic.get("package_dimensions", ""),
                                ic.get("pin_count"),
                                ic.get("voltage", ""),
                                ic.get("speed_information", ""),
                                ic.get("datasheet_url", ""),
                                ic.get("product_status", ""),
                                json.dumps(merged_sources, ensure_ascii=False),
                                ic["verification_status"],
                                ic["evidence_type"],
                                ic["confidence_score"],
                                rhash,
                                now,
                                ic["ic_id"],
                            ),
                        )
                        if existing["verification_status"] != ic["verification_status"]:
                            self._log_verification(
                                conn, "integrated_circuit", ic["ic_id"],
                                existing["verification_status"], ic["verification_status"],
                                ic["confidence_score"], ic["evidence_type"],
                                "Incremental update verification state change", now,
                            )
                    else:
                        counts["unchanged_records"] += 1

                    self._persist_source_records(conn, "integrated_circuit", ic["ic_id"], ic.get("source_records", []))
                    self._upsert_fts(
                        conn,
                        "integrated_circuit",
                        ic["ic_id"],
                        part_number=ic["part_number"],
                        alternate_part_numbers=" ".join(ic.get("alternate_part_numbers", [])),
                        model_name="",
                        codename="",
                        manufacturer_name=ic["manufacturer"],
                    )

                # 3. Smartphones
                for dev in smartphones:
                    self._ensure_sources_exist(conn, dev.get("source_ids", []))
                    rhash = _record_hash(dev)
                    existing = conn.execute(
                        "SELECT record_hash, source_ids_json FROM smartphone_devices WHERE device_id = ?",
                        (dev["device_id"],),
                    ).fetchone()
                    if existing is None:
                        counts["new_records"] += 1
                        conn.execute(
                            """
                            INSERT INTO smartphone_devices (
                                device_id, brand, model_name, model_number, codename, release_year,
                                soc, ram_configurations_json, storage_configurations_json, storage_type,
                                motherboard_id, source_ids_json, verification_status, evidence_type,
                                record_hash, first_seen, last_updated
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                dev["device_id"],
                                dev["brand"],
                                dev["model_name"],
                                dev.get("model_number", ""),
                                dev.get("codename", ""),
                                dev.get("release_year"),
                                dev.get("soc", ""),
                                json.dumps(dev.get("ram_configurations", []), ensure_ascii=False),
                                json.dumps(dev.get("storage_configurations", []), ensure_ascii=False),
                                dev.get("storage_type", ""),
                                dev.get("motherboard_id", ""),
                                json.dumps(dev.get("source_ids", []), ensure_ascii=False),
                                dev["verification_status"],
                                dev.get("evidence_type", "DEVICE_SPEC_SHEET"),
                                rhash,
                                dev.get("first_seen", now),
                                now,
                            ),
                        )
                    elif existing["record_hash"] != rhash:
                        counts["updated_records"] += 1
                        merged_sources = list(
                            dict.fromkeys(json.loads(existing["source_ids_json"]) + dev.get("source_ids", []))
                        )
                        conn.execute(
                            """
                            UPDATE smartphone_devices SET
                                brand = ?, model_name = ?, model_number = ?, codename = ?,
                                release_year = ?, soc = ?, ram_configurations_json = ?,
                                storage_configurations_json = ?, storage_type = ?,
                                motherboard_id = ?, source_ids_json = ?, verification_status = ?,
                                evidence_type = ?, record_hash = ?, last_updated = ?
                            WHERE device_id = ?
                            """,
                            (
                                dev["brand"],
                                dev["model_name"],
                                dev.get("model_number", ""),
                                dev.get("codename", ""),
                                dev.get("release_year"),
                                dev.get("soc", ""),
                                json.dumps(dev.get("ram_configurations", []), ensure_ascii=False),
                                json.dumps(dev.get("storage_configurations", []), ensure_ascii=False),
                                dev.get("storage_type", ""),
                                dev.get("motherboard_id", ""),
                                json.dumps(merged_sources, ensure_ascii=False),
                                dev["verification_status"],
                                dev.get("evidence_type", "DEVICE_SPEC_SHEET"),
                                rhash,
                                now,
                                dev["device_id"],
                            ),
                        )
                    else:
                        counts["unchanged_records"] += 1

                    self._persist_source_records(conn, "smartphone_device", dev["device_id"], dev.get("source_records", []))
                    self._upsert_fts(
                        conn,
                        "smartphone_device",
                        dev["device_id"],
                        part_number=dev.get("model_number", ""),
                        alternate_part_numbers="",
                        model_name=dev["model_name"],
                        codename=dev.get("codename", ""),
                        manufacturer_name=dev["brand"],
                    )

                # 4. Motherboard revisions
                for mb in motherboards:
                    self._ensure_sources_exist(conn, [mb["source_id"]])
                    dev_exists = None
                    if mb.get("device_id"):
                        dev_exists = conn.execute(
                            "SELECT 1 FROM smartphone_devices WHERE device_id = ?",
                            (mb["device_id"],),
                        ).fetchone()
                    conn.execute(
                        """
                        INSERT INTO motherboard_revisions (
                            motherboard_id, device_id, board_code, revision, region, source_id, notes, last_updated
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(motherboard_id) DO UPDATE SET
                            board_code = excluded.board_code,
                            revision = excluded.revision,
                            region = excluded.region,
                            notes = excluded.notes,
                            last_updated = excluded.last_updated
                        """,
                        (
                            mb["motherboard_id"],
                            mb["device_id"] if dev_exists else None,
                            mb["board_code"],
                            mb.get("revision", ""),
                            mb.get("region", ""),
                            mb["source_id"],
                            mb.get("notes", ""),
                            now,
                        ),
                    )

                # 5. Device-to-IC Relationships (only when both entities exist)
                for rel in relationships:
                    self._ensure_sources_exist(conn, [rel["source_id"]])
                    dev_ok = conn.execute(
                        "SELECT 1 FROM smartphone_devices WHERE device_id = ?", (rel["device_id"],)
                    ).fetchone()
                    ic_ok = conn.execute(
                        "SELECT 1 FROM integrated_circuits WHERE ic_id = ?", (rel["ic_id"],)
                    ).fetchone()
                    if not (dev_ok and ic_ok):
                        continue
                    existing_rel = conn.execute(
                        "SELECT 1 FROM device_ic_relationships WHERE relationship_id = ?",
                        (rel["relationship_id"],),
                    ).fetchone()
                    if existing_rel is None:
                        counts["new_records"] += 1
                    else:
                        counts["unchanged_records"] += 1
                    conn.execute(
                        """
                        INSERT INTO device_ic_relationships (
                            relationship_id, device_id, ic_id, relationship_type, board_revision,
                            region, source_id, evidence_type, verification_status, confidence_score,
                            notes, last_updated
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(relationship_id) DO UPDATE SET
                            verification_status = excluded.verification_status,
                            confidence_score = excluded.confidence_score,
                            notes = excluded.notes,
                            last_updated = excluded.last_updated
                        """,
                        (
                            rel["relationship_id"],
                            rel["device_id"],
                            rel["ic_id"],
                            rel["relationship_type"],
                            rel.get("board_revision", ""),
                            rel.get("region", ""),
                            rel["source_id"],
                            rel["evidence_type"],
                            rel["verification_status"],
                            rel["confidence_score"],
                            rel.get("notes", ""),
                            now,
                        ),
                    )

                # 6. Datasheets
                for doc in datasheets:
                    self._ensure_sources_exist(conn, [doc["source_id"]])
                    existing_doc = conn.execute(
                        "SELECT 1 FROM datasheets WHERE document_id = ?", (doc["document_id"],)
                    ).fetchone()
                    if existing_doc is None:
                        counts["new_records"] += 1
                    else:
                        counts["updated_records"] += 1
                    conn.execute(
                        """
                        INSERT INTO datasheets (
                            document_id, manufacturer, part_number, document_title, original_url,
                            local_file_path, checksum, file_format, file_size_bytes,
                            redistribution_allowed, license_notes, source_id, last_checked
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(document_id) DO UPDATE SET
                            document_title = excluded.document_title,
                            local_file_path = excluded.local_file_path,
                            checksum = excluded.checksum,
                            file_size_bytes = excluded.file_size_bytes,
                            redistribution_allowed = excluded.redistribution_allowed,
                            last_checked = excluded.last_checked
                        """,
                        (
                            doc["document_id"],
                            doc["manufacturer"],
                            doc["part_number"],
                            doc["document_title"],
                            doc["original_url"],
                            doc.get("local_file_path"),
                            doc.get("checksum", ""),
                            doc.get("file_format", "PDF"),
                            doc.get("file_size_bytes"),
                            1 if doc.get("redistribution_allowed") else 0,
                            doc.get("license_notes", ""),
                            doc["source_id"],
                            doc.get("last_checked", now),
                        ),
                    )

                # 7. BGA Pinouts & Cross-References
                for bga in bga_pinouts:
                    self._ensure_sources_exist(conn, [bga["source_id"]])
                    conn.execute(
                        """
                        INSERT INTO bga_pinout_references (
                            pinout_id, part_number, package_type, pin_count, ball_pitch,
                            package_dimensions, pinout_reference_url, pinout_notes, source_id, last_updated
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(pinout_id) DO UPDATE SET
                            package_type = excluded.package_type,
                            pin_count = excluded.pin_count,
                            ball_pitch = excluded.ball_pitch,
                            pinout_notes = excluded.pinout_notes,
                            last_updated = excluded.last_updated
                        """,
                        (
                            bga["pinout_id"],
                            bga["part_number"],
                            bga.get("package_type", ""),
                            bga.get("pin_count"),
                            bga.get("ball_pitch", ""),
                            bga.get("package_dimensions", ""),
                            bga.get("pinout_reference_url", ""),
                            bga.get("pinout_notes", ""),
                            bga["source_id"],
                            now,
                        ),
                    )

                for xref in cross_references:
                    self._ensure_sources_exist(conn, [xref["source_id"]])
                    conn.execute(
                        """
                        INSERT INTO ic_cross_references (
                            xref_id, primary_part_number, equivalent_part_number,
                            compatibility_level, notes, source_id, last_updated
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(xref_id) DO UPDATE SET
                            compatibility_level = excluded.compatibility_level,
                            notes = excluded.notes,
                            last_updated = excluded.last_updated
                        """,
                        (
                            xref["xref_id"],
                            xref["primary_part_number"],
                            xref["equivalent_part_number"],
                            xref.get("compatibility_level", "PIN_COMPATIBLE_REVIEW"),
                            xref.get("notes", ""),
                            xref["source_id"],
                            now,
                        ),
                    )

                # 8. Conflicts (preserve every detected conflict)
                for c in conflicts:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO data_conflicts (
                            entity_type, record_id, field_name, existing_value,
                            existing_sources_json, conflicting_value, conflicting_sources_json,
                            resolution_status, detected_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            c["entity_type"],
                            c["record_id"],
                            c["field_name"],
                            str(c.get("existing_value", "")),
                            json.dumps(c.get("existing_sources", []), ensure_ascii=False),
                            str(c.get("conflicting_value", "")),
                            json.dumps(c.get("conflicting_sources", []), ensure_ascii=False),
                            c.get("resolution_status", "OPEN"),
                            c.get("detected_at", now),
                        ),
                    )

        return counts

    def record_collection_run(self, run_summary: dict[str, Any]) -> None:
        with self.connect() as conn:
            apply_migrations(conn)
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO collection_runs (
                        run_id, mode, started_at, finished_at, status,
                        sources_processed, sources_failed, new_records,
                        updated_records, unchanged_records, duplicate_records,
                        conflict_records, summary_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_summary["run_id"],
                        run_summary["mode"],
                        run_summary["started_at"],
                        run_summary.get("finished_at"),
                        run_summary["status"],
                        run_summary.get("sources_processed", 0),
                        run_summary.get("sources_failed", 0),
                        run_summary.get("new_records", 0),
                        run_summary.get("updated_records", 0),
                        run_summary.get("unchanged_records", 0),
                        run_summary.get("duplicate_records", 0),
                        run_summary.get("conflict_records", 0),
                        json.dumps(run_summary, ensure_ascii=False),
                    ),
                )

    def search_fts(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        if not query or not query.strip():
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT entity_type, entity_id, part_number, alternate_part_numbers,
                       model_name, codename, manufacturer_name
                FROM fts_search_index
                WHERE fts_search_index MATCH ?
                LIMIT ?
                """,
                (query.strip(), limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def fetch_all_for_export(self) -> dict[str, list[dict[str, Any]]]:
        if not self.db_path.is_file():
            self.initialize()
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            ics = []
            for row in conn.execute("SELECT * FROM integrated_circuits ORDER BY manufacturer, part_number"):
                d = dict(row)
                d["alternate_part_numbers"] = json.loads(d.pop("alternate_part_numbers_json", "[]"))
                d["source_ids"] = json.loads(d.pop("source_ids_json", "[]"))
                d.pop("record_hash", None)
                ics.append(d)

            smartphones = []
            for row in conn.execute("SELECT * FROM smartphone_devices ORDER BY brand, model_name"):
                d = dict(row)
                d["ram_configurations"] = json.loads(d.pop("ram_configurations_json", "[]"))
                d["storage_configurations"] = json.loads(d.pop("storage_configurations_json", "[]"))
                d["source_ids"] = json.loads(d.pop("source_ids_json", "[]"))
                d.pop("record_hash", None)
                smartphones.append(d)

            manufacturers = [
                dict(r) for r in conn.execute("SELECT * FROM manufacturers ORDER BY name")
            ]
            motherboards = [
                dict(r) for r in conn.execute("SELECT * FROM motherboard_revisions ORDER BY board_code")
            ]
            relationships = [
                dict(r) for r in conn.execute("SELECT * FROM device_ic_relationships ORDER BY device_id, ic_id")
            ]
            datasheets = []
            for r in conn.execute("SELECT * FROM datasheets ORDER BY manufacturer, part_number"):
                d = dict(r)
                d["redistribution_allowed"] = bool(d.get("redistribution_allowed"))
                datasheets.append(d)

            bga_pinouts = [
                dict(r) for r in conn.execute("SELECT * FROM bga_pinout_references ORDER BY part_number")
            ]
            cross_refs = [
                dict(r) for r in conn.execute("SELECT * FROM ic_cross_references ORDER BY primary_part_number")
            ]
            sources = []
            for r in conn.execute("SELECT * FROM sources ORDER BY source_id"):
                d = dict(r)
                d["enabled"] = bool(d.get("enabled"))
                d["attribution_required"] = bool(d.get("attribution_required"))
                d["redistribution_allowed"] = bool(d.get("redistribution_allowed"))
                d["authentication_required"] = bool(d.get("authentication_required"))
                d["configuration"] = json.loads(d.pop("configuration_json", "{}"))
                sources.append(d)

            conflicts = [
                dict(r) for r in conn.execute("SELECT * FROM data_conflicts ORDER BY conflict_id")
            ]
            runs = [
                dict(r) for r in conn.execute("SELECT * FROM collection_runs ORDER BY started_at DESC LIMIT 50")
            ]

            return {
                "integrated_circuits": ics,
                "smartphone_devices": smartphones,
                "manufacturers": manufacturers,
                "motherboard_revisions": motherboards,
                "device_ic_relationships": relationships,
                "datasheets": datasheets,
                "bga_pinout_references": bga_pinouts,
                "ic_cross_references": cross_refs,
                "sources": sources,
                "data_conflicts": conflicts,
                "collection_runs": runs,
            }
        finally:
            conn.close()

    def get_statistics(self) -> dict[str, Any]:
        if not self.db_path.is_file():
            self.initialize()
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        try:
            counts = {
                "integrated_circuits": conn.execute("SELECT COUNT(*) FROM integrated_circuits").fetchone()[0],
                "smartphone_devices": conn.execute("SELECT COUNT(*) FROM smartphone_devices").fetchone()[0],
                "manufacturers": conn.execute("SELECT COUNT(*) FROM manufacturers").fetchone()[0],
                "motherboard_revisions": conn.execute("SELECT COUNT(*) FROM motherboard_revisions").fetchone()[0],
                "device_ic_relationships": conn.execute("SELECT COUNT(*) FROM device_ic_relationships").fetchone()[0],
                "datasheets": conn.execute("SELECT COUNT(*) FROM datasheets").fetchone()[0],
                "bga_pinout_references": conn.execute("SELECT COUNT(*) FROM bga_pinout_references").fetchone()[0],
                "ic_cross_references": conn.execute("SELECT COUNT(*) FROM ic_cross_references").fetchone()[0],
                "source_records": conn.execute("SELECT COUNT(*) FROM source_records").fetchone()[0],
                "data_conflicts": conn.execute("SELECT COUNT(*) FROM data_conflicts").fetchone()[0],
                "sources": conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
            }
            by_memory_type = {
                row[0]: row[1]
                for row in conn.execute(
                    "SELECT memory_type, COUNT(*) FROM integrated_circuits GROUP BY memory_type ORDER BY memory_type"
                )
            }
            by_verification = {
                row[0]: row[1]
                for row in conn.execute(
                    "SELECT verification_status, COUNT(*) FROM integrated_circuits GROUP BY verification_status"
                )
            }
            return {
                "counts": counts,
                "by_memory_type": by_memory_type,
                "by_verification_status": by_verification,
            }
        finally:
            conn.close()

    def _ensure_manufacturer(self, conn: sqlite3.Connection, name: str, category: str, now: str) -> None:
        clean = name.strip() or "Other"
        mfr_id = make_manufacturer_id(clean)
        conn.execute(
            """
            INSERT INTO manufacturers (manufacturer_id, name, category, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET updated_at = excluded.updated_at
            """,
            (mfr_id, clean, category, now, now),
        )

    def _ensure_sources_exist(self, conn: sqlite3.Connection, source_ids: list[str]) -> None:
        for sid in source_ids:
            if not sid:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO sources (
                    source_id, source_name, source_type, connector_type, enabled, last_status
                ) VALUES (?, ?, 'manual_import', 'ManualImport', 1, 'READY')
                """,
                (sid, sid),
            )

    def _persist_source_records(
        self,
        conn: sqlite3.Connection,
        entity_type: str,
        entity_id: str,
        source_records: list[dict[str, Any]],
    ) -> None:
        for sr in source_records:
            sid = str(sr.get("source_id") or "manual_import")
            self._ensure_sources_exist(conn, [sid])
            raw_json = json.dumps(sr.get("raw_payload") or {}, sort_keys=True, ensure_ascii=False)
            phash = sha256_bytes(raw_json.encode("utf-8"))
            conn.execute(
                """
                INSERT OR IGNORE INTO source_records (
                    entity_type, entity_id, source_id, source_url, evidence_type,
                    raw_payload_json, payload_hash, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entity_type,
                    entity_id,
                    sid,
                    str(sr.get("source_url") or ""),
                    str(sr.get("evidence_type") or "COMMUNITY_CONTRIBUTION"),
                    raw_json,
                    phash,
                    str(sr.get("observed_at") or utc_now_iso()),
                ),
            )

    def _log_verification(
        self,
        conn: sqlite3.Connection,
        entity_type: str,
        entity_id: str,
        prev_status: str | None,
        new_status: str,
        confidence: float,
        evidence_type: str,
        reason: str,
        changed_at: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO verification_history (
                entity_type, entity_id, previous_status, new_status,
                confidence_score, evidence_type, reason, changed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (entity_type, entity_id, prev_status, new_status, confidence, evidence_type, reason, changed_at),
        )

    def _upsert_fts(
        self,
        conn: sqlite3.Connection,
        entity_type: str,
        entity_id: str,
        part_number: str,
        alternate_part_numbers: str,
        model_name: str,
        codename: str,
        manufacturer_name: str,
    ) -> None:
        conn.execute(
            "DELETE FROM fts_search_index WHERE entity_type = ? AND entity_id = ?",
            (entity_type, entity_id),
        )
        conn.execute(
            """
            INSERT INTO fts_search_index (
                entity_type, entity_id, part_number, alternate_part_numbers,
                model_name, codename, manufacturer_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entity_type,
                entity_id,
                part_number,
                alternate_part_numbers,
                model_name,
                codename,
                manufacturer_name,
            ),
        )
