"""Tests for normalization, schema validation, duplicate detection, and conflict reporting."""

from __future__ import annotations

import unittest

from src.normalizers.capacity import normalize_capacity, normalize_memory_type
from src.normalizers.manufacturer import normalize_ic_manufacturer, normalize_phone_brand
from src.normalizers.part_number import normalize_part_number
from src.normalizers.record_normalizer import RecordNormalizer
from src.validators.deduplicator import Deduplicator
from src.validators.schema_validator import SchemaValidator


class NormalizerAndValidatorTests(unittest.TestCase):
    def test_part_number_manufacturer_and_capacity_normalization(self) -> None:
        self.assertEqual(normalize_part_number("  klm8g1geac - b031 "), "KLM8G1GEAC-B031")
        self.assertEqual(normalize_ic_manufacturer("sec"), "Samsung Semiconductor")
        self.assertEqual(normalize_ic_manufacturer("Toshiba Memory"), "Kioxia")
        self.assertEqual(normalize_phone_brand("HMD"), "Nokia")
        self.assertEqual(normalize_capacity("128 GiB"), (128.0, "GB"))
        self.assertEqual(normalize_capacity("512 Gb"), (512.0, "Gb"))
        self.assertEqual(normalize_memory_type("eMMC 5.1"), "eMMC")
        self.assertEqual(normalize_memory_type("LPDDR5X"), "LPDDR")

    def test_duplicate_merging_and_non_destructive_conflict_detection(self) -> None:
        normalizer = RecordNormalizer()
        validator = SchemaValidator()
        dedup = Deduplicator()

        raw_bundle = {
            "integrated_circuits": [
                {
                    "manufacturer": "Samsung",
                    "part_number": "MOCK-TEST-IC-100",
                    "memory_type": "UFS",
                    "capacity": "128GB",
                    "interface": "UFS 3.1",
                    "_source_id": "src_alpha",
                    "_evidence_type": "OPEN_REPOSITORY",
                },
                {
                    # Duplicate from second unverified website with conflicting capacity
                    "manufacturer": "Samsung Electronics",
                    "part_number": "mock-test-ic-100",
                    "memory_type": "UFS",
                    "capacity": "256GB",
                    "interface": "UFS 3.1",
                    "_source_id": "src_beta",
                    "_evidence_type": "OPEN_REPOSITORY",
                },
                {
                    # Matching duplicate from two unverified sources without conflict
                    "manufacturer": "Micron",
                    "part_number": "MOCK-TEST-IC-200",
                    "memory_type": "eMMC",
                    "capacity": "64GB",
                    "_source_id": "src_alpha",
                    "_evidence_type": "COMMUNITY_CONTRIBUTION",
                },
                {
                    "manufacturer": "Micron",
                    "part_number": "MOCK-TEST-IC-200",
                    "memory_type": "eMMC",
                    "capacity": "64GB",
                    "_source_id": "src_beta",
                    "_evidence_type": "OPEN_REPOSITORY",
                },
            ]
        }

        norm = normalizer.normalize_bundle(raw_bundle)
        val = validator.validate_bundle(norm)
        self.assertEqual(val.error_count, 0)

        out = dedup.process_bundle(val.valid_bundle)
        self.assertEqual(len(out.integrated_circuits), 2)
        self.assertEqual(len(out.duplicates), 2)
        self.assertEqual(len(out.conflicts), 1)
        self.assertEqual(out.conflicts[0]["field_name"], "capacity")

        by_pn = {ic["part_number"]: ic for ic in out.integrated_circuits}
        self.assertEqual(by_pn["MOCK-TEST-IC-100"]["verification_status"], "CONFLICTING")
        # Two unverified sources agreeing MUST still stay UNVERIFIED (never promoted by repetition)
        self.assertEqual(by_pn["MOCK-TEST-IC-200"]["verification_status"], "UNVERIFIED")
        self.assertEqual(len(by_pn["MOCK-TEST-IC-100"]["source_records"]), 2)

    def test_rejects_unsupported_phone_to_ic_relationship_from_spec_sheet(self) -> None:
        normalizer = RecordNormalizer()
        validator = SchemaValidator()
        norm = normalizer.normalize_bundle(
            {
                "device_ic_relationships": [
                    {
                        "device_id": "dev_1",
                        "ic_id": "ic_1",
                        "evidence_type": "DEVICE_SPEC_SHEET",
                        "source_id": "specs",
                    }
                ]
            }
        )
        val = validator.validate_bundle(norm)
        self.assertEqual(len(val.valid_bundle["device_ic_relationships"]), 0)
        self.assertEqual(len(val.rejected_records), 1)


if __name__ == "__main__":
    unittest.main()
