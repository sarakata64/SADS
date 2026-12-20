"""Structured JSON logging to ``SADS_HOME/logs/<channel>/``."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from typing import Any

from sads.core.settings import LOG_CHANNELS, Settings

_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Extra fields passed via ``extra=`` are included."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _RESERVED and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str, ensure_ascii=False)


def configure_logging(settings: Settings, level: int = logging.INFO) -> None:
    """Attach one rotating JSON file handler per channel (logger ``sads.<channel>``)."""
    settings.ensure_dirs()
    formatter = JsonFormatter()
    for channel in LOG_CHANNELS:
        logger = logging.getLogger(f"sads.{channel}")
        logger.setLevel(level)
        logger.propagate = False
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        handler = RotatingFileHandler(
            settings.logs_dir / channel / f"{channel}.log",
            maxBytes=10_000_000,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)


def get_logger(channel: str) -> logging.Logger:
    if channel not in LOG_CHANNELS:
        raise ValueError(f"unknown log channel {channel!r}; expected one of {LOG_CHANNELS}")
    return logging.getLogger(f"sads.{channel}")
