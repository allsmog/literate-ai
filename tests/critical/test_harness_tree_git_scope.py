"""The single tagged Git walk captures exactly what the five-walk capture did.

``_git_visible_scope`` reads cached, untracked, deleted and stage records from
one ``git ls-files -t --stage`` walk. These tests compare it, byte for byte,
with the separate listings and with the retained pre-1.4 oracle on fixture
trees covering every Git state the capture can observe.
"""

from __future__ import annotations

import errno
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from literate_ai.adapters import harness_tree
from tests.support.harness_tree_scope_oracle import oracle_git_visible_scope
from tests.support.symlinks import symlinks_followable

_POSIX_NAMES = os.name != "nt"
_IDENTITY = (
    "-c",
    "user.name=Fixture",
    "-c",
    "user.email=fixture@example.test",
    "-c",
    "commit.gpgsign=false",
)
# Windows forbids "*" and "?" in names; keep the pathspec-magic prefix on POSIX.
_WEIRD = "sub [x]*?" if _POSIX_NAMES else "sub [x]"


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(
        ("git", *_IDENTITY, "-C", str(root), *args),
        check=True,
        capture_output=True,
        input=stdin,
        timeout=60,
    ).stdout


def _write(root: Path, relative: str, content: bytes = b"x\n") -> Path:
    path = root.joinpath(*relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _init(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "--quiet")
    _git(root, "config", "core.autocrlf", "false")


def _commit(root: Path, message: str = "fixture") -> None:
    _git(root, "commit", "--quiet", "--allow-empty", "-m", message)


def _blob(root: Path, content: bytes) -> str:
    return _git(root, "hash-object", "-w", "--stdin", stdin=content).decode().strip()


def _non_utf8_name_constructible(parent: Path) -> bool:
    """Probe, in a private directory, whether this filesystem stores byte names.

    APFS refuses a non-UTF-8 name with EILSEQ; any other failure is a real error.
    """
    probe = Path(tempfile.mkdtemp(prefix="name-probe-", dir=parent))
    try:
        Path(os.fsdecode(bytes(probe) + b"/probe-\xff.txt")).write_bytes(b"x")
    except OSError as error:
        if error.errno != errno.EILSEQ:
            raise
        return False
    finally:
        shutil.rmtree(probe)
    return True


def _outcome(function, root: Path):
    try:
        return ("result", function(root))
    except Exception as exc:  # noqa: BLE001 - compare failures exactly
        return ("error", type(exc), str(exc))


@unittest.skipIf(shutil.which("git") is None, "git is unavailable")
class GitVisibleScopeEquivalenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name).resolve()
        self.symlinks = symlinks_followable(self.parent)
        environment = {
            "GIT_CONFIG_GLOBAL": str(self.parent / "global.gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        (self.parent / "global.gitconfig").write_bytes(b"")
        patcher = mock.patch.dict(os.environ, environment)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_equivalent(self, root: Path) -> None:
        expected = _outcome(oracle_git_visible_scope, root)
        actual = _outcome(harness_tree._git_visible_scope, root)
        self.assertEqual(actual, expected, root)
        if expected[0] == "result":
            with mock.patch.object(
                harness_tree, "_git_visible_scope", oracle_git_visible_scope
            ):
                old_capture = harness_tree.capture_retained_source_scope(root)
            self.assertEqual(
                harness_tree.capture_retained_source_scope(root), old_capture
            )

    def assert_listings_split_exactly(self, top: Path, prefix: str) -> None:
        def run(*arguments):
            result = harness_tree._run_git(top, shutil.which("git"), *arguments)
            self.assertIsNotNone(result, arguments)
            return result

        combined = run(
            "ls-files",
            "-z",
            "-t",
            "--stage",
            "--cached",
            "--deleted",
            "--others",
            "--exclude-standard",
            "--",
            prefix,
        )
        expected = (
            run(
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                prefix,
            ),
            run("ls-files", "-z", "--deleted", "--", prefix),
            run("ls-files", "-z", "--stage", "--", prefix),
        )
        self.assertEqual(harness_tree._split_tagged_listing(combined), expected)

    def build_every_case(self, ignorecase: bool = False) -> Path:
        root = self.parent / ("case-repo" if ignorecase else "repo")
        _init(root)
        if ignorecase:
            _git(root, "config", "core.ignorecase", "true")
        weird = _WEIRD
        names = [
            "tracked.txt",
            "keep/deleted.txt",
            "keep/renamed-old.txt",
            "keep/moved-on-disk.txt",
            "keep/skip.txt",
            "keep/assumed.txt",
            "keep/assumed-present.txt",
            "with space/file name.txt",
            "unicodé/naïve-文件.txt",
            f"{weird}/inner.txt",
            f"{weird}/deep/leaf.txt",
            "ignored-dir/forced.txt",
            "Readme.md",
        ]
        if _POSIX_NAMES:
            names += ["odd/new\nline.txt", "odd/tab\there.txt", 'odd/"quoted".txt']
        for name in names:
            _write(root, name, name.encode() + b"\n")
        _write(root, ".gitignore", b"ignored-dir/\n*.log\n/build-out/\n")
        _write(root, f"{weird}/.gitignore", b"local-ignored/\n")
        _git(root, "add", "--", *[n for n in names if not n.startswith("ignored")])
        _git(root, "add", ".gitignore", f"{weird}/.gitignore")
        _git(root, "add", "-f", "ignored-dir/forced.txt")
        if self.symlinks:
            (root / "link-tracked").symlink_to("tracked.txt")
            _git(root, "add", "link-tracked")
        # An initialized embedded repository recorded as a gitlink.
        module = root / "module"
        _init(module)
        _write(module, "inside.txt")
        _write(module, ".gitignore", b"*.tmp\n")
        _git(module, "add", ".")
        _commit(module)
        _write(module, "untracked-in-module.txt")
        _write(module, "scratch.tmp")
        (module / "gone.txt").write_bytes(b"gone\n")
        _git(module, "add", "gone.txt")
        _commit(module, "gone")
        (module / "gone.txt").unlink()
        _git(root, "add", "module")
        # Uninitialized gitlinks: an empty directory and an absent directory.
        commit = _git(module, "rev-parse", "HEAD").decode().strip()
        for gitlink in ("ghost-empty", f"{weird}/ghost-absent"):
            _git(
                root,
                "update-index",
                "--add",
                "--cacheinfo",
                f"160000,{commit},{gitlink}",
            )
        (root / "ghost-empty").mkdir()
        _commit(root)

        # Working-tree and index states after the commit.
        (root / "keep/deleted.txt").unlink()
        _git(root, "mv", "keep/renamed-old.txt", "keep/renamed-new.txt")
        os.replace(root / "keep/moved-on-disk.txt", root / "keep/moved-new.txt")
        _git(root, "update-index", "--skip-worktree", "keep/skip.txt")
        (root / "keep/skip.txt").unlink()
        _git(root, "update-index", "--assume-unchanged", "keep/assumed.txt")
        (root / "keep/assumed.txt").unlink()
        _git(root, "update-index", "--assume-unchanged", "keep/assumed-present.txt")
        _write(root, "intent.txt")
        _git(root, "add", "-N", "intent.txt")
        _write(root, "staged-new.txt")
        _git(root, "add", "staged-new.txt")
        _write(root, "staged-then-deleted.txt")
        _git(root, "add", "staged-then-deleted.txt")
        (root / "staged-then-deleted.txt").unlink()
        blobs = [_blob(root, f"stage {n}\n".encode()) for n in (1, 2, 3)]
        _git(
            root,
            "update-index",
            "--index-info",
            stdin="".join(
                f"100644 {blob} {stage}\tconflict.txt\n"
                for stage, blob in enumerate(blobs, start=1)
            ).encode(),
        )
        _write(root, "conflict.txt", b"<<<<<<< ours\n")
        _write(root, "untracked.txt")
        _write(root, "README.md", b"case twin\n")
        _write(root, "with space/untracked file.txt")
        _write(root, "unicodé/ünträcked.txt")
        _write(root, f"{weird}/untracked inner.txt")
        _write(root, f"{weird}/local-ignored/hidden.txt")
        _write(root, "ignored-dir/extra.txt")
        _write(root, "trace.log")
        _write(root, "keep/nested.log")
        _write(root, "build-out/artifact.bin")
        (root / "empty-dir").mkdir()
        _init(root / "nested-repo")
        _write(root, "nested-repo/file.txt")
        if _POSIX_NAMES:
            _write(root, "odd/untracked\nnewline.txt")
            _write(root, "odd/ leading-space.txt")
        if self.symlinks:
            (root / "link-untracked").symlink_to("untracked.txt")
            (root / "link-dangling").symlink_to("does-not-exist")
            (root / "link-dir").symlink_to("keep", target_is_directory=True)
        return root

    def capture_roots(self, root: Path) -> list[Path]:
        weird = root / _WEIRD
        return [
            root,
            root / "keep",
            weird,
            weird / "deep",
            root / "module",
            root / "ghost-empty",
            root / "ignored-dir",
            root / "empty-dir",
            root / "nested-repo",
            root / "with space",
            root / "unicodé",
        ]

    def test_every_case_matches_the_five_walk_capture(self):
        root = self.build_every_case()
        for capture_root in self.capture_roots(root):
            with self.subTest(capture_root=capture_root.name):
                self.assert_equivalent(capture_root)
        for prefix in (".", "keep", _WEIRD, "module", "ignored-dir"):
            with self.subTest(prefix=prefix):
                self.assert_listings_split_exactly(root, prefix)
        paths, excluded = harness_tree._git_visible_scope(root)
        # Guard the fixture itself: each state must actually be present.
        self.assertIn("module/inside.txt", paths)
        self.assertIn("module/untracked-in-module.txt", paths)
        self.assertNotIn("keep/deleted.txt", paths)
        self.assertIn("keep/renamed-new.txt", paths)
        self.assertIn("keep/moved-new.txt", paths)
        self.assertIn("keep/assumed-present.txt", paths)
        self.assertIn("conflict.txt", paths)
        self.assertIn("intent.txt", paths)
        self.assertIn("ignored-dir/forced.txt", paths)
        self.assertIn("unicodé/naïve-文件.txt", paths)
        self.assertIn("ignored-dir/extra.txt", excluded)
        self.assertIn("build-out", excluded)
        self.assertIn("module/scratch.tmp", excluded)
        if _POSIX_NAMES:
            self.assertIn("odd/new\nline.txt", paths)
        if self.symlinks:
            self.assertIn("link-dangling", paths)

    def test_case_insensitive_configuration_matches(self):
        root = self.build_every_case(ignorecase=True)
        for capture_root in self.capture_roots(root):
            with self.subTest(capture_root=capture_root.name):
                self.assert_equivalent(capture_root)
        self.assert_listings_split_exactly(root, ".")

    def test_sparse_checkout_matches(self):
        root = self.parent / "sparse"
        _init(root)
        for name in (
            "keep/a.txt",
            "keep/b.txt",
            "drop/c.txt",
            "drop/d d.txt",
            "top.txt",
        ):
            _write(root, name)
        _git(root, "add", ".")
        _commit(root)
        _git(root, "sparse-checkout", "set", "--no-cone", "/keep/", "/top.txt")
        self.assertFalse((root / "drop").exists())
        _write(root, "drop/c.txt", b"restored outside the sparse cone\n")
        _write(root, "drop/untracked.txt")
        (root / "keep/b.txt").unlink()
        for capture_root in (root, root / "keep", root / "drop"):
            with self.subTest(capture_root=capture_root.name):
                self.assert_equivalent(capture_root)
        self.assert_listings_split_exactly(root, ".")
        self.assertIn("S ", _git(root, "ls-files", "-t").decode())

    def test_refusals_and_fallbacks_match(self):
        outside = self.parent / "not-a-repository"
        outside.mkdir()
        _write(outside, "file.txt")
        self.assertIsNone(harness_tree._git_visible_scope(outside))
        self.assert_equivalent(outside)
        root = self.parent / "refusals"
        _init(root)
        _write(root, "ok.txt")
        _git(root, "add", "ok.txt")
        _commit(root)
        self.assert_equivalent(root / ".git")
        if _POSIX_NAMES:
            _write(root, "tracked\\slash.txt")
            _git(root, "add", "tracked\\slash.txt")
            _commit(root, "slash")
            (root / "tracked\\slash.txt").unlink()
            _write(root, "untracked\\slash.txt")
            self.assert_equivalent(root)
            self.assertEqual(
                _outcome(harness_tree._git_visible_scope, root)[0], "error"
            )
            (root / "untracked\\slash.txt").unlink()
            # Malformed Git path bytes are refused unconditionally by
            # test_malformed_reported_paths_match; only a real non-UTF-8 file
            # needs a filesystem that can store it.
            with self.subTest(fixture="non-UTF-8 file name"):
                if not _non_utf8_name_constructible(self.parent):
                    self.skipTest("filesystem refuses non-UTF-8 file names")
                Path(os.fsdecode(bytes(root) + b"/bad-\xff.txt")).write_bytes(b"x")
                self.assert_equivalent(root)
                self.assertEqual(
                    _outcome(harness_tree._git_visible_scope, root)[0], "error"
                )

    def plain_repository(self) -> Path:
        root = self.parent / "plain"
        _init(root)
        _write(root, "a.txt")
        _write(root, "gone.txt")
        _write(root, ".gitignore", b"*.log\n")
        _git(root, "add", ".")
        _commit(root)
        (root / "gone.txt").unlink()
        _write(root, "new.txt")
        _write(root, "x.log")
        return root

    def test_injected_git_failures_match(self):
        roots = (self.build_every_case(), self.plain_repository())
        real_run = subprocess.run
        selectors = {
            "rev-parse": lambda argv, cwd: "rev-parse" in argv,
            "stage": lambda argv, cwd: "--stage" in argv,
            "deleted": lambda argv, cwd: "--deleted" in argv,
            "ignored": lambda argv, cwd: "--ignored" in argv,
            "cached": lambda argv, cwd: "--cached" in argv,
            "every-ls-files": lambda argv, cwd: "ls-files" in argv,
            "gitlink-child-stage": lambda argv, cwd: (
                "--stage" in argv and Path(cwd).name == "module"
            ),
            "gitlink-child-rev-parse": lambda argv, cwd: (
                "rev-parse" in argv and Path(cwd).name == "module"
            ),
        }

        def failure(selector, mode):
            def run(argv, *arguments, **keywords):
                if selector(tuple(argv), keywords.get("cwd", ".")):
                    if mode == "timeout":
                        raise subprocess.TimeoutExpired(argv, 30)
                    if mode == "oserror":
                        raise OSError("injected launch failure")
                    return subprocess.CompletedProcess(argv, 128, b"", b"")
                return real_run(argv, *arguments, **keywords)

            return mock.patch.object(harness_tree.subprocess, "run", run)

        for root in roots:
            for name, selector in selectors.items():
                for mode in ("timeout", "exit", "oserror"):
                    with self.subTest(root=root.name, selector=name, mode=mode):
                        with failure(selector, mode):
                            expected = _outcome(oracle_git_visible_scope, root)
                            actual = _outcome(harness_tree._git_visible_scope, root)
                        self.assertEqual(actual, expected)
                        if name == "stage":
                            self.assertEqual(
                                actual,
                                (
                                    "error",
                                    ValueError,
                                    "Git could not enumerate retained gitlinks",
                                ),
                            )

    def test_corrupt_index_matches(self):
        root = self.plain_repository()
        (root / ".git" / "index").write_bytes(b"DIRC corrupt index fixture")
        self.assertIsNone(oracle_git_visible_scope(root))
        self.assert_equivalent(root)

    def test_malformed_reported_paths_match(self):
        root = self.plain_repository()
        real_run = subprocess.run
        oid = b"0" * 40
        malformed = [b"../escape", b"/absolute", b"a//b", b"./dot", b"trailing/"]
        if _POSIX_NAMES:
            malformed += [b"back\\slash", b"bad-\xff"]
        kinds = ("untracked", "cached", "gitlink", "deleted", "ignored")

        def inject(path, kind):
            mode = b"160000" if kind == "gitlink" else b"100644"
            stage = mode + b" " + oid + b" 0\t" + path
            cached = kind in {"cached", "gitlink", "deleted"}

            def extra(argv):
                if "--ignored" in argv:
                    return path + b"\0" if kind == "ignored" else b""
                if "-t" in argv:
                    if kind == "untracked":
                        return b"? " + path + b"\0"
                    records = b"H " + stage + b"\0" if cached else b""
                    if kind == "deleted":
                        records += b"R " + stage + b"\0"
                    return records
                if "--cached" in argv:
                    return path + b"\0" if kind == "untracked" or cached else b""
                if "--deleted" in argv:
                    return path + b"\0" if kind == "deleted" else b""
                if "--stage" in argv:
                    return stage + b"\0" if cached else b""
                return b""

            def run(argv, *arguments, **keywords):
                completed = real_run(argv, *arguments, **keywords)
                if "ls-files" in argv and completed.returncode == 0:
                    completed.stdout += extra(tuple(argv))
                return completed

            return mock.patch.object(harness_tree.subprocess, "run", run)

        for path in malformed:
            for kind in kinds:
                with self.subTest(path=path, kind=kind):
                    with inject(path, kind):
                        expected = _outcome(oracle_git_visible_scope, root)
                        actual = _outcome(harness_tree._git_visible_scope, root)
                    self.assertEqual(actual, expected)

    def test_capture_spawns_three_git_walks_without_gitlinks(self):
        root = self.parent / "spawns"
        _init(root)
        _write(root, "a.txt")
        _git(root, "add", "a.txt")
        _commit(root)
        calls = []
        original = harness_tree._run_git

        def counting(*arguments):
            calls.append(arguments[2:])
            return original(*arguments)

        with mock.patch.object(harness_tree, "_run_git", counting):
            harness_tree.capture_retained_source_scope(root)
        self.assertEqual(len(calls), 3, calls)

    def test_randomized_trees_match(self):
        alphabet = ["a", "B", "c d", "é", "文", "-", "_", "x.y"]
        for seed in range(12):
            with self.subTest(seed=seed):
                generator = random.Random(seed)
                root = self.parent / f"random-{seed}"
                _init(root)
                directories = ["", "d1", "d1/d2", "e f", "ü"]
                names = set()
                while len(names) < 18:
                    stem = "".join(generator.choice(alphabet) for _ in range(3))
                    directory = generator.choice(directories)
                    names.add(f"{directory}/{stem}.t" if directory else f"{stem}.t")
                names = sorted(names)
                for name in names:
                    _write(root, name, generator.randbytes(8))
                patterns = generator.sample(["*.log", "d1/d2/", "é*", "/ü/"], 2)
                _write(root, ".gitignore", "\n".join(patterns).encode() + b"\n")
                tracked = [n for n in names if generator.random() < 0.6]
                if tracked:
                    _git(root, "add", "-f", "--", *tracked)
                _commit(root)
                for name in names:
                    path = root.joinpath(*name.split("/"))
                    choice = generator.random()
                    if choice < 0.15:
                        path.unlink()
                    elif choice < 0.25 and name in tracked:
                        _git(root, "rm", "--quiet", "--cached", "--", name)
                    elif choice < 0.32 and name in tracked:
                        _git(root, "update-index", "--skip-worktree", "--", name)
                        if generator.random() < 0.5:
                            path.unlink()
                    elif choice < 0.40:
                        _write(root, f"{name}.log")
                for capture_root in (root, *(root / d for d in directories if d)):
                    if capture_root.is_dir():
                        self.assert_equivalent(capture_root)
                self.assert_listings_split_exactly(root, ".")


if __name__ == "__main__":
    unittest.main()
