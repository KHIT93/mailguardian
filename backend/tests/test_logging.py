"""Unified logging: formats, the uvicorn takeover and third-party overrides."""

import io
import json
import logging
import logging.config
import sys
from datetime import datetime

from mailguardian.config import Settings
from mailguardian.logging import JsonFormatter, configure_logging


def _record(
    name: str, msg: str, args: object = None, level: int = logging.INFO
) -> logging.LogRecord:
    return logging.LogRecord(name, level, "path", 1, msg, args, None, "func")


def test_json_round_trip() -> None:
    record = _record("mailguardian.services.test", "boom %s", ("x",), logging.ERROR)

    entry = json.loads(JsonFormatter().format(record))

    assert entry["level"] == "error"
    assert entry["logger"] == "mailguardian.services.test"
    assert entry["message"] == "boom x"
    assert datetime.fromisoformat(entry["time"]) is not None


def test_json_includes_traceback() -> None:
    try:
        raise ValueError("kaboom")
    except ValueError:
        record = _record("mailguardian.services.test", "failed", None, logging.ERROR)
        record.exc_info = sys.exc_info()

    entry = json.loads(JsonFormatter().format(record))

    assert "ValueError: kaboom" in entry["exc"]


def test_json_lifts_http_access_fields() -> None:
    record = _record(
        "uvicorn.access",
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5300", "GET", "/api/v1/health", "1.1", 200),
    )

    entry = json.loads(JsonFormatter().format(record))

    assert entry["client_addr"] == "127.0.0.1:5300"
    assert entry["method"] == "GET"
    assert entry["path"] == "/api/v1/health"
    assert entry["http_version"] == "1.1"
    assert entry["status_code"] == 200


def test_json_leaves_non_http_lines_alone() -> None:
    # Websocket handshake lines carry two args on uvicorn.error.
    record = _record(
        "uvicorn.error", '%s - "WebSocket %s" 403', ("127.0.0.1:1", "/ws")
    )

    entry = json.loads(JsonFormatter().format(record))

    assert entry["message"] == '127.0.0.1:1 - "WebSocket /ws" 403'
    assert "status_code" not in entry


def test_configure_logging_unifies_uvicorn_loggers() -> None:
    # uvicorn attaches its own handlers before the app module is
    # imported; simulate that, then take over.
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "handlers": {
                "h": {"class": "logging.StreamHandler", "stream": "ext://sys.stdout"}
            },
            "loggers": {
                "uvicorn": {"handlers": ["h"], "propagate": False},
                "uvicorn.access": {"handlers": ["h"], "propagate": False},
            },
        }
    )

    configure_logging(
        settings=Settings(_env_file=None), stream=sys.stdout, level="INFO"
    )

    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert root.level == logging.INFO
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        assert logger.handlers == []
        assert logger.propagate is True


def test_configure_logging_json_stream() -> None:
    stream = io.StringIO()
    configure_logging(
        settings=Settings(_env_file=None),
        stream=stream,
        log_format="json",
        level="INFO",
    )

    logging.getLogger("mailguardian.services.test").warning("hello %s", "world")

    entry = json.loads(stream.getvalue().strip())
    assert entry["message"] == "hello world"
    assert entry["level"] == "warning"


def test_configure_logging_console_stream() -> None:
    stream = io.StringIO()
    configure_logging(
        settings=Settings(_env_file=None),
        stream=stream,
        log_format="console",
        level="INFO",
    )

    logging.getLogger("mailguardian.services.test").warning("hello %s", "world")

    line = stream.getvalue().strip()
    assert line.startswith("WARNING:")
    assert "mailguardian.services.test:" in line
    assert line.endswith("hello world")


def test_sql_levels_follow_db_debug() -> None:
    # SQLAlchemy is chatty only under its own MG_DB_DEBUG switch —
    # not MG_DEBUG, not MG_LOG_LEVEL.
    configure_logging(
        settings=Settings(_env_file=None, db_debug=True),
        stream=sys.stdout,
        level="INFO",
    )
    assert logging.getLogger("sqlalchemy.engine").level == logging.DEBUG
    assert logging.getLogger("sqlalchemy.pool").level == logging.DEBUG

    # The point of the switch: MG_DEBUG or a DEBUG level alone does
    # NOT make SQL chatty.
    configure_logging(
        settings=Settings(_env_file=None, debug=True),
        stream=sys.stdout,
        level="DEBUG",
    )
    assert logging.getLogger("sqlalchemy.engine").level == logging.WARNING
    assert logging.getLogger("sqlalchemy.pool").level == logging.WARNING


def test_noisy_libraries_are_quieted() -> None:
    configure_logging(settings=Settings(_env_file=None), stream=sys.stdout)

    for name in ("httpx", "httpcore", "redis"):
        assert logging.getLogger(name).level == logging.WARNING
