"""NOVANEX IC DATA ENGINE — Administrative CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.pipeline import NovanexPipeline
from src.utils.logging_config import configure_logging


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="novanex-ic-engine",
        description="NOVANEX IC DATA ENGINE — Automated multi-source hardware & memory IC pipeline",
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path("."),
        help="Project root directory (defaults to current working directory).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # sync
    sync_p = sub.add_parser("sync", help="Run enabled collectors and update SQLite + exports.")
    sync_p.add_argument("--source", type=str, default=None, help="Filter to a specific source_id or adapter name.")
    sync_p.add_argument("--type", dest="memory_type", type=str, default=None, help="Filter to a specific memory type (e.g., emmc, ufs).")
    sync_p.add_argument("--rebuild", action="store_true", help="Rebuild canonical SQLite before syncing.")

    # full-scan
    sub.add_parser("full-scan", help="Force full revision scan and remote link check across sources.")

    # import
    imp_p = sub.add_parser("import", help="Import a local CSV, JSON, or YAML dataset.")
    imp_p.add_argument("--file", required=True, type=Path, help="Path to CSV, JSON, or YAML file to import.")

    # validate
    sub.add_parser("validate", help="Validate SQLite integrity and canonical record schemas.")

    # export
    exp_p = sub.add_parser("export", help="Regenerate normalized files, exports, manifest, and checksums.")
    exp_p.add_argument("--type", dest="dataset_type", type=str, default=None, help="Export only a specific dataset category.")

    # stats
    sub.add_parser("stats", help="Display canonical database record statistics.")

    # sources
    sub.add_parser("sources", help="List configured data sources and current status.")

    # health-check
    sub.add_parser("health-check", help="Check availability of all configured sources and SQLite integrity.")

    return parser


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    readonly = args.command in ("validate", "stats", "sources")
    pipeline = NovanexPipeline(base_dir=args.base_dir, readonly=readonly)

    if args.command == "sync":
        summary = pipeline.sync(
            source_filter=args.source,
            type_filter=args.memory_type,
            full_scan=False,
            rebuild=args.rebuild,
        )
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.command == "full-scan":
        summary = pipeline.sync(full_scan=True)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.command == "import":
        try:
            summary = pipeline.import_file(args.file)
        except Exception as exc:
            print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
            return 1
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.command == "validate":
        report = pipeline.validate()
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if not report.get("sqlite_integrity_ok") or report.get("error_count", 0) > 0:
            return 1
        return 0

    if args.command == "export":
        manifest = pipeline.export(dataset_type=args.dataset_type)
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
        return 0

    if args.command == "stats":
        print(json.dumps(pipeline.stats(), indent=2, ensure_ascii=False))
        return 0

    if args.command == "sources":
        print(json.dumps(pipeline.list_sources(), indent=2, ensure_ascii=False))
        return 0

    if args.command == "health-check":
        health = pipeline.health_check()
        print(json.dumps(health, indent=2, ensure_ascii=False))
        return 0 if health.get("sqlite_integrity_ok") else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
