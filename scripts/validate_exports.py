"""Validate all exported JSON/CSV datasets, manifest.json, and SHA-256 checksums."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.utils.atomic import sha256_file  # noqa: E402


def validate_exports(exports_dir: Path) -> list[str]:
    errors: list[str] = []
    manifest_path = exports_dir / "metadata" / "manifest.json"
    if not manifest_path.is_file():
        return [f"Missing manifest: {manifest_path}"]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for key, entry in manifest.get("datasets", {}).items():
        for field in ("index", "records", "csv"):
            rel = entry.get(field)
            if not rel:
                continue
            target = exports_dir / rel
            if not target.is_file():
                errors.append(f"Dataset '{key}' missing file '{rel}'.")
                continue
            if target.suffix == ".json":
                try:
                    json.loads(target.read_text(encoding="utf-8"))
                except Exception as exc:
                    errors.append(f"Invalid JSON in '{rel}': {exc}")
            elif target.suffix == ".csv":
                try:
                    with target.open("r", encoding="utf-8") as fh:
                        list(csv.reader(fh))
                except Exception as exc:
                    errors.append(f"Invalid CSV in '{rel}': {exc}")

    checksums_path = exports_dir / "metadata" / "checksums.json"
    if not checksums_path.is_file():
        errors.append("Missing metadata/checksums.json")
    else:
        cs = json.loads(checksums_path.read_text(encoding="utf-8"))
        for rel, info in cs.get("files", {}).items():
            target = (exports_dir / rel).resolve()
            if not target.is_file():
                errors.append(f"Checksum target missing: {rel}")
                continue
            actual = sha256_file(target)
            if actual != info.get("sha256"):
                errors.append(f"Checksum mismatch for {rel}: expected {info.get('sha256')}, got {actual}")

    return errors


def main() -> int:
    exports_dir = ROOT / "data" / "exports"
    errors = validate_exports(exports_dir)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print("All exported JSON/CSV files, manifest, and SHA-256 checksums verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
