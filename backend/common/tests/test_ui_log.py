"""``core.ui_log``: a UI backend logs into its own file, once."""
from __future__ import annotations

import io
import logging
import sys

import pytest

from core.ui_log import PrefixedStream, setup_ui_logging, tag_std_streams


@pytest.fixture()
def restore_handlers():
    loggers = [logging.getLogger(""), logging.getLogger("uvicorn")]
    before = [list(lg.handlers) for lg in loggers]
    propagate = loggers[1].propagate
    yield
    loggers[1].propagate = propagate
    for lg, handlers in zip(loggers, before):
        for h in lg.handlers:
            if h not in handlers:
                h.close()
        lg.handlers[:] = handlers


def test_app_and_uvicorn_lines_reach_the_file_once(tmp_path, restore_handlers):
    logging.getLogger("uvicorn").propagate = False  # as uvicorn's LOGGING_CONFIG sets it
    log_file = tmp_path / "logs" / "ui_system.log"
    setup_ui_logging(log_file)
    setup_ui_logging(log_file)  # a re-import must not double the lines

    logging.getLogger("backend.system.main").warning("app line")
    logging.getLogger("uvicorn.error").error("uvicorn line")
    for h in logging.getLogger("").handlers:
        h.flush()

    text = log_file.read_text(encoding="utf-8")
    assert text.count("app line") == 1
    assert "uvicorn line" in text


def test_every_line_starts_with_the_prefix():
    raw = io.StringIO()
    stream = PrefixedStream(raw, "UI: ")
    print("first", file=stream)                      # text and "\n" in two writes
    stream.write("two\nlines\n")
    stream.write("partial ")
    stream.write("line\nTraceback:\n  File x\n")
    assert raw.getvalue().splitlines() == [
        "UI: first", "UI: two", "UI: lines", "UI: partial line", "UI: Traceback:", "UI:   File x",
    ]
    assert stream.getvalue() == raw.getvalue()       # everything else is the wrapped stream's


def test_tag_std_streams_wraps_once(monkeypatch):
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    tag_std_streams()
    tag_std_streams()
    print("hello")
    assert isinstance(sys.stdout, PrefixedStream)
    assert sys.stdout.getvalue() == "UI: hello\n"


def _access(path: str, status: int, method: str = "GET"):
    import logging

    return logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:5", method, path, "1.1", status), None,
    )


def test_successful_polls_leave_the_access_log_but_errors_stay():
    from core.ui_log import QuietPollingFilter

    f = QuietPollingFilter()
    assert f.filter(_access("/api/v1/base-thread/snapshot", 200)) is False
    assert f.filter(_access("/api/v1/agent/confirmations?x=1", 200)) is False
    assert f.filter(_access("/api/v1/base-thread/snapshot", 502)) is True
    assert f.filter(_access("/api/v1/programs", 200)) is True
    assert f.filter(_access("/api/v1/system/machine", 200, "POST")) is True
