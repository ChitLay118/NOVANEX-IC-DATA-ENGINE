"""Verify SQLite master database integrity, foreign keys, and FTS5 table availability."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.database.repository import DatabaseRepository  # noqa: E402


def main() -> int:
    db_path = ROOT / "data" / "master" / "novanex_ic_database.sqlite"
    repo = DatabaseRepository(db_path)
    ok, msgs = repo.check_integrity()
    if not ok:
        print(f"SQLite integrity check FAILED: {msgs}", file=sys.stderr)
        return 1
    with repo.connect() as conn:
        fts = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='fts_search_index'"
        ).fetchone()
        if not fts:
            print("Missing FTS5 table fts_search_index", file=sys.stderr)
            return 1
    print(f"SQLite integrity OK: {db_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
