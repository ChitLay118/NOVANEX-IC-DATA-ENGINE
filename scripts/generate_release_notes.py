"""Generate release notes from metadata/statistics.json and metadata/database-version.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    meta = ROOT / "data" / "exports" / "metadata"
    stats_path = meta / "statistics.json"
    ver_path = meta / "database-version.json"

    stats = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.is_file() else {}
    ver = json.loads(ver_path.read_text(encoding="utf-8")) if ver_path.is_file() else {}

    counts = stats.get("counts", {})
    sqlite_info = ver.get("master_sqlite", {})
    lines = [
        f"# NOVANEX IC DATA ENGINE — Database Release v{ver.get('database_version', '1.0.0')}",
        "",
        f"- Schema Version: `{ver.get('schema_version', '1.0.0')}`",
        f"- Generated At: `{ver.get('generated_at', '')}`",
        f"- SQLite SHA-256: `{sqlite_info.get('sha256', '')}`",
        "",
        "## Dataset Counts",
        "",
    ]
    for k, v in counts.items():
        lines.append(f"- {k}: **{v}**")

    out = ROOT / "reports" / "release-notes.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote release notes to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
