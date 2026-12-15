"""Atomic JSON, CSV, and GitHub Raw manifest export generator."""

from __future__ import annotations

import csv
import io
import os
import shutil
from pathlib import Path
from typing import Any

from src.utils.atomic import atomic_replace_dir, atomic_write_json, atomic_write_text, sha256_file, utc_now_iso
from src.utils.security import sanitize_filename

MEMORY_CATEGORIES: list[tuple[str, str]] = [
    ("emmc", "eMMC"),
    ("emcp", "eMCP"),
    ("ufs", "UFS"),
    ("umcp", "uMCP"),
    ("nand", "NAND"),
    ("lpddr", "LPDDR"),
    ("ram", "RAM"),
]

IC_CSV_COLUMNS = [
    "ic_id",
    "manufacturer",
    "part_number",
    "alternate_part_numbers",
    "memory_type",
    "capacity",
    "capacity_unit",
    "interface",
    "interface_version",
    "package_type",
    "package_dimensions",
    "pin_count",
    "voltage",
    "speed_information",
    "datasheet_url",
    "product_status",
    "source_ids",
    "verification_status",
    "evidence_type",
    "confidence_score",
    "first_seen",
    "last_updated",
]


def _serialize_csv(rows: list[dict[str, Any]], columns: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        flat: dict[str, Any] = {}
        for col in columns:
            val = row.get(col)
            if isinstance(val, list):
                flat[col] = ";".join(str(x) for x in val)
            elif val is None:
                flat[col] = ""
            else:
                flat[col] = val
        writer.writerow(flat)
    return buf.getvalue()


class ExportManager:
    """Generates independent UTF-8 JSON/CSV datasets and GitHub Raw discovery metadata."""

    def __init__(self, exports_dir: Path, settings: dict[str, Any], db_path: Path | None = None) -> None:
        self.exports_dir = exports_dir
        self.settings = settings
        self.db_path = db_path

    def _resolve_repo_coords(self) -> tuple[str, str, str, str]:
        dist = self.settings.get("distribution", {})
        owner = os.environ.get("NOVANEX_REPO_OWNER") or str(dist.get("repo_owner", "NOVANEX"))
        repo = os.environ.get("NOVANEX_REPO_NAME") or str(dist.get("repo_name", "NOVANEX-IC-DATA-ENGINE"))
        branch = os.environ.get("NOVANEX_REPO_BRANCH") or str(dist.get("branch", "main"))
        template = str(
            dist.get(
                "raw_base_url_template",
                "https://raw.githubusercontent.com/{owner}/{repo}/{branch}/data/exports",
            )
        )
        raw_base = template.format(owner=owner, repo=repo, branch=branch)
        return owner, repo, branch, raw_base

    def export_all(
        self,
        snapshot: dict[str, list[dict[str, Any]]],
        stats: dict[str, Any],
        dataset_filter: str | None = None,
    ) -> dict[str, Any]:
        """Export datasets atomically via staging directory and return manifest payload."""
        generated_at = utc_now_iso()
        proj = self.settings.get("project", {})
        schema_version = str(proj.get("schema_version", "1.0.0"))
        db_version = str(proj.get("database_version", "1.0.0"))
        owner, repo, branch, raw_base = self._resolve_repo_coords()

        staging = self.exports_dir.parent / ".exports.staging"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)

        # If exporting a single dataset type, preserve other existing exported datasets first
        if dataset_filter and self.exports_dir.exists():
            shutil.copytree(self.exports_dir, staging, dirs_exist_ok=True)

        filter_norm = dataset_filter.strip().lower() if dataset_filter else None

        # 1. Memory IC datasets
        by_type: dict[str, list[dict[str, Any]]] = {slug: [] for slug, _ in MEMORY_CATEGORIES}
        for ic in snapshot.get("integrated_circuits", []):
            mt = str(ic.get("memory_type", "")).lower()
            matched_slug = next((slug for slug, label in MEMORY_CATEGORIES if label.lower() == mt), "ram")
            by_type[matched_slug].append(ic)

        for slug, label in MEMORY_CATEGORIES:
            if filter_norm and filter_norm != slug:
                continue
            records = by_type[slug]
            cat_dir = staging / slug
            cat_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                cat_dir / "index.json",
                {
                    "dataset": slug,
                    "memory_type": label,
                    "schema_version": schema_version,
                    "database_version": db_version,
                    "generated_at": generated_at,
                    "record_count": len(records),
                    "files": {
                        "records_json": f"{slug}/records.json",
                        "records_csv": f"{slug}/records.csv",
                    },
                    "manufacturers": sorted({r["manufacturer"] for r in records if r.get("manufacturer")}),
                },
            )
            atomic_write_json(
                cat_dir / "records.json",
                {
                    "dataset": slug,
                    "memory_type": label,
                    "generated_at": generated_at,
                    "record_count": len(records),
                    "records": records,
                },
            )
            atomic_write_text(cat_dir / "records.csv", _serialize_csv(records, IC_CSV_COLUMNS))

        # 2. Smartphones dataset (index + brands/ + models/)
        if not filter_norm or filter_norm == "smartphones":
            phones = snapshot.get("smartphone_devices", [])
            sp_dir = staging / "smartphones"
            brands_dir = sp_dir / "brands"
            models_dir = sp_dir / "models"
            if sp_dir.exists():
                shutil.rmtree(sp_dir)
            brands_dir.mkdir(parents=True, exist_ok=True)
            models_dir.mkdir(parents=True, exist_ok=True)

            by_brand: dict[str, list[dict[str, Any]]] = {}
            for phone in phones:
                brand_slug = sanitize_filename(str(phone.get("brand", "other")).lower().replace(" ", "_"))
                by_brand.setdefault(brand_slug, []).append(phone)
                model_file = models_dir / f"{sanitize_filename(phone['device_id'])}.json"
                atomic_write_json(model_file, phone)

            brand_index: dict[str, Any] = {}
            for brand_slug, items in sorted(by_brand.items()):
                rel_brand = f"smartphones/brands/{brand_slug}.json"
                atomic_write_json(
                    brands_dir / f"{brand_slug}.json",
                    {
                        "brand_slug": brand_slug,
                        "brand": items[0].get("brand", brand_slug),
                        "generated_at": generated_at,
                        "record_count": len(items),
                        "records": items,
                    },
                )
                brand_index[brand_slug] = {
                    "brand": items[0].get("brand", brand_slug),
                    "count": len(items),
                    "path": rel_brand,
                }

            atomic_write_json(
                sp_dir / "index.json",
                {
                    "dataset": "smartphones",
                    "schema_version": schema_version,
                    "generated_at": generated_at,
                    "record_count": len(phones),
                    "brands": brand_index,
                    "records": phones,
                },
            )

        # 3. Manufacturers
        if not filter_norm or filter_norm == "manufacturers":
            mfrs = snapshot.get("manufacturers", [])
            m_dir = staging / "manufacturers"
            m_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                m_dir / "index.json",
                {
                    "dataset": "manufacturers",
                    "generated_at": generated_at,
                    "record_count": len(mfrs),
                    "records": mfrs,
                },
            )

        # 4. Datasheets
        if not filter_norm or filter_norm == "datasheets":
            docs = snapshot.get("datasheets", [])
            d_dir = staging / "datasheets"
            d_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                d_dir / "index.json",
                {
                    "dataset": "datasheets",
                    "generated_at": generated_at,
                    "record_count": len(docs),
                    "records": docs,
                },
            )

        # 5. Relationships (including BGA pinouts & cross-references metadata)
        if not filter_norm or filter_norm == "relationships":
            rels = snapshot.get("device_ic_relationships", [])
            r_dir = staging / "relationships"
            r_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                r_dir / "index.json",
                {
                    "dataset": "relationships",
                    "generated_at": generated_at,
                    "record_count": len(rels),
                    "records": rels,
                    "bga_pinout_references": snapshot.get("bga_pinout_references", []),
                    "ic_cross_references": snapshot.get("ic_cross_references", []),
                },
            )

        # 6. Metadata & GitHub Raw Manifest
        meta_dir = staging / "metadata"
        meta_dir.mkdir(parents=True, exist_ok=True)

        manifest = {
            "project": proj.get("name", "NOVANEX IC DATA ENGINE"),
            "organization": proj.get("organization", "NOVANEX"),
            "schema_version": schema_version,
            "database_version": db_version,
            "generated_at": generated_at,
            "distribution": {
                "repository": f"{owner}/{repo}",
                "branch": branch,
                "raw_base_url": raw_base,
                "release_asset_recommended_for": [
                    "data/master/novanex_ic_database.sqlite",
                    "bulk_pdf_archives",
                ],
            },
            "datasets": {
                "emmc": {"index": "emmc/index.json", "records": "emmc/records.json", "csv": "emmc/records.csv"},
                "emcp": {"index": "emcp/index.json", "records": "emcp/records.json", "csv": "emcp/records.csv"},
                "ufs": {"index": "ufs/index.json", "records": "ufs/records.json", "csv": "ufs/records.csv"},
                "umcp": {"index": "umcp/index.json", "records": "umcp/records.json", "csv": "umcp/records.csv"},
                "nand": {"index": "nand/index.json", "records": "nand/records.json", "csv": "nand/records.csv"},
                "lpddr": {"index": "lpddr/index.json", "records": "lpddr/records.json", "csv": "lpddr/records.csv"},
                "ram": {"index": "ram/index.json", "records": "ram/records.json", "csv": "ram/records.csv"},
                "smartphones": {"index": "smartphones/index.json", "records": "smartphones/index.json"},
                "manufacturers": {"index": "manufacturers/index.json", "records": "manufacturers/index.json"},
                "datasheets": {"index": "datasheets/index.json", "records": "datasheets/index.json"},
                "relationships": {"index": "relationships/index.json", "records": "relationships/index.json"},
            },
        }
        atomic_write_json(meta_dir / "manifest.json", manifest)

        db_size = self.db_path.stat().st_size if self.db_path and self.db_path.is_file() else 0
        db_sha = sha256_file(self.db_path) if self.db_path and self.db_path.is_file() else ""
        atomic_write_json(
            meta_dir / "database-version.json",
            {
                "project": proj.get("name", "NOVANEX IC DATA ENGINE"),
                "schema_version": schema_version,
                "database_version": db_version,
                "generated_at": generated_at,
                "master_sqlite": {
                    "path": "data/master/novanex_ic_database.sqlite",
                    "size_bytes": db_size,
                    "sha256": db_sha,
                },
            },
        )

        sources_list = snapshot.get("sources", [])
        atomic_write_json(
            meta_dir / "source-status.json",
            {
                "generated_at": generated_at,
                "total_sources": len(sources_list),
                "enabled_sources": sum(1 for s in sources_list if s.get("enabled")),
                "sources": [
                    {
                        "source_id": s.get("source_id"),
                        "source_name": s.get("source_name"),
                        "source_type": s.get("source_type"),
                        "connector_type": s.get("connector_type"),
                        "enabled": s.get("enabled"),
                        "last_status": s.get("last_status"),
                        "last_sync": s.get("last_sync"),
                        "redistribution_allowed": s.get("redistribution_allowed"),
                    }
                    for s in sources_list
                ],
            },
        )

        atomic_write_json(
            meta_dir / "statistics.json",
            {
                "generated_at": generated_at,
                "schema_version": schema_version,
                "database_version": db_version,
                **stats,
            },
        )

        # Compute checksums over all staged export files (excluding checksums.json itself)
        checksum_entries: dict[str, dict[str, Any]] = {}
        for file_path in sorted(staging.rglob("*")):
            if file_path.is_file():
                rel = str(file_path.relative_to(staging)).replace("\\", "/")
                if rel == "metadata/checksums.json":
                    continue
                checksum_entries[rel] = {
                    "sha256": sha256_file(file_path),
                    "size_bytes": file_path.stat().st_size,
                }
        if self.db_path and self.db_path.is_file():
            checksum_entries["../master/novanex_ic_database.sqlite"] = {
                "sha256": db_sha,
                "size_bytes": db_size,
            }

        atomic_write_json(
            meta_dir / "checksums.json",
            {
                "generated_at": generated_at,
                "algorithm": "sha256",
                "file_count": len(checksum_entries),
                "files": checksum_entries,
            },
        )

        atomic_replace_dir(staging, self.exports_dir)
        return manifest
