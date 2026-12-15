"""Generates accurate JSON and Markdown operational, health, validation, duplicate, and conflict reports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.utils.atomic import atomic_write_json, atomic_write_text, utc_now_iso


class ReportGenerator:
    """Writes truthful collection and validation reports into reports/."""

    def __init__(self, reports_dir: Path) -> None:
        self.reports_dir = reports_dir
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def write_sync_reports(
        self,
        run_summary: dict[str, Any],
        source_statuses: list[dict[str, Any]],
        validation_report: dict[str, Any],
        duplicates: list[dict[str, Any]],
        conflicts: list[dict[str, Any]],
        db_conflicts: list[dict[str, Any]],
        collection_runs: list[dict[str, Any]],
    ) -> None:
        now = utc_now_iso()

        atomic_write_json(self.reports_dir / "latest-sync.json", run_summary)
        atomic_write_text(
            self.reports_dir / "latest-sync.md",
            self._render_markdown(run_summary, source_statuses),
        )
        atomic_write_json(
            self.reports_dir / "source-health.json",
            {
                "generated_at": now,
                "total_sources": len(source_statuses),
                "sources": source_statuses,
            },
        )
        atomic_write_json(
            self.reports_dir / "validation-report.json",
            {
                "generated_at": now,
                **validation_report,
            },
        )
        atomic_write_json(
            self.reports_dir / "duplicate-report.json",
            {
                "generated_at": now,
                "duplicate_count": len(duplicates),
                "duplicates": duplicates,
            },
        )
        all_conflicts = db_conflicts if db_conflicts else conflicts
        atomic_write_json(
            self.reports_dir / "conflict-report.json",
            {
                "generated_at": now,
                "conflict_count": len(all_conflicts),
                "conflicts": all_conflicts,
            },
        )
        atomic_write_json(
            self.reports_dir / "collection-history.json",
            {
                "generated_at": now,
                "run_count": len(collection_runs),
                "runs": collection_runs,
            },
        )

    def write_health_report(self, source_statuses: list[dict[str, Any]]) -> None:
        atomic_write_json(
            self.reports_dir / "source-health.json",
            {
                "generated_at": utc_now_iso(),
                "total_sources": len(source_statuses),
                "sources": source_statuses,
            },
        )

    def write_validation_report(self, validation_report: dict[str, Any]) -> None:
        atomic_write_json(
            self.reports_dir / "validation-report.json",
            {
                "generated_at": utc_now_iso(),
                **validation_report,
            },
        )

    @staticmethod
    def _render_markdown(run_summary: dict[str, Any], source_statuses: list[dict[str, Any]]) -> str:
        lines = [
            "# NOVANEX IC DATA ENGINE — Latest Sync Report",
            "",
            f"- **Run ID**: `{run_summary.get('run_id', '')}`",
            f"- **Mode**: `{run_summary.get('mode', '')}`",
            f"- **Status**: `{run_summary.get('status', '')}`",
            f"- **Started**: `{run_summary.get('started_at', '')}`",
            f"- **Finished**: `{run_summary.get('finished_at', '')}`",
            "",
            "## Change Summary",
            "",
            f"- New records: **{run_summary.get('new_records', 0)}**",
            f"- Updated records: **{run_summary.get('updated_records', 0)}**",
            f"- Unchanged records: **{run_summary.get('unchanged_records', 0)}**",
            f"- Duplicate records merged: **{run_summary.get('duplicate_records', 0)}**",
            f"- Conflicting records flagged: **{run_summary.get('conflict_records', 0)}**",
            f"- Failed sources: **{run_summary.get('sources_failed', 0)}**",
            "",
            "## Source Statuses",
            "",
            "| Source ID | Connector | Enabled | Status | Records | Notes |",
            "| :--- | :--- | :---: | :--- | ---: | :--- |",
        ]
        for s in source_statuses:
            lines.append(
                f"| `{s.get('source_id', '')}` | {s.get('connector_type', '')} | "
                f"{'Yes' if s.get('enabled') else 'No'} | `{s.get('status', '')}` | "
                f"{s.get('records_collected', 0)} | {str(s.get('reason', '')).replace('|', '/')} |"
            )
        lines.append("")
        return "\n".join(lines)
