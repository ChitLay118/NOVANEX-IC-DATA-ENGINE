"""End-to-end tests for pipeline orchestration, failed source recovery, and CLI commands."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from main import main as cli_main
from src.pipeline import NovanexPipeline
from src.utils.http_client import HttpResponse


class FailingAndSuccessHttpMock:
    def is_allowed_by_robots(self, url: str) -> bool:
        return True

    def head(self, url: str, headers=None) -> HttpResponse:
        if "broken.example" in url:
            raise ConnectionError("Simulated network outage")
        return HttpResponse(status_code=200, url=url)

    def get(self, url: str, headers=None, max_bytes=None, check_robots=False) -> HttpResponse:
        if "broken.example" in url:
            return HttpResponse(status_code=503, url=url)
        return HttpResponse(status_code=200, url=url, content=b"{}")


class PipelineAndCliTests(unittest.TestCase):
    def _create_isolated_workspace(self, tmp_dir: Path) -> None:
        (tmp_dir / "config").mkdir(parents=True)
        for fname in ("settings.yaml", "schema.yaml", "sources.yaml"):
            shutil.copy2(Path("config") / fname, tmp_dir / "config" / fname)

    def test_zero_external_sources_and_all_cli_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_isolated_workspace(root)

            # Pipeline runs cleanly with zero external sources configured
            self.assertEqual(cli_main(["--base-dir", str(root), "sync"]), 0)
            self.assertEqual(cli_main(["--base-dir", str(root), "validate"]), 0)
            self.assertEqual(cli_main(["--base-dir", str(root), "export"]), 0)
            self.assertEqual(cli_main(["--base-dir", str(root), "stats"]), 0)
            self.assertEqual(cli_main(["--base-dir", str(root), "sources"]), 0)
            self.assertEqual(cli_main(["--base-dir", str(root), "health-check"]), 0)

            self.assertTrue((root / "data" / "master" / "novanex_ic_database.sqlite").is_file())
            self.assertTrue((root / "data" / "exports" / "metadata" / "manifest.json").is_file())
            self.assertTrue((root / "reports" / "latest-sync.json").is_file())

            # Import mock CSV via CLI
            sample_csv = root / "imports" / "test_batch.csv"
            sample_csv.write_text(
                "manufacturer,part_number,memory_type,capacity,interface,evidence_type\n"
                "Kingston,MOCK-EMMC04G-M627,eMMC,4GB,eMMC 5.1,MANUAL_MAINTAINER_IMPORT\n",
                encoding="utf-8",
            )
            self.assertEqual(
                cli_main(["--base-dir", str(root), "import", "--file", str(sample_csv)]),
                0,
            )
            emmc_json = json.loads((root / "data" / "exports" / "emmc" / "records.json").read_text(encoding="utf-8"))
            self.assertEqual(emmc_json["record_count"], 1)

    def test_failed_source_does_not_stop_other_collectors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_isolated_workspace(root)
            # Enable one broken remote source while local CSV import succeeds
            (root / "config" / "sources.yaml").write_text(
                """sources:
  - source_id: "broken_remote"
    source_name: "Broken Remote"
    source_type: "public_ic_database"
    source_url: "https://broken.example/data.json"
    connector_type: "PublicDatabaseCollector"
    enabled: true
    update_frequency: "daily"
    license: "Test"
    attribution_required: true
    redistribution_allowed: false
    authentication_required: false
    configuration:
      adapter_name: "broken"
      dataset_url: "https://broken.example/data.json"
    last_sync: null
    last_status: "READY"
  - source_id: "manual_csv_imports"
    source_name: "Manual CSV"
    source_type: "manual_csv"
    source_url: "file://imports/"
    connector_type: "CSVImportCollector"
    enabled: true
    update_frequency: "on_demand"
    license: "Apache-2.0"
    attribution_required: true
    redistribution_allowed: true
    authentication_required: false
    configuration:
      import_dir: "imports"
      exclude_dir: "templates"
    last_sync: null
    last_status: "READY"
""",
                encoding="utf-8",
            )
            (root / "imports").mkdir(exist_ok=True)
            (root / "imports" / "good.csv").write_text(
                "manufacturer,part_number,memory_type,capacity\nYMTC,MOCK-YMTC-128,UFS,128GB\n",
                encoding="utf-8",
            )

            pipeline = NovanexPipeline(base_dir=root, http_client=FailingAndSuccessHttpMock())  # type: ignore[arg-type]
            summary = pipeline.sync()
            self.assertEqual(summary["sources_failed"], 1)
            self.assertEqual(summary["failed_sources"], ["broken_remote"])
            self.assertEqual(summary["new_records"], 1)


if __name__ == "__main__":
    unittest.main()
