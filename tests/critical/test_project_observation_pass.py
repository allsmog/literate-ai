"""Operation-scoped project observation pass reuse and fail-closed verification."""

from __future__ import annotations

import contextvars
import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

import literate_ai.project_authority_graph as authority_graph
import literate_ai.projects as projects
from literate_ai._atomic_publication import atomic_publication_scope
from literate_ai.adapters import component_lock_planning as lock_planning
from literate_ai.adapters import legacy_generation_catalog as flavor_catalog
from literate_ai.adapters import project_validation
from literate_ai.adapters.project_validation import (
    FilesystemProjectValidationAdapter,
    ProjectValidationError,
)
from literate_ai.projects import (
    PROJECT_FILENAME,
    ProjectConfigurationStore,
    ProjectError,
    _is_relative_to,
    _project_observation_pass,
    contained_catalog_coordinates,
    discover_project,
    project_observation_pass,
    project_skill_manifest_paths,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class _NoOpScopedWriter:
    def publish(
        self,
        path: Path,
        content: bytes,
        *,
        require_current=None,
        preserve_mode: bool = False,
    ) -> None:
        raise AssertionError("publish should not be called")


def _write_minimal_project(root: Path, *, project_id: str = "obs-pass-test") -> Path:
    manifest = json.loads((REPO_ROOT / PROJECT_FILENAME).read_text(encoding="utf-8"))
    manifest["project_id"] = project_id
    manifest["component_roots"] = ["components"]
    manifest["documentation_roots"] = ["docs"]
    manifest["flavor_roots"] = ["flavors"]
    manifest["skill_roots"] = ["skills"]
    manifest["workflow_roots"] = ["workflows"]
    manifest["routing_roots"] = ["routing"]
    manifest["default_flavor_selectors"] = []
    (root / PROJECT_FILENAME).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (root / "SKILL.md").write_text(
        "---\nname: obs-pass-test\ndescription: Test skill\n---\n\n# Test\n",
        encoding="utf-8",
    )
    for directory in (
        "docs",
        "components",
        "flavors",
        "skills/agent",
        "workflows",
        "routing",
    ):
        (root / directory).mkdir(parents=True, exist_ok=True)
    return root


def _spy_method(cls: type, name: str):
    original = getattr(cls, name)
    counter = [0]

    def wrapper(*args, **kwargs):
        counter[0] += 1
        return original(*args, **kwargs)

    return mock.patch.object(cls, name, wrapper), counter


class ProjectObservationPassTests(unittest.TestCase):
    def test_pass_reuses_pure_observations_and_reobserves_on_close(self) -> None:
        with tempfile.TemporaryDirectory(prefix="obs-pass-") as tmp:
            root = _write_minimal_project(Path(tmp).resolve())
            store = ProjectConfigurationStore(root)

            read_patch, read_calls = _spy_method(ProjectConfigurationStore, "_read")
            with (
                mock.patch.object(
                    ProjectConfigurationStore,
                    "_observe_context",
                    wraps=ProjectConfigurationStore._observe_context,
                ) as observe_context,
                read_patch,
                mock.patch.object(
                    projects,
                    "_contained_catalog_coordinates",
                    wraps=projects._contained_catalog_coordinates,
                ) as observe_coords,
            ):
                with project_observation_pass():
                    self.assertIsNotNone(_project_observation_pass())
                    for _ in range(5):
                        ctx = ProjectConfigurationStore.context(root)
                        snap = store.read()
                        coords = contained_catalog_coordinates(root)
                    # Inside the pass, each unique key is observed once.
                    self.assertEqual(observe_context.call_count, 1)
                    self.assertEqual(read_calls[0], 1)
                    self.assertEqual(observe_coords.call_count, 1)
                    # Callers receive isolated copies, never shared mutable state.
                    fresh = store.read()
                    self.assertIsNot(snap, fresh)
                    self.assertIsNot(snap.definition, fresh.definition)
                    self.assertEqual(snap.definition, fresh.definition)
                    coords["injected"] = "litai/injected"
                    self.assertEqual(contained_catalog_coordinates(root), {})
                    self.assertEqual(ctx.root, root)

                # Closing re-observed each reused value once with no active frame.
                self.assertIsNone(_project_observation_pass())
                self.assertEqual(read_calls[0], 2)
                self.assertEqual(observe_coords.call_count, 2)
                self.assertGreaterEqual(observe_context.call_count, 2)

    def test_pass_is_thread_bound_and_bypassed_under_atomic_writer(self) -> None:
        with tempfile.TemporaryDirectory(prefix="obs-thread-") as tmp:
            root = _write_minimal_project(Path(tmp).resolve())
            seen_in_worker: list[object] = []
            seen_under_writer: list[object] = []

            with project_observation_pass():
                copied = contextvars.copy_context()

                def worker() -> None:
                    seen_in_worker.append(copied.run(_project_observation_pass))

                thread = threading.Thread(target=worker)
                thread.start()
                thread.join()

                with atomic_publication_scope(_NoOpScopedWriter()):
                    seen_under_writer.append(_project_observation_pass())
                    # Reading under an atomic writer bypasses the frame entirely.
                    with mock.patch.object(
                        ProjectConfigurationStore,
                        "_observe_context",
                        wraps=ProjectConfigurationStore._observe_context,
                    ) as observe_context:
                        ProjectConfigurationStore.context(root)
                        ProjectConfigurationStore.context(root)
                        self.assertEqual(observe_context.call_count, 2)

            self.assertEqual(seen_in_worker, [None])
            self.assertEqual(seen_under_writer, [None])
            self.assertIsNone(_project_observation_pass())

    def test_exception_unwinds_frame_without_closing_check(self) -> None:
        with tempfile.TemporaryDirectory(prefix="obs-exc-") as tmp:
            root = _write_minimal_project(Path(tmp).resolve())
            with (
                mock.patch.object(
                    projects, "_require_project_observation_pass_current"
                ) as close_check,
                self.assertRaisesRegex(RuntimeError, "boom"),
            ):
                with project_observation_pass():
                    ProjectConfigurationStore.context(root)
                    raise RuntimeError("boom")
            close_check.assert_not_called()
            self.assertIsNone(_project_observation_pass())

    def test_closing_reobservation_refuses_manifest_change(self) -> None:
        with tempfile.TemporaryDirectory(prefix="obs-manifest-") as tmp:
            root = _write_minimal_project(Path(tmp).resolve())
            store = ProjectConfigurationStore(root)
            with self.assertRaises(ProjectError) as raised:
                with project_observation_pass():
                    before = store.read()
                    mutated = before.content.replace(
                        b"obs-pass-test", b"changed-mid-pass"
                    )
                    (root / PROJECT_FILENAME).write_bytes(mutated)
            self.assertEqual(raised.exception.code, "project.manifest_stale")
            self.assertIsNone(_project_observation_pass())

    def test_closing_reobservation_refuses_context_coordinate_and_skill_changes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="obs-drift-") as tmp:
            root = _write_minimal_project(Path(tmp).resolve())
            project = discover_project(root)
            self.assertIsNotNone(project)
            assert project is not None

            with self.assertRaises(ProjectError) as ctx_err:
                with project_observation_pass():
                    original_context = ProjectConfigurationStore.context(root)
                    frame = _project_observation_pass()
                    assert frame is not None
                    frame.contexts[root] = projects.ProjectContext(
                        original_context.root,
                        original_context.framework_root,
                        directory_binding=None,
                    )
            self.assertEqual(ctx_err.exception.code, "project.manifest_stale")

            with self.assertRaises(ProjectError) as coord_err:
                with project_observation_pass():
                    contained_catalog_coordinates(root)
                    # Force drift during closing re-observation.
                    frame = _project_observation_pass()
                    assert frame is not None
                    frame.coordinates[root] = {"skills/a": "litai/skills/a"}
            self.assertEqual(
                coord_err.exception.code, "project.skill_placement_conflict"
            )

            with self.assertRaises(ProjectError) as skill_err:
                with project_observation_pass():
                    project_skill_manifest_paths(project)
                    added = root / "skills/agent/new-skill/SKILL.md"
                    added.parent.mkdir(parents=True, exist_ok=True)
                    added.write_text(
                        "---\nname: new-skill\n"
                        "description: Added mid-pass\n---\n\n# New\n",
                        encoding="utf-8",
                    )
            self.assertEqual(skill_err.exception.code, "project.skill_invalid")

    def test_validation_pass_consolidates_observations_and_matches_uncached_result(
        self,
    ) -> None:
        adapter = FilesystemProjectValidationAdapter()

        def run_validation(
            *, use_pass: bool
        ) -> tuple[dict[str, object], dict[str, int]]:
            read_patch, read_calls = _spy_method(ProjectConfigurationStore, "_read")
            with (
                mock.patch.object(
                    ProjectConfigurationStore,
                    "_observe_context",
                    wraps=ProjectConfigurationStore._observe_context,
                ) as ctx_calls,
                read_patch,
                mock.patch.object(
                    projects,
                    "_contained_catalog_coordinates",
                    wraps=projects._contained_catalog_coordinates,
                ) as coord_calls,
                mock.patch.object(
                    projects,
                    "_project_skill_manifest_paths",
                    wraps=projects._project_skill_manifest_paths,
                ) as skill_calls,
                mock.patch.object(
                    flavor_catalog,
                    "_load_legacy_flavor_entries",
                    wraps=flavor_catalog._load_legacy_flavor_entries,
                ) as flavor_calls,
                mock.patch.object(
                    project_validation,
                    "project_observation_pass",
                    wraps=project_observation_pass,
                )
                if use_pass
                else mock.patch.object(
                    project_validation,
                    "project_observation_pass",
                    return_value=nullcontext(),
                ),
            ):
                if use_pass:
                    result = adapter.validate(
                        REPO_ROOT,
                        require_authority_review=False,
                        include_test_receipt=False,
                        synchronize_source_intelligence=False,
                    )
                else:
                    result = adapter._validate(
                        REPO_ROOT,
                        require_authority_review=False,
                        include_test_receipt=False,
                        synchronize_source_intelligence=False,
                    )
            counts = {
                "context": ctx_calls.call_count,
                "read": read_calls[0],
                "coords": coord_calls.call_count,
                "skills": skill_calls.call_count,
                "flavors": flavor_calls.call_count,
            }
            return result, counts

        uncached_result, uncached = run_validation(use_pass=False)
        cached_result, cached = run_validation(use_pass=True)

        self.assertEqual(cached_result, uncached_result)
        self.assertLess(cached["context"], uncached["context"])
        self.assertLess(cached["read"], uncached["read"])
        self.assertLess(cached["coords"], uncached["coords"])
        self.assertLess(cached["skills"], uncached["skills"])
        # Flavor catalog is loaded once inside _read_project_authority_file_inputs
        # and reused by project_authority_graph in the same pass.
        self.assertEqual(cached["flavors"], 1)
        self.assertIsNone(_project_observation_pass())

    def test_validation_and_catalog_recheck_translate_closing_drift_errors(
        self,
    ) -> None:
        adapter = FilesystemProjectValidationAdapter()
        with (
            mock.patch.object(
                projects,
                "_require_project_observation_pass_current",
                side_effect=ProjectError("project.manifest_stale", "drifted"),
            ),
            self.assertRaises(ProjectValidationError) as val_err,
        ):
            adapter.validate(
                REPO_ROOT,
                require_authority_review=False,
                include_test_receipt=False,
                synchronize_source_intelligence=False,
            )
        self.assertEqual(val_err.exception.code, "project.manifest_stale")

        snapshot = lock_planning.FilesystemComponentLockPlanner().snapshot(
            REPO_ROOT / "samples" / "hello-component"
        )
        with (
            mock.patch.object(
                projects,
                "_require_project_observation_pass_current",
                side_effect=ProjectError("project.manifest_stale", "drifted"),
            ),
            self.assertRaises(lock_planning.ComponentLockPlanningError) as lock_err,
        ):
            snapshot.require_unchanged()
        self.assertEqual(lock_err.exception.code, "component_lock.project_changed")

    def test_authority_graph_reuses_same_pass_flavor_metadata_only_when_unowned(
        self,
    ) -> None:
        project = discover_project(REPO_ROOT)
        self.assertIsNotNone(project)
        assert project is not None
        flavor_roots = project.roots("flavor")
        entries = flavor_catalog.load_legacy_flavor_catalog_entries(flavor_roots)
        metadata = flavor_catalog.flavor_graph_metadata(entries)

        with mock.patch.object(
            authority_graph,
            "load_legacy_flavor_catalog_entries",
            side_effect=AssertionError("should not reload flavors"),
        ):
            reused = authority_graph.project_authority_graph(
                REPO_ROOT,
                include_component_locks=False,
                _loaded_flavor_metadata=(flavor_roots, metadata),
            )
        baseline = authority_graph.project_authority_graph(
            REPO_ROOT,
            include_component_locks=False,
        )
        self.assertEqual(reused.identity, baseline.identity)

        # Mismatched roots never reuse caller metadata.
        with mock.patch.object(
            authority_graph,
            "load_legacy_flavor_catalog_entries",
            wraps=flavor_catalog.load_legacy_flavor_catalog_entries,
        ) as reload_spy:
            authority_graph.project_authority_graph(
                REPO_ROOT,
                include_component_locks=False,
                _loaded_flavor_metadata=((), metadata),
            )
            self.assertEqual(reload_spy.call_count, 1)

    def test_is_relative_to_matches_pathlib_across_posix_and_windows_paths(
        self,
    ) -> None:
        posix_cases = [
            ("/a/b/c", "/a/b"),
            ("/a/b", "/a/b"),
            ("/a/bc", "/a/b"),
            ("/a", "/a/b"),
            ("/a/b/c", "/"),
            ("/", "/"),
            ("a/b/c", "a/b"),
            ("a/bc", "a/b"),
            ("a/b", ""),
            ("", ""),
        ]
        for left, right in posix_cases:
            p = PurePosixPath(left)
            q = PurePosixPath(right)
            self.assertEqual(_is_relative_to(p, q), p.is_relative_to(q), (left, right))

        windows_cases = [
            ("C:\\Alpha\\Beta\\Gamma", "c:\\alpha\\beta"),
            ("C:\\Alpha\\Beta", "C:\\Alpha\\Beta"),
            ("C:\\Alpha\\Beta2", "C:\\Alpha\\Beta"),
            ("D:\\Alpha\\Beta", "C:\\Alpha"),
            ("Alpha\\Beta", "alpha"),
        ]
        for left, right in windows_cases:
            p = PureWindowsPath(left)
            q = PureWindowsPath(right)
            self.assertEqual(_is_relative_to(p, q), p.is_relative_to(q), (left, right))


if __name__ == "__main__":
    unittest.main()
