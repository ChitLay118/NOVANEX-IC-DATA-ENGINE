"""Writes normalized entity collections into data/normalized/<category>/."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.utils.atomic import atomic_replace_dir, atomic_write_json, utc_now_iso

MEMORY_CATEGORY_DIRS = {
    "eMMC": "emmc",
    "eMCP": "emcp",
    "UFS": "ufs",
    "uMCP": "umcp",
    "NAND": "nand",
    "LPDDR": "lpddr",
    "RAM": "ram",
}


class DatasetIndexer:
    """Organizes canonical database snapshots into partitioned normalized JSON directories."""

    def __init__(self, normalized_dir: Path) -> None:
        self.normalized_dir = normalized_dir

    def write_normalized_datasets(self, snapshot: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
        self.normalized_dir.parent.mkdir(parents=True, exist_ok=True)
        staging = self.normalized_dir.parent / ".normalized.staging"
        if staging.exists():
            import shutil

            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)

        generated_at = utc_now_iso()
        summary: dict[str, int] = {}

        # Partition integrated circuits by memory_type
        buckets: dict[str, list[dict[str, Any]]] = {folder: [] for folder in MEMORY_CATEGORY_DIRS.values()}
        for ic in snapshot.get("integrated_circuits", []):
            folder = MEMORY_CATEGORY_DIRS.get(ic.get("memory_type", ""), "ram")
            buckets[folder].append(ic)

        for folder, items in buckets.items():
            target_dir = staging / folder
            target_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                target_dir / "records.json",
                {
                    "category": folder,
                    "generated_at": generated_at,
                    "record_count": len(items),
                    "records": items,
                },
            )
            summary[folder] = len(items)

        other_collections = {
            "smartphones": snapshot.get("smartphone_devices", []),
            "motherboards": snapshot.get("motherboard_revisions", []),
            "manufacturers": snapshot.get("manufacturers", []),
            "datasheets": snapshot.get("datasheets", []),
        }
        for folder, items in other_collections.items():
            target_dir = staging / folder
            target_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                target_dir / "records.json",
                {
                    "category": folder,
                    "generated_at": generated_at,
                    "record_count": len(items),
                    "records": items,
                },
            )
            summary[folder] = len(items)

        atomic_replace_dir(staging, self.normalized_dir)
        return summary
