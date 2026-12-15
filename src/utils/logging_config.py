"""Structured logging setup with automatic secret masking."""

from __future__ import annotations

import logging
import os

from src.utils.security import mask_secrets


class SecretMaskingFilter(logging.Filter):
    """Filter that scrubs sensitive tokens from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_secrets(record.msg)
        if record.args:
            record.args = tuple(
                mask_secrets(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def configure_logging(level_name: str | None = None) -> logging.Logger:
    """Configure root logger for NOVANEX IC DATA ENGINE."""
    chosen = (level_name or os.environ.get("NOVANEX_LOG_LEVEL", "INFO")).upper()
    level = getattr(logging, chosen, logging.INFO)

    root = logging.getLogger("novanex")
    root.setLevel(level)
    if not root.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%SZ",
        )
        handler.setFormatter(formatter)
        handler.addFilter(SecretMaskingFilter())
        root.addHandler(handler)
    return root
