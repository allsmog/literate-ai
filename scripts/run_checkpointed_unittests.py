"""Repository adapter for installed fail-fast unittest checkpointing."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[1]
    source = str((root / "src").resolve())
    if source not in sys.path:
        sys.path.insert(0, source)
    raw = os.environ.get("PYTHONPATH", "")
    cwd = Path.cwd().resolve()
    entries = [source]
    for entry in raw.split(os.pathsep):
        if not entry:
            continue
        candidate = Path(entry)
        resolved = str(
            candidate.resolve()
            if candidate.is_absolute()
            else (cwd / candidate).resolve()
        )
        if resolved not in entries:
            entries.append(resolved)
    os.environ["PYTHONPATH"] = os.pathsep.join(entries)


_bootstrap()

from literate_ai.application.pinned_test_dispatch import (  # noqa: E402
    PinDispatchService,
)
from literate_ai.test_checkpointing import main as _main  # noqa: E402
from literate_ai.test_checkpointing import (  # noqa: E402
    run_unittest_suite as run_suite,
)

__all__ = ["PinDispatchService", "run_suite"]


def main() -> int:
    return _main(["python", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
