"""Unified logging for every MailGuardian entry point.

The API, the milter and ``mgctl`` all funnel through
``configure_logging()``: exactly one handler on the root logger writing
to a stream, the uvicorn loggers redefined to propagate into it, and a
small override table for noisy third-party libraries. Two output
formats are driven by settings:

- ``console`` (default): uvicorn's own formatter class, so application
  lines are indistinguishable from uvicorn's startup and access output.
- ``json``: one object per line for container ingestion
  (``MG_LOG_FORMAT=json``), with uvicorn's HTTP access records lifted
  into structured fields.

There is no file handler on purpose: stdout (or stderr for ``mgctl``)
is the single stream, so bare-metal service managers capture it
(journald) and containers ingest it directly.
"""

import json
import logging
import logging.config
import sys
from datetime import UTC, datetime
from typing import Any, TextIO

from mailguardian.config import Settings, get_settings

# Loggers whose handlers we replace. uvicorn attaches its own before the
# application module is imported, and Python 3.12's dictConfig does not
# remove previously attached handlers — without the explicit clear every
# line would be emitted twice.
_TAKEN_OVER = ("", "uvicorn", "uvicorn.error", "uvicorn.access")

# Same family as uvicorn's default ("%(levelprefix)s %(message)s"),
# with the logger name so the line says which module spoke. The
# ``levelprefix`` field only exists via uvicorn's formatter class.
CONSOLE_FMT = "%(levelprefix)s %(name)s: %(message)s"


class JsonFormatter(logging.Formatter):
    """One JSON object per line, ready for container ingestion.

    Fields: ``time`` (ISO 8601, UTC), ``level``, ``logger``, ``message``
    — plus ``exc`` when the record carries a traceback, and structured
    ``client_addr`` / ``method`` / ``path`` / ``http_version`` /
    ``status_code`` for uvicorn's HTTP access records.
    """

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        # uvicorn's HTTP access records are '%s - "%s %s HTTP/%s" %d'
        # with (client_addr, method, full_path, http_version, status_code).
        # Anything else — websocket lines carry two args — stays a message.
        args = record.args
        if (
            record.name == "uvicorn.access"
            and isinstance(args, tuple)
            and len(args) == 5
            and isinstance(args[4], int)
        ):
            client_addr, method, full_path, http_version, status_code = args
            entry.update(
                client_addr=client_addr,
                method=method,
                path=full_path,
                http_version=http_version,
                status_code=status_code,
            )
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def _override_third_party(settings: Settings) -> None:
    """Quiet the libraries whose chatter the services log better themselves.

    Logger-level filtering happens at the source logger — the root
    level never filters a propagated record — so these overrides must
    respect the chosen level themselves. SQLAlchemy is chatty only
    under its own ``MG_DB_DEBUG`` switch (engine + pool at DEBUG);
    otherwise its loggers stay at WARNING regardless of ``MG_DEBUG``
    or ``MG_LOG_LEVEL``. The engine never gets ``echo=True``, which
    would force its logger to INFO and bypass these knobs.
    """
    sql_level = logging.DEBUG if settings.db_debug else logging.WARNING
    logging.getLogger("sqlalchemy.engine").setLevel(sql_level)
    logging.getLogger("sqlalchemy.pool").setLevel(sql_level)
    # The Rspamd client and the policy sync already log their own
    # failures with context, and redis-py logs connection churn that
    # only repeats what the services see.
    for name in ("httpx", "httpcore", "redis"):
        logging.getLogger(name).setLevel(logging.WARNING)


def configure_logging(
    stream: TextIO = sys.stdout,
    *,
    log_format: str | None = None,
    level: str | None = None,
    settings: Settings | None = None,
) -> None:
    """Apply the unified logging configuration.

    Safe to call repeatedly: handlers on the taken-over loggers are
    cleared first (uvicorn has configured its own by the time the API
    imports this), so the configuration below is the only one in
    effect. Parameters default to the settings values, so ``mgctl``
    can pass a stderr stream and a quieter level while the API and the
    milter take the defaults.
    """
    settings = settings or get_settings()
    fmt = log_format or settings.log_format
    level_name = (level or settings.log_level).upper()

    for name in _TAKEN_OVER:
        logging.getLogger(name).handlers.clear()

    config: dict[str, Any] = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "console": {
                "()": "uvicorn.logging.DefaultFormatter",
                "fmt": CONSOLE_FMT,
            },
            "json": {"()": "mailguardian.logging.JsonFormatter"},
        },
        "handlers": {
            "stream": {
                "class": "logging.StreamHandler",
                "formatter": fmt,
                "stream": stream,
            },
        },
        # No handlers of their own and propagation on: every uvicorn
        # line flows through the root handler like everything else.
        "loggers": {
            "uvicorn": {"level": "INFO", "propagate": True},
            "uvicorn.error": {"level": "INFO", "propagate": True},
            "uvicorn.access": {"level": "INFO", "propagate": True},
        },
        "root": {"level": level_name, "handlers": ["stream"]},
    }
    logging.config.dictConfig(config)
    _override_third_party(settings)
