"""Public native adoption preserves source, native checks and forge discovery."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path

_CHECKOUT_SOURCE_ROOT = (Path(__file__).resolve().parents[2] / "src").resolve()


def _source_checkout_root(package_file: str | os.PathLike[str] | None) -> Path | None:
    if not package_file:
        return None
    package_root = Path(package_file).resolve().parent.parent
    if (
        package_root.name == "src"
        and (package_root.parent / "pyproject.toml").is_file()
    ):
        return package_root
    return None


def _resolve_pythonpath(raw: str, base_cwd: Path) -> list[str]:
    entries: list[str] = []
    for entry in raw.split(os.pathsep):
        if not entry:
            continue
        candidate = Path(entry)
        resolved = str(
            candidate.resolve()
            if candidate.is_absolute()
            else (base_cwd / candidate).resolve()
        )
        if resolved not in entries:
            entries.append(resolved)
    return entries


def cli_subprocess_environment(
    base_env: Mapping[str, str] | None = None,
    *,
    base_cwd: Path | None = None,
    imported_package_file: str | os.PathLike[str] | None = None,
    checkout_source_root: Path | None = None,
) -> dict[str, str]:
    """Build a child CLI environment bound to the intended checkout or wheel.

    In source-test mode, resolves relative ``PYTHONPATH`` entries before
    changing ``cwd`` so an editable interpreter reused from another worktree
    cannot redirect child CLIs to that worktree's checkout. In installed-wheel
    mode (``PYTHONPATH`` unset and ``literate_ai`` imported from site-packages),
    preserves isolated wheel imports without injecting ``PYTHONPATH``.
    """

    environment = {
        **(os.environ if base_env is None else base_env),
        "LITAI_NO_SELF_UPDATE": "1",
    }
    cwd = Path.cwd().resolve() if base_cwd is None else Path(base_cwd).resolve()
    expected_source = (
        _CHECKOUT_SOURCE_ROOT
        if checkout_source_root is None
        else Path(checkout_source_root).resolve()
    )
    if imported_package_file is None:
        module = sys.modules.get("literate_ai")
        if module is None:
            import literate_ai as module
        imported_package_file = getattr(module, "__file__", None)
    imported_source = _source_checkout_root(imported_package_file)

    raw_pythonpath = environment.get("PYTHONPATH", "")
    if raw_pythonpath:
        entries = _resolve_pythonpath(raw_pythonpath, cwd)
        if imported_source is not None:
            source_text = str(imported_source)
            if source_text in entries:
                entries.remove(source_text)
            entries.insert(0, source_text)
        environment["PYTHONPATH"] = os.pathsep.join(entries)
        return environment

    if imported_source is not None:
        if (
            expected_source / "literate_ai" / "__init__.py"
        ).is_file() and imported_source != expected_source:
            raise RuntimeError(
                "source-test interpreter imported literate_ai from a different "
                f"editable checkout ({imported_source}) than this checkout "
                f"({expected_source}); set PYTHONPATH to the target checkout or use "
                "its own Python environment"
            )
        environment["PYTHONPATH"] = str(imported_source)
    return environment


# Native seeds are copied after Git returns; detached maintenance must not
# mutate their object directories while another test copies the fixture.
_GIT_FOREGROUND = (
    "-c",
    "maintenance.auto=false",
    "-c",
    "gc.auto=0",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "core.fsmonitor=false",
)


def git_at(root, *args, content=None):
    try:
        return subprocess.run(
            ["git", *_GIT_FOREGROUND, "-C", str(root), *args],
            input=content,
            capture_output=True,
            check=True,
            timeout=20,
        ).stdout
    except subprocess.CalledProcessError as error:
        error.add_note(error.stderr.decode("utf-8", errors="replace"))
        raise


def _disable_fixture_maintenance(root):
    # Product code also invokes Git directly against these disposable fixtures.
    git_at(root, "config", "--local", "maintenance.auto", "false")
    git_at(root, "config", "--local", "gc.auto", "0")


def commit_independent_repository(root, *, locked_files=None):
    # Windows byte-range locks prohibit Git from reading the active lock byte.
    # Stage only explicitly supplied fixture bytes without reading those paths;
    # callers still compare the released files with the resulting commit.
    locked = {
        path.relative_to(root).as_posix(): content
        for path, content in (locked_files or {}).items()
    }
    if locked and (root / ".git").exists():
        raise ValueError("locked fixture requires a new independent repository")
    git_at(root, "init", "-q")
    _disable_fixture_maintenance(root)
    if locked:
        candidates = git_at(
            root, "ls-files", "--others", "--exclude-standard", "-z"
        ).split(b"\0")
        paths = [
            os.fsdecode(path)
            for path in candidates
            if path and os.fsdecode(path) not in locked
        ]
        if paths:
            git_at(root, "--literal-pathspecs", "add", "--", *paths)
    else:
        git_at(root, "add", ".")
    for relative, content in locked.items():
        blob = (
            git_at(
                root, "hash-object", "-w", "--no-filters", "--stdin", content=content
            )
            .decode("ascii")
            .strip()
        )
        git_at(root, "update-index", "--add", "--cacheinfo", "100644", blob, relative)
    identity = (
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.test",
    )
    message = "independent native checkout"
    if locked:
        # Porcelain commit refreshes the index and can reread locked paths.
        tree = git_at(root, "write-tree").decode("ascii").strip()
        commit = git_at(root, *identity, "commit-tree", tree, "-m", message)
        git_at(root, "update-ref", "HEAD", commit.decode("ascii").strip(), "")
    else:
        git_at(root, *identity, "commit", "-qm", message)


class NativeRepositoryFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve() / "native"
        self.root.mkdir()
        files = {
            "Makefile": b"check:\n\tpython3 -m unittest discover -s tests\n",
            "src/native.py": b"def value():\n    return 4\n",
            "tests/test_native.py": (
                b"import unittest\nfrom src.native import value\n"
                b"class Native(unittest.TestCase):\n"
                b"    def test_value(self): self.assertEqual(value(), 4)\n"
            ),
            ".github/workflows/native.yml": (
                b"name: native\non: [push]\njobs:\n  test:\n"
                b"    runs-on: ubuntu-latest\n    steps:\n      - run: make check\n"
            ),
            "AGENTS.md": b"Custom project instructions: preserve this file.\n",
            ".gitignore": b"__pycache__/\n",
            "README.md": b"# Native application\n\nRun `make check`.\n",
        }
        for relative, content in files.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.git("init", "-q")
        _disable_fixture_maintenance(self.root)
        self.git("add", ".")
        self.git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.test",
            "commit",
            "-qm",
            "native source",
        )
        self.original = {
            relative: (
                hashlib.sha256(content).hexdigest(),
                (self.root / relative).stat().st_mode,
            )
            for relative, content in files.items()
        }

    def git(self, *args):
        return subprocess.run(
            ["git", *_GIT_FOREGROUND, "-C", str(self.root), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout.strip()

    def cli(self, *args, success=True):
        environment = cli_subprocess_environment()
        result = subprocess.run(
            [sys.executable, "-P", "-m", "literate_ai.cli", "--json", *map(str, args)],
            cwd=self.root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return json.loads(result.stdout or result.stderr)

    def assert_original(self):
        for relative, (digest, mode) in self.original.items():
            path = self.root / relative
            self.assertEqual(
                hashlib.sha256(path.read_bytes()).hexdigest(), digest, relative
            )
            self.assertEqual(path.stat().st_mode, mode, relative)
        self.assertEqual(self.git("diff", "--name-only", "HEAD"), "")
