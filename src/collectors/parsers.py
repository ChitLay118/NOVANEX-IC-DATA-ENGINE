"""Shared format parsers (JSON, CSV, TSV, YAML, XML, HTML tables) with error isolation."""

from __future__ import annotations

import csv
import io
import json
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any

from src.utils.yaml_loader import load_yaml_text

try:
    from bs4 import BeautifulSoup  # type: ignore
except ImportError:  # pragma: no cover
    BeautifulSoup = None


class FormatParseError(ValueError):
    """Raised when a structured payload cannot be parsed safely."""


def parse_json_payload(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise FormatParseError(f"Malformed JSON: {exc}") from exc


def parse_csv_payload(
    text: str,
    delimiter: str = ",",
    max_field_bytes: int = 1_048_576,
    max_records: int = 100_000,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse UTF-8 CSV/TSV text into list of dicts plus row-level warnings."""
    csv.field_size_limit(max_field_bytes)
    warnings: list[str] = []
    rows: list[dict[str, Any]] = []
    stream = io.StringIO(text.lstrip("\ufeff"))
    reader = csv.DictReader(stream, delimiter=delimiter)
    if not reader.fieldnames:
        raise FormatParseError("CSV header row is missing or empty.")

    clean_headers = [h.strip() if h else f"col_{idx}" for idx, h in enumerate(reader.fieldnames)]
    reader.fieldnames = clean_headers

    for line_no, row in enumerate(reader, start=2):
        if len(rows) >= max_records:
            warnings.append(f"Reached max_records cap ({max_records}); remaining rows truncated.")
            break
        if None in row:
            warnings.append(f"Row {line_no}: extra unmapped columns ignored.")
            row.pop(None, None)
        cleaned = {
            (k.strip() if isinstance(k, str) else str(k)): (v.strip() if isinstance(v, str) else v)
            for k, v in row.items()
            if k is not None
        }
        if any(val not in (None, "") for val in cleaned.values()):
            rows.append(cleaned)
    return rows, warnings


def parse_yaml_payload(text: str) -> Any:
    try:
        return load_yaml_text(text)
    except Exception as exc:
        raise FormatParseError(f"Malformed YAML: {exc}") from exc


def parse_xml_payload(text: str) -> list[dict[str, Any]]:
    """Parse flat or nested record XML elements into dictionaries."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise FormatParseError(f"Malformed XML: {exc}") from exc

    records: list[dict[str, Any]] = []
    for child in list(root):
        item: dict[str, Any] = dict(child.attrib)
        for sub in list(child):
            item[sub.tag] = (sub.text or "").strip()
        if not item and (child.text or "").strip():
            item[child.tag] = (child.text or "").strip()
        if item:
            records.append(item)
    return records


class _FallbackTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._cur_table: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cur_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "table":
            self._in_table = True
            self._cur_table = []
        elif tag == "tr" and self._in_table:
            self._in_row = True
            self._cur_row = []
        elif tag in ("td", "th") and self._in_row:
            self._in_cell = True
            self._cur_cell = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cur_cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._cur_row.append(" ".join("".join(self._cur_cell).split()))
        elif tag == "tr" and self._in_row:
            self._in_row = False
            if self._cur_row:
                self._cur_table.append(self._cur_row)
        elif tag == "table" and self._in_table:
            self._in_table = False
            if self._cur_table:
                self.tables.append(self._cur_table)


def parse_html_tables(html_text: str) -> list[dict[str, Any]]:
    """Extract tabular records from permitted public HTML pages."""
    records: list[dict[str, Any]] = []
    if BeautifulSoup is not None:
        soup = BeautifulSoup(html_text, "html.parser")
        for table in soup.find_all("table"):
            raw_rows: list[list[str]] = []
            for tr in table.find_all("tr"):
                cells = [" ".join(cell.get_text(" ", strip=True).split()) for cell in tr.find_all(["th", "td"])]
                if cells:
                    raw_rows.append(cells)
            records.extend(_rows_to_dicts(raw_rows))
        return records

    parser = _FallbackTableParser()
    parser.feed(html_text)
    for table_rows in parser.tables:
        records.extend(_rows_to_dicts(table_rows))
    return records


def _rows_to_dicts(raw_rows: list[list[str]]) -> list[dict[str, Any]]:
    if len(raw_rows) < 2:
        return []
    headers = [h.strip().lower().replace(" ", "_") or f"col_{idx}" for idx, h in enumerate(raw_rows[0])]
    out: list[dict[str, Any]] = []
    for row in raw_rows[1:]:
        if len(row) != len(headers):
            continue
        out.append(dict(zip(headers, row)))
    return out


def parse_by_extension(
    text: str,
    extension: str,
    max_field_bytes: int = 1_048_576,
    max_records: int = 100_000,
) -> tuple[Any, list[str]]:
    """Dispatch parser based on file extension (.json, .csv, .tsv, .yaml, .yml, .xml, .txt)."""
    ext = extension.lower()
    warnings: list[str] = []
    if ext == ".json":
        return parse_json_payload(text), warnings
    if ext == ".csv":
        return parse_csv_payload(text, delimiter=",", max_field_bytes=max_field_bytes, max_records=max_records)
    if ext == ".tsv":
        return parse_csv_payload(text, delimiter="\t", max_field_bytes=max_field_bytes, max_records=max_records)
    if ext in (".yaml", ".yml"):
        return parse_yaml_payload(text), warnings
    if ext == ".xml":
        return parse_xml_payload(text), warnings
    if ext == ".txt":
        # Support JSON lines or delimiter-separated text
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if not lines:
            return [], warnings
        if lines[0].startswith("{"):
            items = []
            for idx, ln in enumerate(lines, start=1):
                try:
                    items.append(json.loads(ln))
                except json.JSONDecodeError as exc:
                    warnings.append(f"Line {idx}: skipped invalid JSONL line ({exc})")
            return items, warnings
        if "," in lines[0]:
            return parse_csv_payload(text, delimiter=",", max_field_bytes=max_field_bytes, max_records=max_records)
        return [{"raw_line": ln} for ln in lines], warnings
    raise FormatParseError(f"Unsupported file format '{extension}'.")


def infer_record_kind(record: dict[str, Any], default_kind: str = "ic") -> str:
    """Infer canonical record category from field keys when not explicitly tagged."""
    explicit = str(record.get("record_type") or record.get("entity_type") or "").strip().lower()
    if explicit in ("ic", "integrated_circuit", "memory_ic"):
        return "ic"
    if explicit in ("smartphone", "device", "smartphone_device"):
        return "smartphone"
    if explicit in ("relationship", "phone_ic", "device_ic_relationship"):
        return "relationship"
    if explicit in ("datasheet", "document"):
        return "datasheet"
    if explicit in ("bga", "pinout", "bga_pinout"):
        return "bga_pinout"
    if explicit in ("cross_reference", "xref"):
        return "cross_reference"

    keys = {str(k).lower() for k in record.keys()}
    if {"device_id", "ic_id"} <= keys or {"model_name", "part_number", "relationship_type"} <= keys:
        return "relationship"
    if {"document_title", "original_url"} <= keys or ("datasheet_url" in keys and "part_number" in keys and len(keys) <= 8 and "memory_type" not in keys):
        return "datasheet"
    if {"pin_count", "ball_pitch"} <= keys or "pinout_map" in keys:
        return "bga_pinout"
    if {"primary_part_number", "equivalent_part_number"} <= keys:
        return "cross_reference"
    if "model_name" in keys and "part_number" not in keys:
        return "smartphone"
    if "part_number" in keys or "memory_type" in keys:
        return "ic"
    return default_kind


def route_payload_to_bundle(
    payload: Any,
    source_id: str,
    source_name: str,
    source_url: str = "",
    evidence_type: str = "OPEN_REPOSITORY",
    default_kind: str = "ic",
) -> dict[str, list[dict[str, Any]]]:
    """Convert parsed JSON/CSV/YAML/XML structure into raw pre-normalized bundle buckets."""
    bundle: dict[str, list[dict[str, Any]]] = {
        "integrated_circuits": [],
        "smartphone_devices": [],
        "motherboard_revisions": [],
        "device_ic_relationships": [],
        "datasheets": [],
        "bga_pinout_references": [],
        "ic_cross_references": [],
    }

    def _attach_meta(rec: dict[str, Any]) -> dict[str, Any]:
        enriched = dict(rec)
        enriched.setdefault("_source_id", source_id)
        enriched.setdefault("_source_name", source_name)
        enriched.setdefault("_source_url", source_url)
        enriched.setdefault("_evidence_type", evidence_type)
        return enriched

    if isinstance(payload, dict):
        # Structured multi-table bundle
        mapping = {
            "integrated_circuits": ["integrated_circuits", "ics", "memory_ics", "chips"],
            "smartphone_devices": ["smartphone_devices", "smartphones", "devices", "phones"],
            "motherboard_revisions": ["motherboard_revisions", "motherboards", "boards"],
            "device_ic_relationships": ["device_ic_relationships", "relationships", "phone_ic_links"],
            "datasheets": ["datasheets", "documents"],
            "bga_pinout_references": ["bga_pinout_references", "bga_pinouts", "pinouts"],
            "ic_cross_references": ["ic_cross_references", "cross_references", "xrefs"],
        }
        matched_section = False
        for target_bucket, aliases in mapping.items():
            for alias in aliases:
                val = payload.get(alias)
                if isinstance(val, list):
                    matched_section = True
                    for item in val:
                        if isinstance(item, dict):
                            bundle[target_bucket].append(_attach_meta(item))
        if not matched_section:
            if isinstance(payload.get("records"), list):
                payload = payload["records"]
            elif isinstance(payload.get("data"), list):
                payload = payload["data"]
            else:
                payload = [payload]

    if isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict):
                continue
            kind = infer_record_kind(item, default_kind=default_kind)
            enriched = _attach_meta(item)
            if kind == "ic":
                bundle["integrated_circuits"].append(enriched)
            elif kind == "smartphone":
                bundle["smartphone_devices"].append(enriched)
            elif kind == "relationship":
                bundle["device_ic_relationships"].append(enriched)
            elif kind == "datasheet":
                bundle["datasheets"].append(enriched)
            elif kind == "bga_pinout":
                bundle["bga_pinout_references"].append(enriched)
            elif kind == "cross_reference":
                bundle["ic_cross_references"].append(enriched)

    return bundle
