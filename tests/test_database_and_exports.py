"""Tests for SQLite transactions, FTS5 search, backups, exports, and manifest generation."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from src.database.repository import DatabaseRepository
from src.exporters.export_manager import ExportManager
from src.normalizers.record_normalizer import RecordNormalizer
from src.validators.deduplicator import Deduplicator


class DatabaseAndExportTests(unittest.TestCase):
    def test_sqlite_persistence_fts5_backup_and_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "data" / "master" / "novanex_ic_database.sqlite"
            repo = DatabaseRepository(db_path)
            repo.initialize()

            normalizer = RecordNormalizer()
            dedup = Deduplicator()
            norm = normalizer.normalize_bundle(
                {
                    "integrated_circuits": [
                        {
                            "manufacturer": "Samsung",
                            "part_number": "MOCK-KLUDG4U1EA",
                            "alternate_part_numbers": ["MOCK-ALT-UFS"],
                            "memory_type": "UFS",
                            "capacity": "128GB",
                            "interface": "UFS 3.1",
                            "package_type": "FBGA-153",
                            "pin_count": 153,
                            "voltage": "2.5V / 1.2V",
                            "_source_id": "unit_test_source",
                            "_evidence_type": "OFFICIAL_DATASHEET",
                        },
                        {
                            "manufacturer": "SK hynix",
                            "part_number": "MOCK-H26M52208",
                            "memory_type": "eMMC",
                            "capacity": "16GB",
                            "interface": "eMMC 5.1",
                            "_source_id": "unit_test_source",
                            "_evidence_type": "MANUAL_MAINTAINER_IMPORT",
                        },
                    ],
                    "smartphone_devices": [
                        {
                            "brand": "POCO",
                            "model_name": "Mock Device F5",
                            "model_number": "23049PCD8G",
                            "codename": "marble_mock",
                            "release_year": 2023,
                            "soc": "Mock SoC",
                            "ram_configurations": ["8GB", "12GB"],
                            "storage_configurations": ["256GB"],
                            "storage_type": "UFS",
                            "_source_id": "unit_test_source",
                        }
                    ],
                }
            )
            out = dedup.process_bundle(norm)

            changes = repo.persist_deduplicated_data(
                ics=out.integrated_circuits,
                smartphones=out.smartphone_devices,
                motherboards=[],
                relationships=[],
                datasheets=[],
                bga_pinouts=[],
                cross_references=[],
                conflicts=[],
            )
            self.assertEqual(changes["new_records"], 3)

            # Second identical persist should detect unchanged records
            changes_again = repo.persist_deduplicated_data(
                ics=out.integrated_circuits,
                smartphones=out.smartphone_devices,
                motherboards=[],
                relationships=[],
                datasheets=[],
                bga_pinouts=[],
                cross_references=[],
                conflicts=[],
            )
            self.assertEqual(changes_again["unchanged_records"], 3)

            # FTS5 full-text search
            hits = repo.search_fts("marble_mock")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["model_name"], "Mock Device F5")

            ic_hits = repo.search_fts("KLUDG4U1EA")
            self.assertEqual(len(ic_hits), 1)

            # Integrity & backup
            ok, msgs = repo.check_integrity()
            self.assertTrue(ok, msg=f"Integrity failed: {msgs}")
            backup_path = repo.create_backup()
            self.assertIsNotNone(backup_path)
            self.assertTrue(backup_path.is_file())

            # Exports & manifest & CSV
            exports_dir = root / "data" / "exports"
            exporter = ExportManager(
                exports_dir,
                settings={"project": {"name": "NOVANEX IC DATA ENGINE", "schema_version": "1.0.0", "database_version": "1.0.0"}},
                db_path=db_path,
            )
            manifest = exporter.export_all(repo.fetch_all_for_export(), repo.get_statistics())
            self.assertIn("ufs", manifest["datasets"])
            self.assertIn("emmc", manifest["datasets"])
            self.assertTrue((exports_dir / "metadata" / "manifest.json").is_file())
            self.assertTrue((exports_dir / "metadata" / "checksums.json").is_file())

            ufs_records = json.loads((exports_dir / "ufs" / "records.json").read_text(encoding="utf-8"))
            self.assertEqual(ufs_records["record_count"], 1)

            with (exports_dir / "emmc" / "records.csv").open("r", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["part_number"], "MOCK-H26M52208")


if __name__ == "__main__":
    unittest.main()
