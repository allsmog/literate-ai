"""Project real filesystem observations onto consistent wide native IDs."""

import os
from contextlib import ExitStack, contextmanager
from unittest import mock


@contextmanager
def wide_stat_identifiers():
    """Preserve distinct measured nodes while projecting IDs beyond signed64."""
    devices, nodes = {}, {}

    class WideStat:
        def __init__(self, actual):
            self.actual = actual
            self.st_dev = devices.setdefault(actual.st_dev, (1 << 63) + len(devices))
            self.st_ino = nodes.setdefault(
                (actual.st_dev, actual.st_ino), (1 << 127) + len(nodes)
            )

        def __getattr__(self, name):
            return getattr(self.actual, name)

    class WideEntry:
        def __init__(self, actual):
            self.actual = actual

        def __getattr__(self, name):
            return getattr(self.actual, name)

        def stat(self, *, follow_symlinks=True):
            return WideStat(self.actual.stat(follow_symlinks=follow_symlinks))

    class WideScandir:
        def __init__(self, actual):
            self.actual = actual

        def __iter__(self):
            return self

        def __next__(self):
            return WideEntry(next(self.actual))

        def __enter__(self):
            self.actual.__enter__()
            return self

        def __exit__(self, *args):
            return self.actual.__exit__(*args)

        def close(self):
            self.actual.close()

    scandir = os.scandir
    with ExitStack() as stack:
        for name in ("stat", "lstat", "fstat"):
            actual = getattr(os, name)

            def observe(*args, actual=actual, **kwargs):
                return WideStat(actual(*args, **kwargs))

            stack.enter_context(mock.patch.object(os, name, new=observe))
        stack.enter_context(
            mock.patch.object(
                os, "scandir", new=lambda path: WideScandir(scandir(path))
            )
        )
        yield
