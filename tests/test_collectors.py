"""Tests for all collector interfaces, GitHub pagination, format parsing, and datasheet licensing."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.collectors.base import CollectorStatus
from src.collectors.csv_import_collector import CSVImportCollector
from src.collectors.datasheet_collector import DatasheetCollector
from src.collectors.github_collector import GitHubCollector
from src.collectors.json_import_collector import JSONImportCollector
from src.collectors.manufacturer_collector import OfficialManufacturerCollector
from src.collectors.public_db_collector import PublicDatabaseCollector
from src.collectors.smartphone_specs_collector import SmartphoneSpecsCollector
from src.utils.http_client import HttpResponse


class MockHttpClient:
    """Deterministic in-memory HTTP client for unit testing collectors without network calls."""

    def __init__(self, routes: dict[str, HttpResponse]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str]] = []

    def is_allowed_by_robots(self, url: str) -> bool:
        return True

    def head(self, url: str, headers=None) -> HttpResponse:
        self.calls.append(("HEAD", url))
        return self.routes.get(url, HttpResponse(status_code=200, url=url))

    def get(self, url: str, headers=None, max_bytes=None, check_robots=False) -> HttpResponse:
        self.calls.append(("GET", url))
        if headers and "If-None-Match" in headers:
            resp = self.routes.get(url)
            if resp and resp.headers.get("etag") == headers["If-None-Match"]:
                return HttpResponse(status_code=304, headers=resp.headers, url=url, not_modified=True)
        return self.routes.get(url, HttpResponse(status_code=404, url=url))


class CollectorTests(unittest.TestCase):
    def test_github_pagination_and_incremental_commit_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mock_http = MockHttpClient(
                {
                    "https://api.github.com/rate_limit": HttpResponse(status_code=200, content=b"{}"),
                    "https://api.github.com/search/repositories?q=topic:emmc&sort=updated&per_page=30": HttpResponse(
                        status_code=200,
                        headers={"link": '<https://api.github.com/search/repositories?page=2>; rel="next"'},
                        content=json.dumps({"items": [{"full_name": "org/repo1"}]}).encode(),
                    ),
                    "https://api.github.com/search/repositories?page=2": HttpResponse(
                        status_code=200,
                        content=json.dumps({"items": [{"full_name": "org/repo2"}]}).encode(),
                    ),
                    "https://api.github.com/repos/org/mock-ic-db": HttpResponse(
                        status_code=200,
                        content=json.dumps({"default_branch": "main", "license": {"spdx_id": "Apache-2.0"}}).encode(),
                    ),
                    "https://api.github.com/repos/org/mock-ic-db/commits/main": HttpResponse(
                        status_code=200,
                        content=json.dumps({"sha": "abc123def456"}).encode(),
                    ),
                    "https://api.github.com/repos/org/mock-ic-db/git/trees/main?recursive=1": HttpResponse(
                        status_code=200,
                        content=json.dumps(
                            {
                                "tree": [
                                    {"type": "blob", "path": "data/chips.json", "sha": "blob1"},
                                    {"type": "blob", "path": "README.md", "sha": "blob2"},
                                ]
                            }
                        ).encode(),
                    ),
                    "https://raw.githubusercontent.com/org/mock-ic-db/main/data/chips.json": HttpResponse(
                        status_code=200,
                        headers={"etag": '"etag-1"'},
                        content=json.dumps(
                            [{"manufacturer": "Micron", "part_number": "MOCK-IC-01", "memory_type": "UFS", "capacity": "128GB"}]
                        ).encode(),
                    ),
                }
            )
            cfg = {
                "source_id": "github_test",
                "source_name": "GitHub Test",
                "connector_type": "GitHubCollector",
                "enabled": True,
                "configuration": {
                    "repositories": ["https://github.com/org/mock-ic-db"],
                    "state_file": "data/raw/github/_state.json",
                },
            }
            collector = GitHubCollector(cfg, settings={}, http_client=mock_http, base_dir=base)
            # Verify Link header pagination
            pages = collector.paginated_get_json(
                "https://api.github.com/search/repositories",
                params={"q": "topic:emmc", "sort": "updated", "per_page": 30},
            )
            self.assertEqual([p["full_name"] for p in pages], ["org/repo1", "org/repo2"])

            # First run downloads file
            res1 = collector.run()
            self.assertEqual(res1.status, CollectorStatus.READY)
            self.assertEqual(len(res1.normalized_bundle["integrated_circuits"]), 1)

            # Second run with identical commit SHA skips download
            res2 = collector.run()
            self.assertEqual(res2.status, CollectorStatus.READY)
            self.assertEqual(res2.skipped_unchanged, 1)
            self.assertEqual(len(res2.normalized_bundle["integrated_circuits"]), 0)

    def test_manufacturer_and_public_db_not_configured_status(self) -> None:
        mfr = OfficialManufacturerCollector(
            {
                "source_id": "samsung_semiconductor",
                "source_name": "Samsung",
                "connector_type": "OfficialManufacturerCollector",
                "enabled": False,
                "configuration": {"manufacturer": "Samsung Semiconductor", "feed_url": ""},
            }
        )
        res = mfr.run()
        self.assertEqual(res.status, CollectorStatus.NOT_CONFIGURED)

        pub = PublicDatabaseCollector(
            {
                "source_id": "nanddb_public",
                "source_name": "NANDDB",
                "connector_type": "PublicDatabaseCollector",
                "enabled": True,
                "configuration": {"adapter_name": "nanddb", "dataset_url": ""},
            }
        )
        res_pub = pub.run()
        self.assertEqual(res_pub.status, CollectorStatus.NOT_CONFIGURED)

    def test_smartphone_specs_blocks_fabricated_ic_relationships(self) -> None:
        mock_http = MockHttpClient(
            {
                "https://example.org/phones.json": HttpResponse(
                    status_code=200,
                    content=json.dumps(
                        {
                            "smartphones": [
                                {"brand": "Xiaomi", "model_name": "Test Phone X", "storage_type": "UFS"}
                            ],
                            "device_ic_relationships": [
                                {"brand": "Xiaomi", "model_name": "Test Phone X", "part_number": "TEST-UFS"}
                            ],
                        }
                    ).encode(),
                )
            }
        )
        collector = SmartphoneSpecsCollector(
            {
                "source_id": "specs",
                "source_name": "Specs",
                "connector_type": "SmartphoneSpecsCollector",
                "enabled": True,
                "configuration": {"dataset_url": "https://example.org/phones.json"},
            },
            http_client=mock_http,
        )
        res = collector.run()
        self.assertEqual(res.status, CollectorStatus.READY)
        self.assertEqual(len(res.normalized_bundle["smartphone_devices"]), 1)
        self.assertEqual(len(res.normalized_bundle["device_ic_relationships"]), 0)

    def test_datasheet_collector_respects_redistribution_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "imports").mkdir()
            (base / "imports" / "datasheets_index.json").write_text(
                json.dumps(
                    {
                        "datasheets": [
                            {
                                "manufacturer": "Micron",
                                "part_number": "MOCK-PDF-ALLOWED",
                                "document_title": "Allowed Mock PDF",
                                "original_url": "https://example.org/allowed.pdf",
                                "redistribution_allowed": True,
                            },
                            {
                                "manufacturer": "Samsung",
                                "part_number": "MOCK-PDF-RESTRICTED",
                                "document_title": "Restricted Mock PDF",
                                "original_url": "https://example.org/restricted.pdf",
                                "redistribution_allowed": False,
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            mock_http = MockHttpClient(
                {
                    "https://example.org/allowed.pdf": HttpResponse(
                        status_code=200, content=b"%PDF-1.7\nMock PDF payload"
                    ),
                    "https://example.org/restricted.pdf": HttpResponse(
                        status_code=200, content=b"%PDF-1.7\nShould not be saved"
                    ),
                }
            )
            collector = DatasheetCollector(
                {
                    "source_id": "ds",
                    "source_name": "Datasheets",
                    "connector_type": "DatasheetCollector",
                    "enabled": True,
                    "configuration": {"manifest_file": "imports/datasheets_index.json"},
                },
                http_client=mock_http,
                base_dir=base,
            )
            res = collector.run()
            docs = res.normalized_bundle["datasheets"]
            self.assertEqual(len(docs), 2)
            self.assertTrue(docs[0].get("local_file_path"))
            self.assertTrue(docs[0].get("checksum"))
            self.assertIsNone(docs[1].get("local_file_path"))

    def test_csv_and_json_collectors_parse_and_handle_malformed_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            imp = base / "imports"
            imp.mkdir()
            (imp / "good.csv").write_text(
                "manufacturer,part_number,memory_type,capacity\nSK hynix,MOCK-EMMC-1,eMMC,64GB\n",
                encoding="utf-8",
            )
            (imp / "bad.json").write_text("{not valid json", encoding="utf-8")
            (imp / "good.yaml").write_text(
                "integrated_circuits:\n  - manufacturer: Kioxia\n    part_number: MOCK-UFS-2\n    memory_type: UFS\n    capacity: 256GB\n",
                encoding="utf-8",
            )

            csv_c = CSVImportCollector(
                {"source_id": "csv_in", "source_name": "CSV", "connector_type": "CSVImportCollector", "enabled": True},
                base_dir=base,
            )
            csv_res = csv_c.run()
            self.assertEqual(len(csv_res.normalized_bundle["integrated_circuits"]), 1)

            json_c = JSONImportCollector(
                {"source_id": "json_in", "source_name": "JSON", "connector_type": "JSONImportCollector", "enabled": True},
                base_dir=base,
            )
            json_res = json_c.run()
            self.assertEqual(len(json_res.errors), 1)
            self.assertEqual(len(json_res.normalized_bundle["integrated_circuits"]), 1)


if __name__ == "__main__":
    unittest.main()
