"""Causal cost-reduction and fail-closed drift controls for HTML verification (#129)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import pickle
import shutil
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import literate_ai.adapters.html_emitter as html_emitter
import literate_ai.adapters.html_framework as html_framework
import literate_ai.adapters.html_staleness as html_staleness
import literate_ai.adapters.html_surfaces as html_surfaces
import literate_ai.adapters.legacy_generation_catalog as catalog
from literate_ai.adapters.html_emitter import HtmlEmission, emit_html
from literate_ai.adapters.html_framework import (
    BoundHtmlFrameworkObservation,
    HtmlFrameworkObservation,
    html_framework_observation_scope,
    observe_html_framework,
)
from literate_ai.adapters.html_staleness import (
    _BoundHtmlInputsObservation,
    html_verification_observation_scope,
    verify_html_artifact,
    verify_html_artifacts,
)
from literate_ai.contracts.html_observability import (
    HtmlRenderRefusal,
    HtmlRenderRequest,
    HtmlStalenessReport,
    HtmlView,
)
from tests.critical import test_current_component_locks as lock_fixtures
from tests.support.fixtures_test_html_emitter import DISTRIBUTION, ROOT, STAMP


class _FakeDistribution:
    """Minimal non-editable wheel distribution backed by real temporary files."""

    def __init__(self, site_packages: Path, dist_info: Path, version: str = "1.4.0"):
        self._site_packages = site_packages
        self._dist_info = dist_info
        self.version = version
        self.metadata = {"Name": "literate-ai"}
        self.files = None

    def locate_file(self, path: str | Path) -> Path:
        return self._site_packages / path

    def read_text(self, filename: str) -> str | None:
        target = self._dist_info / filename
        if not target.exists():
            return None
        return target.read_text(encoding="utf-8")


def _write_fake_wheel(
    base: Path,
) -> tuple[_FakeDistribution, dict[str, Path], Path, Path]:
    site = base / "site-packages"
    pkg = site / "literate_ai"
    policies = pkg / "standard_policies"
    dist_info = site / "literate_ai-1.4.0.dist-info"
    v1_root = base / "share/literate-ai/schemas/v1"
    v2_root = base / "share/literate-ai/schemas/v2"
    for directory in (pkg, policies, dist_info, v1_root, v2_root):
        directory.mkdir(parents=True, exist_ok=True)

    init_file = pkg / "__init__.py"
    init_file.write_text('"""synthetic wheel init."""\n', encoding="utf-8")
    extra_file = pkg / "unimported_helper.py"
    extra_file.write_text("VALUE = 'alpha'\n", encoding="utf-8")
    policy_file = policies / "standard.json"
    policy_file.write_text('{"schema": "standard-policy"}\n', encoding="utf-8")
    metadata_file = dist_info / "METADATA"
    metadata_file.write_text(
        "Metadata-Version: 2.1\nName: literate-ai\nVersion: 1.4.0\n", encoding="utf-8"
    )
    v1_schema = v1_root / "sample.schema.json"
    v1_schema.write_text('{"title": "v1-alpha"}\n', encoding="utf-8")
    v2_schema = v2_root / "sample.schema.json"
    v2_schema.write_text('{"title": "v2-alpha"}\n', encoding="utf-8")

    entries = [
        ("literate_ai/__init__.py", init_file),
        ("literate_ai/unimported_helper.py", extra_file),
        ("literate_ai/standard_policies/standard.json", policy_file),
        ("literate_ai-1.4.0.dist-info/METADATA", metadata_file),
        ("../share/literate-ai/schemas/v1/sample.schema.json", v1_schema),
        ("../share/literate-ai/schemas/v2/sample.schema.json", v2_schema),
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for raw_path, file_path in entries:
        content = file_path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        writer.writerow([raw_path, f"sha256={digest}", str(len(content))])
    writer.writerow(["literate_ai-1.4.0.dist-info/RECORD", "", ""])
    (dist_info / "RECORD").write_text(buffer.getvalue(), encoding="utf-8")

    distribution = _FakeDistribution(site, dist_info)
    paths = {
        "init": init_file,
        "extra": extra_file,
        "v1_schema": v1_schema,
        "v2_schema": v2_schema,
        "record": dist_info / "RECORD",
        "direct_url": dist_info / "direct_url.json",
    }
    return distribution, paths, v1_root, v2_root


def _patch_fake_wheel(
    distribution: _FakeDistribution,
    init_file: Path,
    v1_root: Path,
    v2_root: Path,
):
    fake_module = types.ModuleType("literate_ai")
    fake_module.__file__ = str(init_file)

    def fake_schema_root(version: str = "v2") -> Path:
        return v1_root if version == "v1" else v2_root

    def fake_distributions(*, name: str | None = None):
        if name == "literate-ai":
            return (distribution,)
        return ()

    return (
        mock.patch.dict(sys.modules, {"literate_ai": fake_module}),
        mock.patch.object(
            html_framework,
            "_imported_framework_files",
            return_value=(init_file.resolve(strict=True),),
        ),
        mock.patch.object(
            html_framework.importlib.metadata,
            "distributions",
            side_effect=fake_distributions,
        ),
        mock.patch.object(
            html_framework, "schema_catalog_root", side_effect=fake_schema_root
        ),
    )


class HtmlFrameworkObservationScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.distribution, self.paths, self.v1_root, self.v2_root = _write_fake_wheel(
            self.base
        )

    def _enter_wheel_patches(self):
        patches = _patch_fake_wheel(
            self.distribution, self.paths["init"], self.v1_root, self.v2_root
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_scope_captures_distribution_once_and_revalidates_without_re_observing(
        self,
    ):
        self._enter_wheel_patches()
        with mock.patch.object(
            html_framework,
            "observe_installed_framework_distribution",
            wraps=html_framework.observe_installed_framework_distribution,
        ) as dist_observer:
            with html_framework_observation_scope():
                first = observe_html_framework()
                second = observe_html_framework()
                third = observe_html_framework()
            self.assertIsInstance(first, HtmlFrameworkObservation)
            self.assertEqual(first, second)
            self.assertEqual(first, third)
            self.assertEqual(dist_observer.call_count, 1)

            # Outside scope, independent calls remain completely fresh.
            fourth = observe_html_framework()
            fifth = observe_html_framework()
            self.assertEqual(fourth, first)
            self.assertEqual(fifth, first)
            self.assertEqual(dist_observer.call_count, 3)

    def test_nested_framework_scopes_do_not_inherit_parent_state(self):
        self._enter_wheel_patches()
        with mock.patch.object(
            html_framework,
            "observe_installed_framework_distribution",
            wraps=html_framework.observe_installed_framework_distribution,
        ) as dist_observer:
            with html_framework_observation_scope():
                observe_html_framework()
                with html_framework_observation_scope():
                    observe_html_framework()
                observe_html_framework()
            self.assertEqual(dist_observer.call_count, 2)

    def test_same_size_same_mtime_wheel_mutation_fails_closed_on_reuse_and_exit(self):
        self._enter_wheel_patches()
        schema_path = self.paths["v2_schema"]
        original = schema_path.read_bytes()
        stat_before = schema_path.stat()
        with html_framework_observation_scope():
            first = observe_html_framework()
            self.assertIsInstance(first, HtmlFrameworkObservation)
            schema_path.write_bytes(original.replace(b"alpha", b"beta!", 1))
            os.utime(schema_path, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns))
            second = observe_html_framework()
            self.assertIsInstance(second, HtmlRenderRefusal)
            self.assertEqual(second.code, "render.surface_unavailable")

        schema_path.write_bytes(original)
        extra_path = self.paths["extra"]
        extra_original = extra_path.read_bytes()
        extra_stat = extra_path.stat()
        with self.assertRaises(ValueError):
            with html_framework_observation_scope():
                first = observe_html_framework()
                self.assertIsInstance(first, HtmlFrameworkObservation)
                # Mutate unimported wheel member with identical size & mtime.
                extra_path.write_bytes(extra_original.replace(b"alpha", b"beta!", 1))
                os.utime(
                    extra_path, ns=(extra_stat.st_atime_ns, extra_stat.st_mtime_ns)
                )

    def test_direct_url_editable_addition_or_schema_deletion_fails_closed(self):
        self._enter_wheel_patches()
        with html_framework_observation_scope():
            self.assertIsInstance(observe_html_framework(), HtmlFrameworkObservation)
            self.paths["direct_url"].write_text(
                json.dumps({"url": "file:///tmp", "dir_info": {"editable": True}}),
                encoding="utf-8",
            )
            refused = observe_html_framework()
            self.assertIsInstance(refused, HtmlRenderRefusal)
        self.paths["direct_url"].unlink()

        v1_schema = self.paths["v1_schema"]
        saved = v1_schema.read_bytes()
        with html_framework_observation_scope():
            self.assertIsInstance(observe_html_framework(), HtmlFrameworkObservation)
            v1_schema.unlink()
            refused = observe_html_framework()
            self.assertIsInstance(refused, HtmlRenderRefusal)
        v1_schema.write_bytes(saved)

    @unittest.skipIf(
        os.name == "nt", "POSIX symlink; native Windows reparse checks are separate"
    )
    def test_symlink_redirected_wheel_member_fails_closed(self):
        self._enter_wheel_patches()
        target = self.paths["v2_schema"]
        backup = self.base / "v2_schema.backup"
        with html_framework_observation_scope():
            self.assertIsInstance(observe_html_framework(), HtmlFrameworkObservation)
            target.rename(backup)
            try:
                target.symlink_to(backup)
                refused = observe_html_framework()
                self.assertIsInstance(refused, HtmlRenderRefusal)
            finally:
                target.unlink(missing_ok=True)
                backup.rename(target)

    def test_bound_framework_observation_rejects_direct_construction_and_pickle(self):
        self._enter_wheel_patches()
        with self.assertRaises(TypeError):
            BoundHtmlFrameworkObservation()
        captured = BoundHtmlFrameworkObservation.capture()
        with self.assertRaises(TypeError):
            pickle.dumps(captured)


class HtmlVerifyCostTests(unittest.TestCase):
    def setUp(self) -> None:
        fixture = lock_fixtures.CurrentComponentLockTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root = fixture.root
        self.component = fixture.component

        # Ensure skills, workflows, and routing directories exist on the fixture.
        skill = self.root / "skills/agent/SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(
            "---\nname: example-agent\ndescription: Nested test skill.\n---\n",
            encoding="utf-8",
        )
        workflow = self.root / "workflows/production/staging/dev/workflow.md"
        workflow.parent.mkdir(parents=True, exist_ok=True)
        workflow.write_bytes(
            (ROOT / "workflows/production/staging/dev/workflow.md").read_bytes()
        )
        routing = self.root / "routing/production/staging/dev/routing.json"
        routing.parent.mkdir(parents=True, exist_ok=True)
        routing.write_bytes(
            (ROOT / "routing/production/staging/dev/routing.json").read_bytes()
        )
        manifest = self.root / "literate.project.json"
        definition = json.loads(manifest.read_text(encoding="utf-8"))
        self.project_id = definition["project_id"]
        definition["skill_roots"] = ["skills"]
        definition["workflow_roots"] = ["workflows"]
        definition["routing_roots"] = ["routing"]
        manifest.write_text(json.dumps(definition), encoding="utf-8")

        self.req_graph_a = HtmlRenderRequest(
            "authority-graph",
            HtmlView("dag", "1.0.0", "project", self.project_id),
            "graph-a.html",
            "off",
            "pinned-cdn",
        )
        self.req_graph_b = HtmlRenderRequest(
            "authority-graph",
            HtmlView("dag", "1.0.0", "project", self.project_id),
            "graph-b.html",
            "off",
            "pinned-cdn",
        )
        self.req_workflow = HtmlRenderRequest(
            "workflow-routing",
            HtmlView("catalog", "1.0.0", "project", self.project_id),
            "workflow.html",
            "off",
            "inline-only",
        )
        self.framework = HtmlFrameworkObservation(DISTRIBUTION, "1.1.0")
        for item in (self.req_graph_a, self.req_graph_b, self.req_workflow):
            self._render(item)

    def _render(self, item: HtmlRenderRequest) -> HtmlEmission:
        emitted = emit_html(
            self.root,
            item,
            framework_distribution_identity=self.framework.framework_distribution_identity,
            schema_catalog_release=self.framework.schema_catalog_release,
            generated_at=STAMP,
        )
        self.assertIsInstance(emitted, HtmlEmission)
        (self.root / item.output_path).write_bytes(emitted.content)
        return emitted

    def test_scoped_single_and_batch_verification_cuts_repeated_loads(self):
        with (
            mock.patch.object(
                html_staleness, "observe_html_framework", return_value=self.framework
            ) as fw_mock,
            mock.patch.object(
                catalog,
                "_load_legacy_flavor_entries",
                wraps=catalog._load_legacy_flavor_entries,
            ) as flavor_load,
            mock.patch.object(
                html_surfaces,
                "project_authority_graph",
                wraps=html_surfaces.project_authority_graph,
            ) as graph_build,
            mock.patch.object(
                html_emitter,
                "_load_html_inputs",
                wraps=html_emitter._load_html_inputs,
            ) as load_inputs,
        ):
            # Single artifact inside scope: 1 framework, 1 flavor load,
            # 1 authority-graph build, and 1 surface inputs load.
            with html_verification_observation_scope():
                report = verify_html_artifact(self.root, self.req_graph_a)
            self.assertIsInstance(report, HtmlStalenessReport)
            self.assertEqual(report.status, "current")
            self.assertEqual(fw_mock.call_count, 1)
            self.assertEqual(flavor_load.call_count, 1)
            self.assertEqual(graph_build.call_count, 1)
            self.assertEqual(load_inputs.call_count, 1)

            fw_mock.reset_mock()
            flavor_load.reset_mock()
            graph_build.reset_mock()
            load_inputs.reset_mock()

            # Multi-artifact batch (2 authority-graph + 1 workflow-routing):
            # 1 framework, 1 flavor load, 1 authority-graph build, 2 input loads.
            reports = verify_html_artifacts(
                self.root, (self.req_graph_a, self.req_graph_b, self.req_workflow)
            )
            self.assertEqual(len(reports), 3)
            self.assertTrue(
                all(
                    isinstance(r, HtmlStalenessReport) and r.status == "current"
                    for r in reports
                )
            )
            self.assertEqual(fw_mock.call_count, 1)
            self.assertEqual(flavor_load.call_count, 1)
            self.assertEqual(graph_build.call_count, 1)
            self.assertEqual(load_inputs.call_count, 2)

    def test_standalone_verify_artifact_with_real_wheel_calls_distribution_once(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        distribution, paths, v1_root, v2_root = _write_fake_wheel(base)
        patches = _patch_fake_wheel(distribution, paths["init"], v1_root, v2_root)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        real_fw = observe_html_framework()
        self.assertIsInstance(real_fw, HtmlFrameworkObservation)
        assert isinstance(real_fw, HtmlFrameworkObservation)
        self.framework = real_fw
        self._render(self.req_graph_a)

        with (
            mock.patch.object(
                html_framework,
                "observe_installed_framework_distribution",
                wraps=html_framework.observe_installed_framework_distribution,
            ) as dist_observer,
            mock.patch.object(
                catalog,
                "_load_legacy_flavor_entries",
                wraps=catalog._load_legacy_flavor_entries,
            ) as flavor_load,
        ):
            report = verify_html_artifact(self.root, self.req_graph_a)
            self.assertIsInstance(report, HtmlStalenessReport)
            self.assertEqual(report.status, "current")
            self.assertEqual(dist_observer.call_count, 1)
            self.assertEqual(flavor_load.call_count, 1)

    def test_same_size_same_mtime_input_mutation_mid_pass_fails_closed(self):
        skill = self.root / "skills/agent/SKILL.md"
        original = skill.read_bytes()
        info = skill.stat()
        real_emit = html_staleness._emit_inputs

        def mutate_skill(*args, **kwargs):
            emitted = real_emit(*args, **kwargs)
            skill.write_bytes(original.replace(b"Nested", b"Altrd!", 1))
            os.utime(skill, ns=(info.st_atime_ns, info.st_mtime_ns))
            return emitted

        with (
            mock.patch.object(
                html_staleness, "observe_html_framework", return_value=self.framework
            ),
            mock.patch.object(html_staleness, "_emit_inputs", side_effect=mutate_skill),
        ):
            with self.assertRaises(ValueError):
                with html_verification_observation_scope():
                    result = verify_html_artifact(self.root, self.req_graph_a)
                    self.assertIsInstance(result, HtmlRenderRefusal)
                    self.assertEqual(result.code, "render.surface_unavailable")

        skill.write_bytes(original)
        # Same-size same-mtime mutation on Flavor manifest also fails closed in-scope
        # and standalone.
        flavor = self.root / "flavors/os-macos/flavor.md"
        flavor_original = flavor.read_bytes()
        flavor_stat = flavor.stat()

        def mutate_flavor(*args, **kwargs):
            emitted = real_emit(*args, **kwargs)
            flavor.write_bytes(flavor_original.replace(b"macOS", b"macOs", 1))
            os.utime(flavor, ns=(flavor_stat.st_atime_ns, flavor_stat.st_mtime_ns))
            return emitted

        with (
            mock.patch.object(
                html_staleness, "observe_html_framework", return_value=self.framework
            ),
            mock.patch.object(
                html_staleness, "_emit_inputs", side_effect=mutate_flavor
            ),
        ):
            with self.assertRaises(ValueError):
                with html_verification_observation_scope():
                    result = verify_html_artifact(self.root, self.req_graph_a)
                    self.assertIsInstance(result, HtmlRenderRefusal)
                    self.assertEqual(result.code, "render.surface_unavailable")
            flavor.write_bytes(flavor_original)
            os.utime(flavor, ns=(flavor_stat.st_atime_ns, flavor_stat.st_mtime_ns))
            standalone = verify_html_artifact(self.root, self.req_graph_a)
            self.assertIsInstance(standalone, HtmlRenderRefusal)
            self.assertEqual(standalone.code, "render.surface_unavailable")
        flavor.write_bytes(flavor_original)

    def test_atomic_file_replacement_deletion_and_addition_fail_closed(self):
        skill = self.root / "skills/agent/SKILL.md"
        original = skill.read_bytes()

        with mock.patch.object(
            html_staleness, "observe_html_framework", return_value=self.framework
        ):
            # 1. Atomic file replacement (identical bytes, new inode) between artifacts.
            with self.assertRaises(ValueError):
                with html_verification_observation_scope():
                    first = verify_html_artifact(self.root, self.req_graph_a)
                    self.assertIsInstance(first, HtmlStalenessReport)
                    self.assertEqual(first.status, "current")
                    replacement = skill.with_suffix(".replacement")
                    replacement.write_bytes(original)
                    os.replace(replacement, skill)
                    second = verify_html_artifact(self.root, self.req_graph_b)
                    self.assertIsInstance(second, HtmlRenderRefusal)

            # 2. Deleting a bound input between artifacts fails closed.
            with self.assertRaises(ValueError):
                with html_verification_observation_scope():
                    first = verify_html_artifact(self.root, self.req_graph_a)
                    self.assertIsInstance(first, HtmlStalenessReport)
                    skill.unlink()
                    second = verify_html_artifact(self.root, self.req_graph_b)
                    self.assertIsInstance(second, HtmlRenderRefusal)
            skill.write_bytes(original)

            # 3. Adding a new skill file mid-pass fails closed.
            extra_skill = self.root / "skills/extra/SKILL.md"
            extra_skill.parent.mkdir(parents=True, exist_ok=True)
            try:
                with self.assertRaises(ValueError):
                    with html_verification_observation_scope():
                        first = verify_html_artifact(self.root, self.req_graph_a)
                        self.assertIsInstance(first, HtmlStalenessReport)
                        extra_skill.write_text(
                            "---\nname: extra\ndescription: Added mid-pass.\n---\n",
                            encoding="utf-8",
                        )
                        second = verify_html_artifact(self.root, self.req_graph_b)
                        self.assertIsInstance(second, HtmlRenderRefusal)
            finally:
                shutil.rmtree(extra_skill.parent, ignore_errors=True)

            # 4. Creating a previously absent optional metadata file fails closed.
            imports_file = self.root / ".literate/catalog-imports.json"
            try:
                with self.assertRaises(ValueError):
                    with html_verification_observation_scope():
                        first = verify_html_artifact(self.root, self.req_graph_a)
                        self.assertIsInstance(first, HtmlStalenessReport)
                        imports_file.write_text('{"imports": []}\n', encoding="utf-8")
                        second = verify_html_artifact(self.root, self.req_graph_b)
                        self.assertIsInstance(second, HtmlRenderRefusal)
            finally:
                imports_file.unlink(missing_ok=True)

    @unittest.skipIf(
        os.name == "nt", "POSIX symlink; native Windows reparse checks are separate"
    )
    def test_symlink_redirection_of_input_or_output_mid_pass_fails_closed(self):
        skill = self.root / "skills/agent/SKILL.md"
        backup = self.root / "skill.backup"
        with mock.patch.object(
            html_staleness, "observe_html_framework", return_value=self.framework
        ):
            with self.assertRaises(ValueError):
                with html_verification_observation_scope():
                    first = verify_html_artifact(self.root, self.req_graph_a)
                    self.assertIsInstance(first, HtmlStalenessReport)
                    skill.rename(backup)
                    try:
                        skill.symlink_to(backup)
                        second = verify_html_artifact(self.root, self.req_graph_b)
                        self.assertIsInstance(second, HtmlRenderRefusal)
                    finally:
                        skill.unlink(missing_ok=True)
                        backup.rename(skill)

            # Redirecting verified output #1 via symlink before scope exit fails closed.
            output_a = self.root / self.req_graph_a.output_path
            out_backup = self.root / "graph-a.backup"
            with self.assertRaises(ValueError):
                with html_verification_observation_scope():
                    first = verify_html_artifact(self.root, self.req_graph_a)
                    self.assertIsInstance(first, HtmlStalenessReport)
                    output_a.rename(out_backup)
                    try:
                        output_a.symlink_to(out_backup)
                    except Exception:
                        out_backup.rename(output_a)
                        raise
            output_a.unlink(missing_ok=True)
            out_backup.rename(output_a)

    def test_batch_verify_html_artifacts_fails_closed_if_earlier_output_drifts(self):
        output_a = self.root / self.req_graph_a.output_path
        original_a = output_a.read_bytes()
        real_read = html_staleness.read_output
        calls = 0

        def tamper_a_during_b(target: Path):
            nonlocal calls
            calls += 1
            snapshot = real_read(target)
            if target.name == self.req_graph_b.output_path and calls == 3:
                output_a.write_bytes(b"tampered after check")
            return snapshot

        with (
            mock.patch.object(
                html_staleness, "observe_html_framework", return_value=self.framework
            ),
            mock.patch.object(
                html_staleness, "read_output", side_effect=tamper_a_during_b
            ),
        ):
            results = verify_html_artifacts(
                self.root, (self.req_graph_a, self.req_graph_b)
            )
        self.assertEqual(len(results), 2)
        self.assertTrue(
            all(
                isinstance(item, HtmlRenderRefusal)
                and item.code == "render.surface_unavailable"
                for item in results
            )
        )
        output_a.write_bytes(original_a)

    def test_independent_calls_outside_scope_have_zero_cross_call_leakage(self):
        skill = self.root / "skills/agent/SKILL.md"
        original = skill.read_bytes()
        with mock.patch.object(
            html_staleness, "observe_html_framework", return_value=self.framework
        ):
            with html_verification_observation_scope():
                first = verify_html_artifact(self.root, self.req_graph_a)
            self.assertIsInstance(first, HtmlStalenessReport)
            self.assertEqual(first.status, "current")

            # Mutate after scope exit -> next call must report stale.
            skill.write_bytes(original + b"\nPost-scope authored change.\n")
            unscoped = verify_html_artifact(self.root, self.req_graph_a)
            self.assertIsInstance(unscoped, HtmlStalenessReport)
            self.assertEqual(unscoped.status, "stale")
            self.assertEqual(unscoped.stale_source_labels, ("authority-graph",))

            with html_verification_observation_scope():
                scoped_after = verify_html_artifact(self.root, self.req_graph_a)
            self.assertIsInstance(scoped_after, HtmlStalenessReport)
            self.assertEqual(scoped_after.status, "stale")

    def test_nested_verification_scopes_and_threads_remain_isolated(self):
        with (
            mock.patch.object(
                html_staleness, "observe_html_framework", return_value=self.framework
            ) as fw_mock,
            mock.patch.object(
                html_surfaces,
                "project_authority_graph",
                wraps=html_surfaces.project_authority_graph,
            ) as graph_build,
        ):
            with html_verification_observation_scope():
                verify_html_artifact(self.root, self.req_graph_a)
                with html_verification_observation_scope():
                    verify_html_artifact(self.root, self.req_graph_a)
                verify_html_artifact(self.root, self.req_graph_b)
            self.assertEqual(fw_mock.call_count, 2)
            self.assertEqual(graph_build.call_count, 2)

        # Thread-local ContextVar isolation: concurrent threads stay independent.
        barrier = threading.Barrier(2)
        results: list[HtmlStalenessReport | HtmlRenderRefusal] = []
        errors: list[BaseException] = []

        def worker(req: HtmlRenderRequest) -> None:
            try:
                with html_verification_observation_scope():
                    barrier.wait(timeout=10)
                    results.append(verify_html_artifact(self.root, req))
                    barrier.wait(timeout=10)
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(
            html_staleness, "observe_html_framework", return_value=self.framework
        ) as fw_mock:
            t1 = threading.Thread(target=worker, args=(self.req_graph_a,))
            t2 = threading.Thread(target=worker, args=(self.req_graph_b,))
            t1.start()
            t2.start()
            t1.join(timeout=30)
            t2.join(timeout=30)
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 2)
            self.assertTrue(
                all(
                    isinstance(item, HtmlStalenessReport) and item.status == "current"
                    for item in results
                )
            )
            self.assertEqual(fw_mock.call_count, 2)

    def test_bound_inputs_observation_rejects_direct_construction_and_pickle(self):
        with self.assertRaises(TypeError):
            _BoundHtmlInputsObservation()
        with mock.patch.object(
            html_staleness, "observe_html_framework", return_value=self.framework
        ):
            with html_verification_observation_scope():
                verify_html_artifact(self.root, self.req_graph_a)
                scope = html_staleness._VERIFICATION_SCOPE.get()
                assert scope is not None
                bound = next(iter(scope.inputs.values()))
                with self.assertRaises(TypeError):
                    pickle.dumps(bound)


if __name__ == "__main__":
    unittest.main()
