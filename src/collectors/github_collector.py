"""GitHub REST API collector with pagination, commit tracking, rate limits, and ETag caching."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from src.collectors.base import BaseCollector, CollectorStatus
from src.collectors.parsers import FormatParseError, parse_by_extension, route_payload_to_bundle
from src.utils.atomic import atomic_write_json, atomic_write_text, sha256_bytes
from src.utils.security import sanitize_filename


class GitHubCollector(BaseCollector):
    """Collects public hardware/IC datasets from configured or discovered GitHub repositories."""

    SUPPORTED_EXTENSIONS = {".json", ".csv", ".yaml", ".yml", ".xml", ".txt", ".tsv"}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        gh_cfg = self.settings.get("github", {})
        self.api_base = str(gh_cfg.get("api_base_url", "https://api.github.com")).rstrip("/")
        self.raw_base = str(gh_cfg.get("raw_base_url", "https://raw.githubusercontent.com")).rstrip("/")
        self.token_env_var = str(gh_cfg.get("token_env_var", "GITHUB_TOKEN"))
        self.per_page = int(gh_cfg.get("per_page", 100))
        self.max_pages = int(gh_cfg.get("max_pages", 10))
        self.raw_dir = self.base_dir / self.settings.get("paths", {}).get("raw_dir", "data/raw") / "github"
        state_rel = self.config.get("state_file", "data/raw/github/_state.json")
        self.state_path = self.base_dir / state_rel
        self._state: dict[str, Any] = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        if self.state_path.is_file():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except Exception:
                return {"repositories": {}, "files": {}}
        return {"repositories": {}, "files": {}}

    def _save_state(self) -> None:
        atomic_write_json(self.state_path, self._state)

    def _auth_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = os.environ.get(self.token_env_var, "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    @staticmethod
    def parse_repo_identifier(entry: Any) -> dict[str, Any]:
        """Normalize either 'owner/repo', full GitHub URL, or dict entry."""
        if isinstance(entry, dict):
            raw_repo = str(entry.get("repo") or entry.get("url") or "").strip()
            branch = entry.get("branch")
            paths = list(entry.get("paths") or [])
            record_kind = str(entry.get("record_kind", "ic"))
        else:
            raw_repo = str(entry).strip()
            branch = None
            paths = []
            record_kind = "ic"

        if raw_repo.startswith("http://") or raw_repo.startswith("https://"):
            parsed = urlparse(raw_repo)
            parts = [p for p in parsed.path.strip("/").split("/") if p]
            if len(parts) >= 2:
                owner, repo = parts[0], parts[1].removesuffix(".git")
            else:
                owner, repo = "", ""
        elif "/" in raw_repo:
            owner, repo = [part.strip() for part in raw_repo.split("/", 1)]
            repo = repo.removesuffix(".git")
        else:
            owner, repo = "", ""

        return {
            "owner": owner,
            "repo": repo,
            "full_name": f"{owner}/{repo}" if owner and repo else "",
            "branch": branch,
            "paths": paths,
            "record_kind": record_kind,
        }

    def validate_config(self) -> tuple[bool, list[str]]:
        issues: list[str] = []
        repos = self.config.get("repositories") or []
        allow_discovery = bool(self.config.get("allow_topic_discovery", False))
        if not repos and not allow_discovery:
            issues.append(
                "No GitHub repositories configured in config/sources.yaml and topic discovery is disabled."
            )
            return False, issues
        for entry in repos:
            parsed = self.parse_repo_identifier(entry)
            if not parsed["full_name"]:
                issues.append(f"Invalid GitHub repository identifier: {entry!r}")
        return len(issues) == 0, issues

    def check_availability(self) -> CollectorStatus:
        if not self.enabled:
            self._status_reason = "GitHub collector is disabled."
            return CollectorStatus.NOT_CONFIGURED
        try:
            resp = self.http.get(f"{self.api_base}/rate_limit", headers=self._auth_headers(), max_bytes=262_144)
        except Exception as exc:
            self._status_reason = f"GitHub API unreachable: {exc}"
            return CollectorStatus.API_UNAVAILABLE

        if resp.status_code == 401:
            self._status_reason = "GitHub API rejected credentials (HTTP 401)."
            return CollectorStatus.AUTH_REQUIRED
        if resp.status_code in (403, 429):
            self._status_reason = f"GitHub API rate limit or access restricted (HTTP {resp.status_code})."
            return CollectorStatus.ACCESS_RESTRICTED
        if resp.status_code >= 500:
            self._status_reason = f"GitHub API server error (HTTP {resp.status_code})."
            return CollectorStatus.API_UNAVAILABLE
        if resp.status_code >= 400:
            self._status_reason = f"GitHub API error (HTTP {resp.status_code})."
            return CollectorStatus.SOURCE_UNAVAILABLE

        self._status_reason = "GitHub REST API reachable."
        return CollectorStatus.READY

    def paginated_get_json(self, url: str, params: dict[str, Any] | None = None) -> list[Any]:
        """Follow GitHub REST API Link pagination up to max_pages."""
        results: list[Any] = []
        query = ""
        if params:
            pairs = [f"{k}={v}" for k, v in params.items()]
            query = "?" + "&".join(pairs)
        next_url: str | None = f"{url}{query}"
        pages = 0
        while next_url and pages < self.max_pages:
            pages += 1
            resp = self.http.get(next_url, headers=self._auth_headers())
            if resp.status_code in (403, 429):
                self._warnings.append(f"Rate limit reached during pagination on {next_url}.")
                break
            if resp.status_code != 200:
                self._warnings.append(f"GitHub pagination HTTP {resp.status_code} for {next_url}.")
                break
            data = resp.json()
            if isinstance(data, dict) and "items" in data and isinstance(data["items"], list):
                results.extend(data["items"])
            elif isinstance(data, list):
                results.extend(data)
            else:
                results.append(data)
            next_url = self._parse_next_link(resp.headers.get("link", ""))
        return results

    @staticmethod
    def _parse_next_link(link_header: str) -> str | None:
        if not link_header:
            return None
        for part in link_header.split(","):
            match = re.search(r'<([^>]+)>\s*;\s*rel="next"', part)
            if match:
                return match.group(1)
        return None

    def _discover_repositories(self) -> list[dict[str, Any]]:
        if not self.config.get("allow_topic_discovery", False):
            return []
        topics = self.config.get("discovery_topics") or []
        discovered: list[dict[str, Any]] = []
        seen: set[str] = set()
        for topic in topics:
            q = f"topic:{topic}"
            items = self.paginated_get_json(
                f"{self.api_base}/search/repositories",
                params={"q": q, "sort": "updated", "per_page": min(self.per_page, 30)},
            )
            for item in items:
                full_name = item.get("full_name")
                if full_name and full_name not in seen and not item.get("archived"):
                    seen.add(full_name)
                    discovered.append(
                        {
                            "owner": full_name.split("/")[0],
                            "repo": full_name.split("/")[1],
                            "full_name": full_name,
                            "branch": item.get("default_branch"),
                            "paths": [],
                            "record_kind": "ic",
                        }
                    )
        return discovered

    def fetch_data(self) -> list[dict[str, Any]]:
        targets = [self.parse_repo_identifier(entry) for entry in (self.config.get("repositories") or [])]
        targets = [t for t in targets if t["full_name"]]
        if self.config.get("allow_topic_discovery", False):
            existing_names = {t["full_name"] for t in targets}
            for disc in self._discover_repositories():
                if disc["full_name"] not in existing_names:
                    targets.append(disc)

        max_files = int(self.config.get("max_files_per_repo", 50))
        raw_items: list[dict[str, Any]] = []
        repo_revisions: dict[str, str] = {}

        for target in targets:
            full_name = target["full_name"]
            meta_resp = self.http.get(f"{self.api_base}/repos/{full_name}", headers=self._auth_headers())
            if meta_resp.status_code != 200:
                self._warnings.append(f"Skipping {full_name}: HTTP {meta_resp.status_code}")
                continue
            repo_meta = meta_resp.json()
            branch = target["branch"] or repo_meta.get("default_branch") or "main"

            # Check latest commit SHA to skip unchanged repositories
            commits_resp = self.http.get(
                f"{self.api_base}/repos/{full_name}/commits/{branch}",
                headers=self._auth_headers(),
            )
            latest_sha = ""
            if commits_resp.status_code == 200:
                latest_sha = str(commits_resp.json().get("sha", ""))

            prev_sha = self._state.get("repositories", {}).get(full_name, {}).get("commit_sha")
            if latest_sha and prev_sha == latest_sha:
                self._skipped_unchanged += 1
                self.logger.info("Repository %s unchanged at commit %s; skipping download.", full_name, latest_sha[:8])
                continue

            tree_resp = self.http.get(
                f"{self.api_base}/repos/{full_name}/git/trees/{branch}?recursive=1",
                headers=self._auth_headers(),
            )
            if tree_resp.status_code != 200:
                self._warnings.append(f"Could not read tree for {full_name}@{branch}: HTTP {tree_resp.status_code}")
                continue
            tree_entries = tree_resp.json().get("tree", [])
            path_prefixes = [p.lstrip("/") for p in target["paths"]]

            selected = []
            for node in tree_entries:
                if node.get("type") != "blob":
                    continue
                rel_path = str(node.get("path", ""))
                ext = Path(rel_path).suffix.lower()
                if ext not in self.SUPPORTED_EXTENSIONS:
                    continue
                if path_prefixes and not any(rel_path.startswith(prefix) for prefix in path_prefixes):
                    continue
                selected.append(node)
                if len(selected) >= max_files:
                    break

            for node in selected:
                rel_path = str(node["path"])
                blob_sha = str(node.get("sha", ""))
                file_key = f"{full_name}:{rel_path}"
                prev_file = self._state.get("files", {}).get(file_key, {})
                if blob_sha and prev_file.get("blob_sha") == blob_sha:
                    self._skipped_unchanged += 1
                    continue

                raw_url = f"{self.raw_base}/{full_name}/{branch}/{rel_path}"
                req_headers = {}
                if prev_file.get("etag"):
                    req_headers["If-None-Match"] = prev_file["etag"]
                file_resp = self.http.get(raw_url, headers=req_headers)
                if file_resp.not_modified or file_resp.status_code == 304:
                    self._skipped_unchanged += 1
                    continue
                if file_resp.status_code != 200:
                    self._warnings.append(f"Failed downloading {raw_url}: HTTP {file_resp.status_code}")
                    continue

                # Persist raw file under data/raw/github/<owner>__<repo>/
                repo_folder = sanitize_filename(full_name.replace("/", "__"))
                local_raw = self.raw_dir / repo_folder / rel_path
                atomic_write_text(local_raw, file_resp.text)

                self._state.setdefault("files", {})[file_key] = {
                    "blob_sha": blob_sha,
                    "etag": file_resp.headers.get("etag", ""),
                    "sha256": sha256_bytes(file_resp.content),
                }
                raw_items.append(
                    {
                        "repository": full_name,
                        "branch": branch,
                        "commit_sha": latest_sha,
                        "path": rel_path,
                        "extension": Path(rel_path).suffix.lower(),
                        "raw_url": raw_url,
                        "record_kind": target["record_kind"],
                        "license": (repo_meta.get("license") or {}).get("spdx_id") or self.source_config.get("license", ""),
                        "content": file_resp.text,
                    }
                )

            if latest_sha:
                self._state.setdefault("repositories", {})[full_name] = {
                    "commit_sha": latest_sha,
                    "branch": branch,
                }
                repo_revisions[full_name] = latest_sha

        self._metadata["repository_revisions"] = repo_revisions
        self._metadata["files_downloaded"] = len(raw_items)
        self._save_state()
        return raw_items

    def normalize_data(self, raw_items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        merged = {
            "integrated_circuits": [],
            "smartphone_devices": [],
            "motherboard_revisions": [],
            "device_ic_relationships": [],
            "datasheets": [],
            "bga_pinout_references": [],
            "ic_cross_references": [],
        }
        sec_cfg = self.settings.get("security", {})
        max_cell = int(sec_cfg.get("max_csv_field_bytes", 1_048_576))
        max_rows = int(sec_cfg.get("max_import_records_per_file", 100_000))

        for item in raw_items:
            try:
                parsed, parse_warnings = parse_by_extension(
                    item["content"],
                    item["extension"],
                    max_field_bytes=max_cell,
                    max_records=max_rows,
                )
                self._warnings.extend(parse_warnings)
            except FormatParseError as exc:
                self._warnings.append(f"{item['repository']}/{item['path']}: {exc}")
                continue

            sub_bundle = route_payload_to_bundle(
                parsed,
                source_id=self.source_id,
                source_name=f"{self.source_name} ({item['repository']})",
                source_url=item["raw_url"],
                evidence_type="OPEN_REPOSITORY",
                default_kind=item.get("record_kind", "ic"),
            )
            for key, rows in sub_bundle.items():
                for row in rows:
                    row.setdefault("_repo", item["repository"])
                    row.setdefault("_commit_sha", item.get("commit_sha", ""))
                    row.setdefault("_license", item.get("license", ""))
                merged[key].extend(rows)

        return merged
