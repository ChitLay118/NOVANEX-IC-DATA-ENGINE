# NOVANEX Import Directory

Place verified CSV, JSON, or YAML datasets here for ingestion via:

```bash
python main.py import --file imports/your_dataset.csv
```

Or drop files directly into `imports/` (outside `templates/`) for automatic pickup during `python main.py sync`.

## Schema Templates

See `imports/templates/` for canonical column headers and JSON structures:
- `ic_template.csv` — Memory IC records (eMMC, eMCP, UFS, uMCP, NAND, LPDDR, RAM)
- `smartphones_template.csv` — Smartphone models and motherboard IDs
- `relationships_template.csv` — Verified phone-to-IC relationships (requires documented evidence_type)
- `datasheets_template.json` — Official datasheet metadata & redistribution flags
