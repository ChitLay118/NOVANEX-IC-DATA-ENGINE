# NOVANEX IC DATA ENGINE

**Organization:** NOVANEX  
**License:** Apache-2.0  
**Project Role:** Project 1 of the NOVANEX Mobile Hardware & Semiconductor Ecosystem (Automated Data Collection, Validation, Normalization, Indexing, and GitHub Raw Distribution Engine).

> **Scope Note:** This repository is strictly the data engineering and publishing engine. It does not include an Android application or Android UI, does not use Firebase, and requires zero paid servers or always-on computers. Scheduled automation runs in GitHub Actions and publishes datasets via GitHub Raw URLs and GitHub Releases.

---

## 1. Key Features

- **Multi-Source Collector Architecture** (`src/collectors/`):
  - `GitHubCollector`: Configurable repository discovery (`owner/repo` or full URL), GitHub REST API `Link` pagination, commit SHA & ETag revision tracking (skips unchanged files), rate-limit handling, and support for JSON, CSV, TSV, YAML, XML, and text formats.
  - `OfficialManufacturerCollector`: Modular adapters for Samsung Semiconductor, SK hynix, Micron, Kioxia, Western Digital / SanDisk, Kingston, YMTC, and others—honoring `robots.txt`, never bypassing auth/CAPTCHA/paywalls, and accurately reporting `NOT_CONFIGURED` / `ACCESS_RESTRICTED` / `READY`.
  - `PublicDatabaseCollector`: Modular adapters for AIFlasher IC references, NANDDB, and open mobile repair datasets.
  - `SmartphoneSpecsCollector`: Collects smartphone hardware specifications while strictly preventing general phone spec sheets from fabricating physical phone-to-IC relationships.
  - `DatasheetCollector`: Indexes official datasheet metadata and SHA-256 checksums; downloads PDFs only when `redistribution_allowed: true`, otherwise publishes official source URLs and metadata only.
  - `CSVImportCollector` & `JSONImportCollector`: Validated local and workflow-dispatched imports (`.csv`, `.json`, `.yaml`, `.yml`).
- **Canonical Normalization** (`src/normalizers/`): Standardizes IC part numbers, semiconductor manufacturers, smartphone brands (Samsung, Xiaomi, Redmi, POCO, OPPO, Realme, Vivo, iQOO, OnePlus, Huawei, Honor, Tecno, Infinix, itel, Motorola, Lenovo, Nokia, Google Pixel, Sony, ASUS, ZTE, and more), capacities (`GB`, `Gb`, `MB`), memory types (`eMMC`, `eMCP`, `UFS`, `uMCP`, `NAND`, `LPDDR`, `RAM`), and smartphone models.
- **Deterministic Validation & Conflict Preservation** (`src/validators/`):
  - Enforces verification states (`UNVERIFIED`, `SOURCE_CONFIRMED`, `DATASHEET_VERIFIED`, `BOARD_VERIFIED`, `CONFLICTING`, `REJECTED`).
  - Deterministic evidence-based confidence scoring (never AI guesses; repeated unverified websites never promote a record to verified).
  - Never deletes conflicting claims—preserves separate `source_records` and writes detailed conflict logs.
- **Canonical SQLite Master Database** (`src/database/`): Normalized relational tables, foreign keys, indexes, atomic backups, integrity verification, and **FTS5** full-text search across part numbers, alternate markings, phone model names, codenames, and manufacturers.
- **Partitioned Exports & GitHub Raw Manifest** (`src/exporters/`): Independent UTF-8 JSON and CSV exports per memory category, smartphone brand/model files, SHA-256 checksums, and a stable `manifest.json` discovery endpoint.

---

## 2. Architecture Overview

```text
[Config Registry: config/sources.yaml]
        │
        ▼
[Collectors] ──(failure-isolated)──▶ [data/raw/*]
        │
        ▼
[RecordNormalizer] ──▶ [SchemaValidator] ──▶ [Deduplicator & VerificationEngine]
                                                    │
        ┌───────────────────────────────────────────┴───────────────────────────┐
        ▼                                                                       ▼
[SQLite Master DB (FTS5)]                                               [reports/*.json & .md]
(data/master/novanex_ic_database.sqlite)
        │
        ├──▶ [DatasetIndexer] ──▶ [data/normalized/*]
        └──▶ [ExportManager]  ──▶ [data/exports/{emmc,ufs,...,metadata/manifest.json}]
```

---

## 3. Local Python Setup

### Prerequisites
- Python **3.11** or newer
- Git

### Installation
```bash
git clone https://github.com/NOVANEX/NOVANEX-IC-DATA-ENGINE.git
cd NOVANEX-IC-DATA-ENGINE

python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
```

Run the test suite to verify your local environment:
```bash
pytest -v
# Or with standard library unittest:
python -m unittest discover -s tests -v
```

---

## 4. Administrative CLI Usage

Every command works identically locally and inside GitHub Actions:

```bash
# Run all enabled collectors, normalize, validate, update SQLite, export, and report
python main.py sync

# Sync only a specific source or connector filter
python main.py sync --source github
python main.py sync --source samsung

# Sync and export a specific memory category
python main.py sync --type emmc

# Force full revision scan and remote link verification
python main.py full-scan

# Import a verified CSV, JSON, or YAML file
python main.py import --file imports/my_verified_batch.csv

# Validate SQLite integrity, foreign keys, and record schemas
python main.py validate

# Regenerate normalized files, JSON/CSV exports, manifest, and checksums
python main.py export

# Show canonical database statistics
python main.py stats

# List all configured sources and their statuses
python main.py sources

# Probe availability of configured sources and verify SQLite integrity
python main.py health-check
```

---

## 5. Source Integration & Licensing Policy

All data sources are declared in `config/sources.yaml`. Each entry requires:
`source_id`, `source_name`, `source_type`, `source_url`, `connector_type`, `enabled`, `update_frequency`, `license`, `attribution_required`, `redistribution_allowed`, `authentication_required`, `configuration`, `last_sync`, and `last_status`.

### Adding a GitHub Repository Source
Edit `config/sources.yaml` under `github_ic_repositories.configuration.repositories`:
```yaml
repositories:
  - repo: "owner/hardware-ic-dataset"
    branch: "main"
    paths: ["data/"]
    record_kind: "ic"
```

### Source Licensing & Legal Compliance
1. **No Circumvention**: Connectors must never bypass authentication, CAPTCHAs, paywalls, or anti-bot protections. Unconfigured or restricted sources report `NOT_CONFIGURED`, `AUTH_REQUIRED`, or `ACCESS_RESTRICTED` without failing the pipeline.
2. **Datasheet Redistribution**: Set `redistribution_allowed: false` unless explicit redistribution permission exists. When `false`, the engine stores and publishes only the official manufacturer URL, checksum/metadata if checked, and license notes—never a mirrored PDF.
3. **Attribution**: Every normalized record retains `source_ids` and full `source_records` lineage.

---

## 6. Database Schema (`data/master/novanex_ic_database.sqlite`)

| Table | Purpose |
| :--- | :--- |
| `manufacturers` | Canonical semiconductor vendors and smartphone OEMs |
| `integrated_circuits` | Canonical memory IC records (`ic_id`, part number, specs, verification state, confidence) |
| `smartphone_devices` | Smartphone models, model numbers, codenames, SoC, RAM/storage configs |
| `motherboard_revisions` | Documented PCB / motherboard board codes and regional revisions |
| `device_ic_relationships` | Evidenced phone-to-IC links (never inferred from general spec sheets) |
| `datasheets` | Official datasheet URLs, formats, file sizes, SHA-256 checksums, redistribution flags |
| `sources` | Mirror of `config/sources.yaml` registry and last sync status |
| `source_records` | Immutable per-source raw payload lineage with SHA-256 payload hashes |
| `collection_runs` | Execution audit log with change counts and timestamps |
| `data_conflicts` | Non-destructive conflict records whenever sources disagree on a technical field |
| `verification_history` | Audit trail of verification status transitions |
| `bga_pinout_references` | BGA package, pin count, ball pitch, and pinout reference links |
| `ic_cross_references` | Pin/package compatibility and equivalent IC cross-reference entries |
| `fts_search_index` | SQLite FTS5 virtual table indexing part numbers, alternates, models, codenames, manufacturers |

---

## 7. Manual Import Instructions

1. Copy a schema template from `imports/templates/`:
   - `ic_template.csv`
   - `smartphones_template.csv`
   - `relationships_template.csv`
   - `datasheets_template.json`
2. Populate your verified data using UTF-8 encoding.
3. Run locally:
   ```bash
   python main.py import --file imports/your_file.csv
   ```
   Or trigger the **Manual Dataset Import** workflow in GitHub Actions (`manual-import.yml`) with the repository path to your file.

---

## 8. GitHub Actions & Secrets Setup

Included workflows in `.github/workflows/`:
- `daily-sync.yml`: Daily scheduled sync (`03:00 UTC`) + manual dispatch; commits `data/` and `reports/` only when changes exist.
- `weekly-full-scan.yml`: Weekly source availability health-check & remote link check (`Sunday 04:30 UTC`).
- `manual-import.yml`: Validated maintainer upload/import workflow via `workflow_dispatch`.
- `validate-and-release.yml`: Runs `pytest`, SQLite integrity checks, export/checksum validation, and publishes GitHub Releases on `v*` tags or manual dispatch.

### Secrets Configuration
In your GitHub repository go to **Settings → Secrets and variables → Actions**:
- `GITHUB_TOKEN`: Automatically provided by GitHub Actions with minimal `contents: write` permissions configured per workflow. No external paid tokens are required.
- Repository coordinates default to `github.repository_owner` and `github.event.repository.name` inside Actions, or can be set via `NOVANEX_REPO_OWNER` and `NOVANEX_REPO_NAME` in `.env` / workflow `env`.

---

## 9. GitHub Raw Distribution & Releases

### Predictable GitHub Raw URLs
Replace `{owner}`, `{repo}`, and `{branch}` with your fork or organization (default: `NOVANEX/NOVANEX-IC-DATA-ENGINE` on `main`):

- **Master Discovery Manifest** (entry point for the future Android app):
  `https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports/metadata/manifest.json`
- **Database Version & SHA-256**:
  `https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports/metadata/database-version.json`
- **Dataset Statistics**:
  `https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports/metadata/statistics.json`
- **Source Status**:
  `https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports/metadata/source-status.json`
- **eMMC Records (JSON / CSV)**:
  `https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports/emmc/records.json`
  `https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports/emmc/records.csv`
- **UFS Records (JSON / CSV)**:
  `https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports/ufs/records.json`

### Large Files & Releases
GitHub Raw is ideal for partitioned JSON/CSV indexes. For the full `novanex_ic_database.sqlite` binary or bulk permitted datasheet archives, publish a GitHub Release (`git tag v1.0.0 && git push origin v1.0.0` or trigger `validate-and-release.yml` with `create_release: true`) and consume:
`https://github.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/releases/latest/download/novanex_ic_database.sqlite`

---

## 10. Troubleshooting

- **Source shows `NOT_CONFIGURED`**: Expected when an optional manufacturer or public database URL is blank in `config/sources.yaml`. Configure an authorized public endpoint and set `enabled: true`.
- **GitHub API 403 Rate Limit**: Set `GITHUB_TOKEN` in `.env` (locally) or rely on the workflow token in GitHub Actions to raise limits from 60 to 5,000 requests/hour.
- **Validation Error on Relationship Import**: Ensure `evidence_type` is not `DEVICE_SPEC_SHEET` and both the target smartphone (`device_id`) and IC (`ic_id`) exist in the dataset.
- **Checksum Mismatch**: Run `python main.py export` followed by `python scripts/validate_exports.py` to regenerate atomic exports and SHA-256 manifests.

---

## 11. Contributing

1. Fork the repository and create a feature branch.
2. Add new source adapters under `src/collectors/` implementing `BaseCollector` and register them in `config/sources.yaml` + `src/collectors/registry.py`.
3. Add unit tests under `tests/` using mocked HTTP responses (never commit fabricated IC records into `data/`).
4. Run `pytest -v`, `python main.py validate`, and `python scripts/validate_exports.py` before opening a pull request.
