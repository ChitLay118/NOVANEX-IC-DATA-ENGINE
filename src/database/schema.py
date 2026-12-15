"""Canonical SQLite schema with all core tables, foreign keys, indexes, and FTS5 search."""

from __future__ import annotations

SCHEMA_VERSION = 1

DDL_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        description TEXT NOT NULL,
        applied_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS manufacturers (
        manufacturer_id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        category TEXT NOT NULL DEFAULT 'SEMICONDUCTOR',
        website TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS sources (
        source_id TEXT PRIMARY KEY,
        source_name TEXT NOT NULL,
        source_type TEXT NOT NULL,
        source_url TEXT DEFAULT '',
        connector_type TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0,
        update_frequency TEXT DEFAULT 'weekly',
        license TEXT DEFAULT '',
        attribution_required INTEGER NOT NULL DEFAULT 1,
        redistribution_allowed INTEGER NOT NULL DEFAULT 0,
        authentication_required INTEGER NOT NULL DEFAULT 0,
        configuration_json TEXT DEFAULT '{}',
        last_sync TEXT,
        last_status TEXT NOT NULL DEFAULT 'NOT_CONFIGURED'
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS integrated_circuits (
        ic_id TEXT PRIMARY KEY,
        manufacturer_id TEXT,
        manufacturer TEXT NOT NULL,
        part_number TEXT NOT NULL,
        alternate_part_numbers_json TEXT NOT NULL DEFAULT '[]',
        memory_type TEXT NOT NULL,
        capacity REAL,
        capacity_unit TEXT DEFAULT '',
        interface TEXT DEFAULT '',
        interface_version TEXT DEFAULT '',
        package_type TEXT DEFAULT '',
        package_dimensions TEXT DEFAULT '',
        pin_count INTEGER,
        voltage TEXT DEFAULT '',
        speed_information TEXT DEFAULT '',
        datasheet_url TEXT DEFAULT '',
        product_status TEXT DEFAULT '',
        source_ids_json TEXT NOT NULL DEFAULT '[]',
        verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
        evidence_type TEXT NOT NULL DEFAULT 'COMMUNITY_CONTRIBUTION',
        confidence_score REAL NOT NULL DEFAULT 0.0,
        record_hash TEXT NOT NULL,
        first_seen TEXT NOT NULL,
        last_updated TEXT NOT NULL,
        FOREIGN KEY (manufacturer_id) REFERENCES manufacturers(manufacturer_id) ON DELETE SET NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS smartphone_devices (
        device_id TEXT PRIMARY KEY,
        brand TEXT NOT NULL,
        model_name TEXT NOT NULL,
        model_number TEXT DEFAULT '',
        codename TEXT DEFAULT '',
        release_year INTEGER,
        soc TEXT DEFAULT '',
        ram_configurations_json TEXT NOT NULL DEFAULT '[]',
        storage_configurations_json TEXT NOT NULL DEFAULT '[]',
        storage_type TEXT DEFAULT '',
        motherboard_id TEXT DEFAULT '',
        source_ids_json TEXT NOT NULL DEFAULT '[]',
        verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
        evidence_type TEXT NOT NULL DEFAULT 'DEVICE_SPEC_SHEET',
        record_hash TEXT NOT NULL,
        first_seen TEXT NOT NULL,
        last_updated TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS motherboard_revisions (
        motherboard_id TEXT PRIMARY KEY,
        device_id TEXT,
        board_code TEXT NOT NULL,
        revision TEXT DEFAULT '',
        region TEXT DEFAULT '',
        source_id TEXT NOT NULL,
        notes TEXT DEFAULT '',
        last_updated TEXT NOT NULL,
        FOREIGN KEY (device_id) REFERENCES smartphone_devices(device_id) ON DELETE CASCADE,
        FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS device_ic_relationships (
        relationship_id TEXT PRIMARY KEY,
        device_id TEXT NOT NULL,
        ic_id TEXT NOT NULL,
        relationship_type TEXT NOT NULL DEFAULT 'PRIMARY_STORAGE',
        board_revision TEXT DEFAULT '',
        region TEXT DEFAULT '',
        source_id TEXT NOT NULL,
        evidence_type TEXT NOT NULL,
        verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
        confidence_score REAL NOT NULL DEFAULT 0.0,
        notes TEXT DEFAULT '',
        last_updated TEXT NOT NULL,
        FOREIGN KEY (device_id) REFERENCES smartphone_devices(device_id) ON DELETE CASCADE,
        FOREIGN KEY (ic_id) REFERENCES integrated_circuits(ic_id) ON DELETE CASCADE,
        FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS datasheets (
        document_id TEXT PRIMARY KEY,
        manufacturer TEXT NOT NULL,
        part_number TEXT NOT NULL,
        document_title TEXT NOT NULL,
        original_url TEXT NOT NULL,
        local_file_path TEXT,
        checksum TEXT DEFAULT '',
        file_format TEXT NOT NULL DEFAULT 'PDF',
        file_size_bytes INTEGER,
        redistribution_allowed INTEGER NOT NULL DEFAULT 0,
        license_notes TEXT DEFAULT '',
        source_id TEXT NOT NULL,
        last_checked TEXT NOT NULL,
        FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS bga_pinout_references (
        pinout_id TEXT PRIMARY KEY,
        part_number TEXT NOT NULL,
        package_type TEXT DEFAULT '',
        pin_count INTEGER,
        ball_pitch TEXT DEFAULT '',
        package_dimensions TEXT DEFAULT '',
        pinout_reference_url TEXT DEFAULT '',
        pinout_notes TEXT DEFAULT '',
        source_id TEXT NOT NULL,
        last_updated TEXT NOT NULL,
        FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS ic_cross_references (
        xref_id TEXT PRIMARY KEY,
        primary_part_number TEXT NOT NULL,
        equivalent_part_number TEXT NOT NULL,
        compatibility_level TEXT NOT NULL DEFAULT 'PIN_COMPATIBLE_REVIEW',
        notes TEXT DEFAULT '',
        source_id TEXT NOT NULL,
        last_updated TEXT NOT NULL,
        FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE RESTRICT
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS source_records (
        source_record_id INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        source_url TEXT DEFAULT '',
        evidence_type TEXT NOT NULL,
        raw_payload_json TEXT NOT NULL,
        payload_hash TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        UNIQUE(entity_type, entity_id, source_id, payload_hash),
        FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE CASCADE
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS collection_runs (
        run_id TEXT PRIMARY KEY,
        mode TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        status TEXT NOT NULL,
        sources_processed INTEGER NOT NULL DEFAULT 0,
        sources_failed INTEGER NOT NULL DEFAULT 0,
        new_records INTEGER NOT NULL DEFAULT 0,
        updated_records INTEGER NOT NULL DEFAULT 0,
        unchanged_records INTEGER NOT NULL DEFAULT 0,
        duplicate_records INTEGER NOT NULL DEFAULT 0,
        conflict_records INTEGER NOT NULL DEFAULT 0,
        summary_json TEXT NOT NULL DEFAULT '{}'
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS data_conflicts (
        conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type TEXT NOT NULL,
        record_id TEXT NOT NULL,
        field_name TEXT NOT NULL,
        existing_value TEXT,
        existing_sources_json TEXT NOT NULL,
        conflicting_value TEXT,
        conflicting_sources_json TEXT NOT NULL,
        resolution_status TEXT NOT NULL DEFAULT 'OPEN',
        detected_at TEXT NOT NULL,
        UNIQUE(entity_type, record_id, field_name, conflicting_value)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS verification_history (
        history_id INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        previous_status TEXT,
        new_status TEXT NOT NULL,
        confidence_score REAL NOT NULL DEFAULT 0.0,
        evidence_type TEXT NOT NULL,
        reason TEXT DEFAULT '',
        changed_at TEXT NOT NULL
    );
    """,
    # Indexes
    "CREATE INDEX IF NOT EXISTS idx_ic_part_number ON integrated_circuits(part_number);",
    "CREATE INDEX IF NOT EXISTS idx_ic_memory_type ON integrated_circuits(memory_type);",
    "CREATE INDEX IF NOT EXISTS idx_ic_manufacturer ON integrated_circuits(manufacturer);",
    "CREATE INDEX IF NOT EXISTS idx_ic_verification ON integrated_circuits(verification_status);",
    "CREATE INDEX IF NOT EXISTS idx_dev_brand ON smartphone_devices(brand);",
    "CREATE INDEX IF NOT EXISTS idx_dev_model ON smartphone_devices(model_name);",
    "CREATE INDEX IF NOT EXISTS idx_dev_codename ON smartphone_devices(codename);",
    "CREATE INDEX IF NOT EXISTS idx_rel_device ON device_ic_relationships(device_id);",
    "CREATE INDEX IF NOT EXISTS idx_rel_ic ON device_ic_relationships(ic_id);",
    "CREATE INDEX IF NOT EXISTS idx_ds_part ON datasheets(part_number);",
    "CREATE INDEX IF NOT EXISTS idx_sr_entity ON source_records(entity_type, entity_id);",
    "CREATE INDEX IF NOT EXISTS idx_conflict_entity ON data_conflicts(entity_type, record_id);",
    # Full-Text Search (FTS5) covering part numbers, alternate part numbers, phone model names, codenames, manufacturers
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS fts_search_index USING fts5(
        entity_type UNINDEXED,
        entity_id UNINDEXED,
        part_number,
        alternate_part_numbers,
        model_name,
        codename,
        manufacturer_name
    );
    """,
]
