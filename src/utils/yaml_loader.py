"""YAML loader/dumper using PyYAML when installed with a standard-library fallback."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

try:
    import yaml as _pyyaml  # type: ignore
except ImportError:  # pragma: no cover - exercised when PyYAML is absent
    _pyyaml = None


class YAMLParseError(ValueError):
    """Raised when YAML content cannot be parsed."""


def load_yaml_text(text: str) -> Any:
    """Parse YAML text into Python objects."""
    if _pyyaml is not None:
        try:
            return _pyyaml.safe_load(text)
        except Exception as exc:
            raise YAMLParseError(str(exc)) from exc
    return _fallback_parse_yaml(text)


def load_yaml_file(path: Path) -> Any:
    """Load and parse a UTF-8 YAML file."""
    content = path.read_text(encoding="utf-8")
    return load_yaml_text(content)


def dump_yaml_text(data: Any) -> str:
    """Serialize Python objects to YAML text."""
    if _pyyaml is not None:
        return _pyyaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    return _fallback_dump_yaml(data)


# ---------------------------------------------------------------------------
# Pure-Python YAML subset parser for environments without PyYAML
# ---------------------------------------------------------------------------

def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if text == "" or text.lower() in ("null", "~"):
        return None
    if text.lower() == "true":
        return True
    if text.lower() == "false":
        return False
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        inner = text[1:-1]
        if text.startswith('"'):
            inner = inner.replace('\\"', '"').replace("\\n", "\n")
        else:
            inner = inner.replace("''", "'")
        return inner
    if text.startswith("[") and text.endswith("]"):
        try:
            return json.loads(text)
        except Exception:
            inner = text[1:-1].strip()
            if not inner:
                return []
            return [_parse_scalar(item) for item in _split_inline(inner)]
    if text.startswith("{") and text.endswith("}"):
        try:
            return json.loads(text)
        except Exception:
            inner = text[1:-1].strip()
            if not inner:
                return {}
            result: dict[str, Any] = {}
            for pair in _split_inline(inner):
                if ":" in pair:
                    k, v = pair.split(":", 1)
                    result[str(_parse_scalar(k))] = _parse_scalar(v)
            return result
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return text


def _split_inline(text: str) -> list[str]:
    items: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    depth = 0
    for ch in text:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                items.append("".join(buf).strip())
                buf = []
                continue
        buf.append(ch)
    if buf:
        items.append("".join(buf).strip())
    return items


def _tokenize_lines(text: str) -> list[tuple[int, str]]:
    tokens: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        cleaned = _strip_comment(raw_line)
        if not cleaned.strip():
            continue
        if cleaned.strip() in ("---", "..."):
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.strip()))
    return tokens


def _split_key_value(content: str) -> tuple[str, str] | None:
    in_single = False
    in_double = False
    for idx, ch in enumerate(content):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx == len(content) - 1 or content[idx + 1].isspace():
                return content[:idx].strip(), content[idx + 1 :].strip()
    return None


def _parse_block(tokens: list[tuple[int, str]], index: int, base_indent: int) -> tuple[Any, int]:
    if index >= len(tokens):
        return None, index
    indent, content = tokens[index]
    if content.startswith("- ") or content == "-":
        return _parse_list(tokens, index, indent)
    if _split_key_value(content) is not None:
        return _parse_dict(tokens, index, indent)
    return _parse_scalar(content), index + 1


def _parse_list(tokens: list[tuple[int, str]], index: int, list_indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    n = len(tokens)
    while index < n:
        indent, content = tokens[index]
        if indent < list_indent or not (content.startswith("- ") or content == "-"):
            break
        if indent > list_indent:
            break
        rest = content[1:].strip() if content == "-" else content[2:].strip()
        index += 1
        if not rest:
            if index < n and tokens[index][0] > list_indent:
                child, index = _parse_block(tokens, index, tokens[index][0])
                items.append(child)
            else:
                items.append(None)
            continue
        kv = _split_key_value(rest)
        if kv is not None:
            key_raw, val_raw = kv
            item_dict: dict[str, Any] = {}
            key = str(_parse_scalar(key_raw))
            if val_raw:
                item_dict[key] = _parse_scalar(val_raw)
            else:
                if index < n and tokens[index][0] > list_indent + 1:
                    child, index = _parse_block(tokens, index, tokens[index][0])
                    item_dict[key] = child
                else:
                    item_dict[key] = None
            # Parse remaining keys belonging to this list-item mapping
            if index < n and tokens[index][0] > list_indent:
                child_indent = tokens[index][0]
                if not tokens[index][1].startswith("- "):
                    more, index = _parse_dict(tokens, index, child_indent)
                    item_dict.update(more)
            items.append(item_dict)
        else:
            items.append(_parse_scalar(rest))
    return items, index


def _parse_dict(tokens: list[tuple[int, str]], index: int, dict_indent: int) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    n = len(tokens)
    while index < n:
        indent, content = tokens[index]
        if indent < dict_indent:
            break
        if indent > dict_indent:
            break
        if content.startswith("- ") or content == "-":
            break
        kv = _split_key_value(content)
        if kv is None:
            break
        key_raw, val_raw = kv
        key = str(_parse_scalar(key_raw))
        index += 1
        if val_raw:
            mapping[key] = _parse_scalar(val_raw)
        else:
            if index < n and tokens[index][0] > dict_indent:
                child, index = _parse_block(tokens, index, tokens[index][0])
                mapping[key] = child
            elif index < n and tokens[index][0] == dict_indent and (
                tokens[index][1].startswith("- ") or tokens[index][1] == "-"
            ):
                child, index = _parse_list(tokens, index, dict_indent)
                mapping[key] = child
            else:
                mapping[key] = None
    return mapping, index


def _fallback_parse_yaml(text: str) -> Any:
    stripped = text.strip()
    if not stripped:
        return None
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return json.loads(stripped)
        except Exception:
            pass
    tokens = _tokenize_lines(text)
    if not tokens:
        return None
    result, _ = _parse_block(tokens, 0, tokens[0][0])
    return result


def _fallback_dump_yaml(data: Any, indent: int = 0) -> str:
    prefix = " " * indent
    if isinstance(data, dict):
        lines: list[str] = []
        for k, v in data.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{prefix}{k}:")
                lines.append(_fallback_dump_yaml(v, indent + 2))
            else:
                lines.append(f"{prefix}{k}: {_format_scalar(v)}")
        return "\n".join(lines) + "\n"
    if isinstance(data, list):
        lines = []
        for item in data:
            if isinstance(item, dict) and item:
                first = True
                for k, v in item.items():
                    if first:
                        first = False
                        if isinstance(v, (dict, list)) and v:
                            lines.append(f"{prefix}- {k}:")
                            lines.append(_fallback_dump_yaml(v, indent + 4))
                        else:
                            lines.append(f"{prefix}- {k}: {_format_scalar(v)}")
                    else:
                        if isinstance(v, (dict, list)) and v:
                            lines.append(f"{prefix}  {k}:")
                            lines.append(_fallback_dump_yaml(v, indent + 4))
                        else:
                            lines.append(f"{prefix}  {k}: {_format_scalar(v)}")
            elif isinstance(item, list) and item:
                lines.append(f"{prefix}-")
                lines.append(_fallback_dump_yaml(item, indent + 2))
            else:
                lines.append(f"{prefix}- {_format_scalar(item)}")
        return "\n".join(lines) + "\n"
    return f"{prefix}{_format_scalar(data)}\n"


def _format_scalar(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, list) and not val:
        return "[]"
    if isinstance(val, dict) and not val:
        return "{}"
    return json.dumps(str(val), ensure_ascii=False)
