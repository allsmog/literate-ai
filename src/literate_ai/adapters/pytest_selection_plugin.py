"""A pytest plugin that records the exact collected node IDs as structured JSON.

Loaded with ``-p literate_ai.adapters.pytest_selection_plugin`` and
``--receipt-selection-out PATH`` during ``--collect-only``. Node IDs are written
as pytest holds them (parametrisation IDs opaque); nothing is parsed from text.
"""

from __future__ import annotations

import json
from pathlib import Path

_OPTION = "--receipt-selection-out"


def pytest_addoption(parser) -> None:
    parser.addoption(_OPTION, default=None, help="write collected node IDs as JSON")


def _path(config) -> Path | None:
    value = config.getoption(_OPTION)
    return None if value is None else Path(value)


def pytest_collection_finish(session) -> None:
    path = _path(session.config)
    if path is not None:
        path.write_text(
            json.dumps(
                {
                    "nodeids": [item.nodeid for item in session.items],
                    "collection_errors": session.testsfailed,
                }
            ),
            encoding="utf-8",
        )


def pytest_sessionfinish(session, exitstatus) -> None:
    path = _path(session.config)
    if path is None:
        return
    value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    value["exitstatus"] = int(exitstatus)
    value["collection_errors"] = session.testsfailed
    path.write_text(json.dumps(value), encoding="utf-8")
