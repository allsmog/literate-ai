"""End-to-end ADR 0052 multi-unit planning, refusals, and CLI front doors."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jsonschema import Draft202012Validator

from literate_ai.adapters.freebsd_composed_tree_packaging import (
    inspect_freebsd_composed_package_set,
)
from literate_ai.adapters.freebsd_packaging import FreeBsdPkgToolBinding
from literate_ai.adapters.native_tar_archives import NativeTarToolBinding
from literate_ai.adapters.native_tree_shards import prepare_native_tree
from literate_ai.adapters.retained_project_acceptance import ACCEPTANCE_POLICY_PATH
from literate_ai.adapters.retained_project_inputs import (
    discover_retained_project_inputs,
)
from literate_ai.adapters.retained_project_planning import RetainedProjectPlanningResult
from literate_ai.adapters.retained_project_receipt import admit_retained_project
from literate_ai.adapters.retained_project_unit_packages import (
    RetainedProjectUnitPackages,
)
from literate_ai.adapters.retained_unit_link import link_retained_unit_packages
from literate_ai.adapters.retained_unit_results import retain_retained_unit_results
from literate_ai.adapters.retained_unit_tool_observations import (
    retained_unit_tool_observations,
)
from literate_ai.adapters.standard_lifecycle_binding import (
    load_current_standard_lifecycle_policy,
)
from literate_ai.application.packaging import PackagingError
from literate_ai.cli import main as cli_main
from literate_ai.contracts import (
    ContentIdentity,
    ContentReference,
    StandardProjectLifecycleDriver,
    canonical_identity,
    canonical_json_bytes,
)
from literate_ai.contracts.native_sdk_trees import NativeSdkAlias
from literate_ai.contracts.native_sdks import NativeSdkFile
from literate_ai.contracts.projects import ProjectDefinition
from literate_ai.contracts.retained_project import (
    RetainedProjectLimits,
    RetainedProjectTreePolicy,
)
from literate_ai.contracts.retained_project_acceptance import (
    RetainedProjectAcceptancePolicy,
)
from literate_ai.contracts.retained_project_sbom import (
    project_retained_project_managed_graph,
)
from literate_ai.contracts.retained_unit_policy import RetainedUnitPackagePolicy
from literate_ai.contracts.retained_unit_requests import (
    RetainedUnitDependencyRequest,
    RetainedUnitPackageRequest,
)
from literate_ai.storage.cas import FileSystemCAS
from tests.critical import test_retained_project_completion as completed
from tests.critical import test_retained_project_execution as commands
from tests.critical.test_retained_project_package import package_lock
from tests.critical.test_retained_unit_schemas_and_contracts import (
    _load_schema_registry,
)
from tests.support.fixtures_retained_unit_archives import (
    archive_assertion,
    composed_fixture,
)


def _invoke_cli(*argv: str) -> tuple[int, dict]:
    stdout, stderr = io.StringIO(), io.StringIO()
    status = cli_main(list(argv), stdout=stdout, stderr=stderr)
    raw = stdout.getvalue().strip()
    doc = json.loads(raw) if raw else {"stderr": stderr.getvalue()}
    return status, doc


@unittest.skipIf(
    os.name == "nt" or shutil.which("cc") is None,
    "POSIX C fixture runner required",
)
class RetainedUnitFrontDoorE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        commands.RetainedProjectExecutionTests.setUpClass()
        cls.addClassCleanup(commands.RetainedProjectExecutionTests.doClassCleanups)
        cls.registry, cls.schemas = _load_schema_registry()
        cls._portable_runner_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._portable_runner_dir.cleanup)
        runner_root = Path(cls._portable_runner_dir.name)
        src = runner_root / "portable_runner.c"
        src.write_text(
            "#include <stdio.h>\n"
            "#include <stdlib.h>\n"
            "#include <string.h>\n"
            "#include <sys/stat.h>\n"
            "#include <unistd.h>\n"
            "int main(int n, char **v) {\n"
            "  if (n < 2) return 2;\n"
            '  if (!strcmp(v[1], "export-tree") && n == 3) {\n'
            '    FILE *out = fopen(v[2], "wb"); if (!out) return 10;\n'
            '    fputs("#!/bin/sh\\nexec /bin/cat\\n", out);\n'
            "    if (fclose(out) || chmod(v[2], 0755)) return 11;\n"
            "    char *dir = strdup(v[2]); char *slash = strrchr(dir, '/');\n"
            "    if (!slash) return 12; *slash = 0;\n"
            "    char buf[4096];\n"
            '    snprintf(buf, sizeof(buf), "%s/empty", dir);\n'
            "    if (mkdir(buf, 0755)) return 13;\n"
            '    snprintf(buf, sizeof(buf), "%s/z-hardlink", dir);\n'
            "    if (link(v[2], buf)) return 14;\n"
            '    snprintf(buf, sizeof(buf), "%s/z-link", dir);\n'
            '    if (symlink("app.bin", buf)) return 15;\n'
            '    snprintf(buf, sizeof(buf), "%s/z-directory", dir);\n'
            '    if (symlink("empty", buf)) return 16;\n'
            "    free(dir); return 0;\n"
            "  }\n"
            '  if (!strcmp(v[1], "report") && n == 4) {\n'
            '    FILE *f = fopen(v[2], "wb"); if (!f) return 5;\n'
            "    fputs(v[3], f); return fclose(f) ? 6 : 0;\n"
            "  }\n"
            '  if (!strcmp(v[1], "check") && n == 3) {\n'
            '    FILE *f = fopen(v[2], "rb"); if (!f) return 3;\n'
            "    int c = fgetc(f); fclose(f); return c == EOF ? 4 : 0;\n"
            "  }\n"
            "  if (n >= 3) {\n"
            '    FILE *f = fopen(v[2], "wb"); if (!f) return 5;\n'
            "    fputs(v[1], f); return fclose(f) ? 6 : 0;\n"
            "  }\n"
            "  return 9;\n"
            "}\n",
            encoding="utf-8",
        )
        cls.portable_runner_binary = runner_root / "portable_runner"
        subprocess.run(
            (
                commands.RetainedProjectExecutionTests.compiler,
                str(src),
                "-o",
                str(cls.portable_runner_binary),
            ),
            capture_output=True,
            check=True,
            timeout=30,
        )

    def _assert_schema_valid(self, schema_id: str, instance: dict) -> None:
        validator = Draft202012Validator(
            self.schemas[schema_id], registry=self.registry
        )
        errors = list(validator.iter_errors(instance))
        self.assertEqual(
            errors,
            [],
            f"{schema_id} failed: {[e.message for e in errors[:5]]}",
        )

    def _build_multi_unit_admission(
        self,
        unit_requests: tuple[tuple[str, RetainedUnitPackageRequest], ...],
        *,
        tree_outputs: bool = True,
        portable_two_unit_payload: bool = False,
        licenses: dict[str, bytes] | None = None,
        license_modes: dict[str, int] | None = None,
        symlink_license: str | None = None,
    ):
        comp = completed.RetainedProjectCompletionTests()
        comp.setUp()
        self.addCleanup(comp.doCleanups)
        f = comp.fixture
        specification = b"# Retained package\nPreserve original bytes and behavior.\n"
        (f.source / "specs").mkdir()
        (f.source / "specs/retained-package.md").write_bytes(specification)

        license_files = (
            licenses
            if licenses is not None
            else {
                "specs/LICENSE-CORE": b"Core SPDX-License-Identifier: BSD-2-Clause\n",
                "specs/LICENSE-ALIASES": b"Aliases SPDX-License-Identifier: MIT\n",
            }
        )
        for rel, body in license_files.items():
            path = f.source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            if license_modes and rel in license_modes:
                path.chmod(license_modes[rel])
        if symlink_license is not None:
            link_path = f.source / symlink_license
            link_path.parent.mkdir(parents=True, exist_ok=True)
            (link_path.parent / "LICENSE-TARGET").write_bytes(b"BSD-2-Clause\n")
            link_path.symlink_to("LICENSE-TARGET")

        extra_specs = []
        for rel, req in unit_requests:
            content = canonical_json_bytes(req.to_dict())
            req_path = f.source / rel
            req_path.parent.mkdir(parents=True, exist_ok=True)
            req_path.write_bytes(content)
            extra_specs.append(
                ContentReference(
                    "specification",
                    rel,
                    ContentIdentity.parse_uri(
                        "sha256:" + hashlib.sha256(content).hexdigest()
                    ),
                )
            )

        lock = package_lock(
            specification,
            provider="pkg",
            extra_specifications=tuple(extra_specs),
        )
        comp.locks = (lock,)
        roles = {
            "src": "source",
            "tools": "toolchain",
            "test-policy.json": "test-policy",
            "specs": "specification",
        }
        exec_paths = [f.runner_path]
        if license_modes:
            for rel, mode in license_modes.items():
                if mode == 0o755:
                    exec_paths.append(rel)
        if portable_two_unit_payload:
            # Real compiled ELF toolchain binary that exports a portable POSIX
            # executable script (non-ELF) + links + empty directory so full
            # FreeBSD .pkg archive verification passes end-to-end on Linux.
            runner_file = f.source / f.runner_path
            shutil.copyfile(self.portable_runner_binary, runner_file)
            runner_file.chmod(0o755)
            runner_script = runner_file.read_bytes()

        f.manifest = discover_retained_project_inputs(
            f.source,
            roles,
            f.manifest.limits,
            executable_paths=tuple(sorted(exec_paths)),
            allow_internal_symlinks=symlink_license is not None,
            tree_policy=RetainedProjectTreePolicy(),
        )
        acc_path = f.source / ACCEPTANCE_POLICY_PATH
        acc_policy = RetainedProjectAcceptancePolicy.from_dict(
            json.loads(acc_path.read_bytes())
        )
        acc_policy = replace(acc_policy, component_locks=(lock.identity,))
        acc_bytes = canonical_json_bytes(acc_policy.to_dict())
        acc_path.write_bytes(acc_bytes)

        tools = f.plan.profile.tools
        if portable_two_unit_payload:
            runner_id = ContentIdentity.parse_uri(
                "sha256:" + hashlib.sha256(runner_script).hexdigest()
            )
            tools = tuple(
                (name, path, runner_id if path == f.runner_path else ident)
                for name, path, ident in tools
            )
        profile = replace(
            f.plan.profile,
            tools=tools,
            toolchain_identity=f.manifest.role_identity({"sdk", "toolchain"}),
            dependency_identity=f.manifest.role_identity({"dependency"}),
            acceptance_policy_identity=ContentIdentity.parse_uri(
                "sha256:" + hashlib.sha256(acc_bytes).hexdigest()
            ),
        )
        actions = list(profile.actions)
        if tree_outputs or portable_two_unit_payload:
            actions[0] = replace(
                actions[0],
                argv=("export-tree", "{output_root}/app.bin"),
                outputs=("app.bin", "empty", "z-directory", "z-hardlink", "z-link"),
            )
            profile = replace(
                profile,
                actions=tuple(actions),
                package_inventory=(
                    "app.bin",
                    "docs.txt",
                    "empty",
                    "z-directory",
                    "z-hardlink",
                    "z-link",
                ),
            )
        f.plan = replace(
            f.plan,
            profile=profile,
            component_locks=(lock.identity,),
            manifest_identity=f.manifest.identity,
        )
        f.current = f.plan
        comp.graph = project_retained_project_managed_graph(
            f.plan, comp.locks, version="1.0.0"
        )
        workspace, _ = comp.finish()
        store = FileSystemCAS(f.base / "package-cas")
        admission = admit_retained_project(workspace, store)
        return f, comp, lock, store, admission

    def _policy_and_tools(self, base: Path):
        policy = RetainedUnitPackagePolicy(
            limits=RetainedProjectLimits(500, 64 * 1024**2, 128 * 1024**2),
            per_unit_limits=RetainedProjectLimits(500, 64 * 1024**2, 128 * 1024**2),
            max_units=10,
            max_dependencies=100,
            max_metadata_bytes=1024**2,
            max_staging_bytes=256 * 1024**2,
            max_transport_bytes=256 * 1024**2,
            max_archive_bytes=64 * 1024**2,
            max_total_archive_bytes=128 * 1024**2,
            max_descriptor_bytes=4096,
            max_descriptor_total_bytes=65536,
            max_index_bytes=4096,
            max_metadata_memory_bytes=1024**2,
            max_closure_steps=1000,
            max_closure_memory_bytes=1024**2,
        )
        pkg_tool = FreeBsdPkgToolBinding(
            base / "unexecuted-pkg",
            "0" * 64,
            "2.8.4",
            "FreeBSD:16:amd64",
            "freebsd:16:x86:64",
        )
        tar_tool = NativeTarToolBinding(
            base / "unexecuted-tar",
            "1" * 64,
            "bsdtar 3.5.3 - libarchive 3.7.4",
        )
        return policy, pkg_tool, tar_tool

    def _prepare_cli_project(self, source: Path, policy, pkg_tool, tar_tool) -> None:
        (source / "unit-policy.json").write_bytes(
            canonical_json_bytes(policy.to_dict())
        )
        (source / "unit-tools.json").write_bytes(
            canonical_json_bytes(retained_unit_tool_observations(pkg_tool, tar_tool))
        )
        repo_project = ProjectDefinition.from_dict(
            json.loads(
                (
                    Path(__file__).resolve().parents[2] / "literate.project.json"
                ).read_text(encoding="utf-8")
            )
        )
        project_def = replace(
            repo_project,
            component_roots=(),
            flavor_roots=(),
            skill_roots=(),
            workflow_roots=(),
            routing_roots=(),
            lifecycle_driver=StandardProjectLifecycleDriver(
                canonical_identity({"fixture": "editable-framework-dist"}),
                load_current_standard_lifecycle_policy().identity,
            ),
            test_receipt=None,
            test_receipt_policy=None,
            default_flavor_selectors=(),
            component_flavor_selectors={},
        )
        (source / "literate.project.json").write_text(
            json.dumps(project_def.to_dict()), encoding="utf-8"
        )

    def test_multi_unit_alias_only_provenance_link_and_cross_target_abi_refusal(
        self,
    ) -> None:
        core_req = RetainedUnitPackageRequest(
            unit_name="core",
            output_prefixes=("app.bin", "docs.txt", "empty"),
            whole_payload=False,
            license_path="specs/LICENSE-CORE",
            package="retained-core",
            version="1.0.0",
            origin="misc/retained-core",
            prefix="/usr/local/retained",
            dependencies=(),
        )
        alias_req = RetainedUnitPackageRequest(
            unit_name="aliases",
            output_prefixes=("z-directory", "z-hardlink", "z-link"),
            whole_payload=False,
            license_path="specs/LICENSE-ALIASES",
            package="retained-aliases",
            version="1.0.0",
            origin="misc/retained-aliases",
            prefix="/usr/local/retained",
            dependencies=(
                RetainedUnitDependencyRequest(
                    "core",
                    "runtime",
                    required_abi="FreeBSD:16:amd64",
                    required_version="1.0.0",
                ),
                RetainedUnitDependencyRequest("core", "tree-link"),
            ),
        )
        f, comp, lock, store, admission = self._build_multi_unit_admission(
            (
                ("specs/core.package-unit.json", core_req),
                ("specs/aliases.package-unit.json", alias_req),
            )
        )
        policy, pkg_tool, tar_tool = self._policy_and_tools(f.base)

        owner = RetainedProjectUnitPackages(
            admission,
            pkg_tool=pkg_tool,
            tar_tool=tar_tool,
            **policy.owner_arguments(),
        )
        projection = owner.projection
        self.assertEqual(projection.graph.index.unit_count, 2)
        defs = {d.unit_name: d for d in projection.graph.partition.definitions}
        self.assertEqual(set(defs), {"core", "aliases"})

        # Alias-only unit retains full provenance + its own authoritative license,
        # and does NOT copy core's physical file bytes.
        alias_def = defs["aliases"]
        core_def = defs["core"]
        self.assertEqual(alias_def.receipt_identity, admission.receipt.identity)
        self.assertEqual(alias_def.component_lock_identity, lock.identity)
        self.assertNotEqual(alias_def.license_identity, core_def.license_identity)
        alias_members = {
            m.path: m for m in projection.composition.members_for(alias_def.identity)
        }
        self.assertEqual(set(alias_members), {"z-directory", "z-hardlink", "z-link"})
        self.assertEqual(alias_members["z-hardlink"].kind, "hardlink")
        self.assertEqual(alias_members["z-link"].kind, "symlink")
        self.assertEqual(alias_members["z-directory"].kind, "symlink")

        # Planning evidence and LINK proof validate against schemas/v2/.
        evidence_ref = owner.retain_planning_evidence()
        self._assert_schema_valid(
            "literate-ai/retained-unit-package-planning-evidence@1",
            store.get_manifest(evidence_ref),
        )
        handoff = link_retained_unit_packages(owner)
        handoff.require_current(owner)
        link_doc = store.get_manifest(handoff.reference)
        self._assert_schema_valid("literate-ai/retained-unit-link-proof@1", link_doc)
        self.assertEqual(link_doc["unit_count"], 2)
        self.assertEqual(link_doc["dependency_count"], 2)
        self.assertTrue(link_doc["link_complete"])
        self.assertFalse(link_doc["release_authorized"])

        res_core = archive_assertion(projection, core_def.identity, store)
        res_aliases = archive_assertion(projection, alias_def.identity, store)
        ordered_results = tuple(
            sorted((res_core, res_aliases), key=lambda r: r.definition_identity.uri)
        )
        set_result_ref = retain_retained_unit_results(
            projection, ordered_results, store, **owner.tree_policy
        )
        self._prepare_cli_project(f.source, policy, pkg_tool, tar_tool)

        planning_result = RetainedProjectPlanningResult(
            plan=f.plan, managed_sbom_graph=comp.graph
        )
        fake_binding = SimpleNamespace(
            require_unchanged=lambda: None,
            trust_binding=SimpleNamespace(to_dict=lambda: {"fixture": True}),
        )
        cas_before_plan = set(store.iter_refs())
        common_args = [
            "--project",
            str(f.source),
            "--retained-project",
            "unused-manifest.json",
            "--retained-project-profile",
            "unused-profile.json",
            "--custody-root",
            str(store.root),
            "--receipt",
            admission.receipt.identity.uri,
            "--planning-evidence",
            evidence_ref.identity,
            "--policy",
            "unit-policy.json",
            "--tools",
            "unit-tools.json",
        ]
        with (
            patch(
                "literate_ai.cli.rebuild._resolve_standard_binding",
                return_value=fake_binding,
            ),
            patch(
                "literate_ai.cli.retained_unit_package.current_retained_project_authority",
                side_effect=lambda *a, **kw: (
                    lambda: (f.manifest, None, planning_result)
                ),
            ),
            patch(
                "literate_ai.cli.retained_unit_package.current_project_component_locks",
                return_value=comp.locks,
            ),
            patch(
                "literate_ai.cli.retained_unit_package.bind_retained_unit_specifications",
                return_value=None,
            ),
        ):
            # Read-only `litai package retained-units plan --unit aliases`
            status, plan_out = _invoke_cli(
                "--json",
                "package",
                "retained-units",
                "plan",
                *common_args,
                "--unit",
                "aliases",
            )
            self.assertEqual(status, 0, plan_out)
            plan_res = plan_out["result"]
            self._assert_schema_valid(
                "literate-ai/retained-unit-package-inspection@1", plan_res
            )
            self.assertEqual(plan_res["operation"], "plan")
            self.assertIs(plan_res["admitted"], False)
            self.assertIs(plan_res["native_verified"], False)
            self.assertIs(plan_res["release_authorized"], False)
            self.assertEqual(
                plan_res["unit_plan"]["definition"]["unit_name"], "aliases"
            )
            self.assertEqual(set(store.iter_refs()), cas_before_plan)

            # Unknown --unit refuses cleanly!
            status, bad_unit = _invoke_cli(
                "--json",
                "package",
                "retained-units",
                "plan",
                *common_args,
                "--unit",
                "does-not-exist",
            )
            self.assertNotEqual(status, 0)
            self.assertIn("selected-unit-name-required", str(bad_unit))

            # Cross-target ELF ABI check: non-FreeBSD host app.bin refuses with
            # FreeBSD ABI error; on native FreeBSD, app.bin is a native FreeBSD
            # ELF whose undeclared libc dependency refuses fail-closed before
            # acceptance, and a genuine foreign-ABI binary separately proves the
            # FreeBSD ABI refusal.
            with tempfile.TemporaryDirectory() as obj_tmp:
                obj_dir = str(Path(obj_tmp).resolve())
                status, abi_out = _invoke_cli(
                    "--json",
                    "package",
                    "retained-units",
                    "inspect",
                    *common_args,
                    "--result",
                    set_result_ref.identity,
                    "--obj-dir",
                    obj_dir,
                )
                self.assertNotEqual(status, 0)
                if sys.platform.startswith("freebsd"):
                    self.assertIn("undeclared shared-library inventory", str(abi_out))
                else:
                    self.assertIn("FreeBSD ABI", str(abi_out))

        # Always prove foreign-ABI binary refusal even when running on native FreeBSD.
        from literate_ai.adapters.freebsd_package_elf import (
            inspect_freebsd_package_elf,
        )

        foreign_macho = b"\xcf\xfa\xed\xfe" + b"\x00" * 60
        with self.assertRaisesRegex(PackagingError, "FreeBSD ABI"):
            inspect_freebsd_package_elf(
                io.BytesIO(foreign_macho), len(foreign_macho), "FreeBSD:16:amd64"
            )

    def test_cli_inspect_happy_path_tamper_overlap_and_composed_link_reopen(
        self,
    ) -> None:
        docs_req = RetainedUnitPackageRequest(
            unit_name="core",
            output_prefixes=("app.bin", "docs.txt", "empty"),
            whole_payload=False,
            license_path="specs/LICENSE-CORE",
            package="retained-core",
            version="1.0.0",
            origin="misc/retained-core",
            prefix="/usr/local/retained",
            dependencies=(),
        )
        empty_req = RetainedUnitPackageRequest(
            unit_name="aliases",
            output_prefixes=("z-directory", "z-hardlink", "z-link"),
            whole_payload=False,
            license_path="specs/LICENSE-ALIASES",
            package="retained-aliases",
            version="1.0.0",
            origin="misc/retained-aliases",
            prefix="/usr/local/retained",
            dependencies=(
                RetainedUnitDependencyRequest(
                    "core",
                    "runtime",
                    required_abi="FreeBSD:16:amd64",
                    required_version="1.0.0",
                ),
                RetainedUnitDependencyRequest("core", "tree-link"),
            ),
        )
        f, comp, _lock, store, admission = self._build_multi_unit_admission(
            (
                ("specs/core.package-unit.json", docs_req),
                ("specs/aliases.package-unit.json", empty_req),
            ),
            portable_two_unit_payload=True,
        )
        policy, pkg_tool, tar_tool = self._policy_and_tools(f.base)
        owner = RetainedProjectUnitPackages(
            admission,
            pkg_tool=pkg_tool,
            tar_tool=tar_tool,
            **policy.owner_arguments(),
        )
        projection = owner.projection
        defs = {d.unit_name: d for d in projection.graph.partition.definitions}
        evidence_ref = owner.retain_planning_evidence()
        link_retained_unit_packages(owner)

        res_docs = archive_assertion(projection, defs["core"].identity, store)
        res_empty = archive_assertion(projection, defs["aliases"].identity, store)
        ordered = tuple(
            sorted((res_docs, res_empty), key=lambda r: r.definition_identity.uri)
        )
        set_result_ref = retain_retained_unit_results(
            projection, ordered, store, **owner.tree_policy
        )
        self._prepare_cli_project(f.source, policy, pkg_tool, tar_tool)

        planning_result = RetainedProjectPlanningResult(
            plan=f.plan, managed_sbom_graph=comp.graph
        )
        fake_binding = SimpleNamespace(
            require_unchanged=lambda: None,
            trust_binding=SimpleNamespace(to_dict=lambda: {"fixture": True}),
        )
        common_args = [
            "--project",
            str(f.source),
            "--retained-project",
            "unused-manifest.json",
            "--retained-project-profile",
            "unused-profile.json",
            "--custody-root",
            str(store.root),
            "--receipt",
            admission.receipt.identity.uri,
            "--planning-evidence",
            evidence_ref.identity,
            "--policy",
            "unit-policy.json",
            "--tools",
            "unit-tools.json",
        ]
        with (
            patch(
                "literate_ai.cli.rebuild._resolve_standard_binding",
                return_value=fake_binding,
            ),
            patch(
                "literate_ai.cli.retained_unit_package.current_retained_project_authority",
                side_effect=lambda *a, **kw: (
                    lambda: (f.manifest, None, planning_result)
                ),
            ),
            patch(
                "literate_ai.cli.retained_unit_package.current_project_component_locks",
                return_value=comp.locks,
            ),
            patch(
                "literate_ai.cli.retained_unit_package.bind_retained_unit_specifications",
                return_value=None,
            ),
        ):
            # 1. Full CLI `inspect` happy path verifies both unit archives!
            with tempfile.TemporaryDirectory() as obj_tmp:
                status, inspect_out = _invoke_cli(
                    "--json",
                    "package",
                    "retained-units",
                    "inspect",
                    *common_args,
                    "--result",
                    set_result_ref.identity,
                    "--obj-dir",
                    obj_tmp,
                )
                self.assertEqual(status, 0, inspect_out)
                inspect_res = inspect_out["result"]
                self._assert_schema_valid(
                    "literate-ai/retained-unit-package-inspection@1", inspect_res
                )
                self.assertEqual(inspect_res["operation"], "inspect")
                self.assertIs(inspect_res["archive_bytes_verified"], True)
                self.assertIs(inspect_res["admitted"], False)
                self.assertIs(inspect_res["native_verified"], False)
                self.assertGreater(inspect_res["archive_bytes"], 0)

            # 2. `--obj-dir` overlapping protected authority (`src`) refuses!
            status, protected_out = _invoke_cli(
                "--json",
                "package",
                "retained-units",
                "inspect",
                *common_args,
                "--result",
                set_result_ref.identity,
                "--obj-dir",
                str(f.source / "src"),
            )
            self.assertNotEqual(status, 0)
            self.assertIn("protected authority", str(protected_out))

            # 2b. Authority changing mid-plan refuses with inspection-authority-changed!
            drift_calls = 0

            def drifting_authority(*_a, **_kw):
                def _call():
                    nonlocal drift_calls
                    drift_calls += 1
                    if drift_calls == 1:
                        return (f.manifest, None, planning_result)
                    drifted_plan = replace(
                        f.plan,
                        manifest_identity=canonical_identity({"drifted": True}),
                    )
                    return (
                        f.manifest,
                        None,
                        SimpleNamespace(plan=drifted_plan),
                    )

                return _call

            with patch(
                "literate_ai.cli.retained_unit_package.current_retained_project_authority",
                side_effect=drifting_authority,
            ):
                status, drift_out = _invoke_cli(
                    "--json",
                    "package",
                    "retained-units",
                    "plan",
                    *common_args,
                )
            self.assertNotEqual(status, 0)
            self.assertIn("inspection-authority-changed", str(drift_out))

            # 3. Tampered archive payload refuses while preserving original valid set.
            def tamper_docs(entries):
                out = []
                for member, body in entries:
                    if member.name.endswith("/docs.txt"):
                        altered = b"tampered-bytes"
                        clone = tarfile.TarInfo(member.name)
                        clone.mode = member.mode
                        clone.uname = member.uname
                        clone.gname = member.gname
                        clone.mtime = member.mtime
                        clone.size = len(altered)
                        out.append((clone, altered))
                    else:
                        out.append((member, body))
                return out

            bad_docs = archive_assertion(
                projection, defs["core"].identity, store, mutate=tamper_docs
            )
            bad_set_ref = retain_retained_unit_results(
                projection,
                tuple(
                    sorted(
                        (bad_docs, res_empty), key=lambda r: r.definition_identity.uri
                    )
                ),
                store,
                **owner.tree_policy,
            )
            with tempfile.TemporaryDirectory() as obj_tmp:
                obj_root = Path(obj_tmp).resolve()
                status, _tampered_out = _invoke_cli(
                    "--json",
                    "package",
                    "retained-units",
                    "inspect",
                    *common_args,
                    "--result",
                    bad_set_ref.identity,
                    "--obj-dir",
                    str(obj_root),
                )
                self.assertNotEqual(status, 0)
                # Prior valid set-result remains usable and verifiable!
                prior_valid = obj_root / "prior-valid"
                prior_valid.mkdir()
                inspect_freebsd_composed_package_set(
                    projection,
                    ordered,
                    store=store,
                    object_root=prior_valid,
                )

        # 4. Cross-unit symlink/hardlink/empty-dir reopen + symlink tamper refusal.
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp).resolve()
            cas = FileSystemCAS(tmp_root / "cas")
            cc_blob = cas.put_bytes(b"#!/bin/sh\necho ok\n")
            tree = prepare_native_tree(
                ("bin", "empty"),
                (NativeSdkFile("bin/cc", cc_blob, True),),
                (
                    NativeSdkAlias("bin/compiler", "bin/cc", "hardlink"),
                    NativeSdkAlias("public", "bin/cc", "symlink"),
                ),
                limits=RetainedProjectLimits(500, 65536, 16 * 1024**2),
            )
            composed_proj, cdefs = composed_fixture(tree, cas, pkg_tool)
            c_phys = archive_assertion(composed_proj, cdefs["physical"].identity, cas)
            c_alias = archive_assertion(composed_proj, cdefs["aliases"].identity, cas)
            valid_pair = tuple(
                sorted((c_phys, c_alias), key=lambda r: r.definition_identity.uri)
            )
            valid_dir = tmp_root / "valid"
            valid_dir.mkdir()
            inspect_freebsd_composed_package_set(
                composed_proj,
                valid_pair,
                store=cas,
                object_root=valid_dir,
            )

            def tamper_symlink_target(entries):
                mutated = []
                for member, body in entries:
                    if member.name.endswith("/public") and member.issym():
                        clone = tarfile.TarInfo(member.name)
                        clone.type = tarfile.SYMTYPE
                        clone.linkname = "empty"
                        clone.mode = member.mode
                        clone.uname = member.uname
                        clone.gname = member.gname
                        clone.mtime = member.mtime
                        mutated.append((clone, b""))
                    else:
                        mutated.append((member, body))
                return mutated

            bad_alias = archive_assertion(
                composed_proj,
                cdefs["aliases"].identity,
                cas,
                mutate=tamper_symlink_target,
            )
            tampered_dir = tmp_root / "tampered"
            tampered_dir.mkdir()
            with self.assertRaises((PackagingError, ValueError)):
                inspect_freebsd_composed_package_set(
                    composed_proj,
                    tuple(
                        sorted(
                            (c_phys, bad_alias),
                            key=lambda r: r.definition_identity.uri,
                        )
                    ),
                    store=cas,
                    object_root=tampered_dir,
                )

    def test_explicit_output_ownership_and_authoritative_license_refusals(self) -> None:
        # 1. Unowned output payload refuses without silently merging.
        partial_req = RetainedUnitPackageRequest(
            unit_name="partial",
            output_prefixes=("app.bin",),
            whole_payload=False,
            license_path="specs/LICENSE-CORE",
            package="retained-partial",
            version="1.0.0",
            origin="misc/retained-partial",
            prefix="/usr/local/retained",
            dependencies=(),
        )
        f, _comp, _lock, _store, admission = self._build_multi_unit_admission(
            (("specs/partial.package-unit.json", partial_req),)
        )
        policy, pkg_tool, tar_tool = self._policy_and_tools(f.base)
        with self.assertRaisesRegex(ValueError, "unowned-output-payload"):
            RetainedProjectUnitPackages(
                admission,
                pkg_tool=pkg_tool,
                tar_tool=tar_tool,
                **policy.owner_arguments(),
            )

        # 2. Overlapping whole_payload owners refuse.
        whole_a = RetainedUnitPackageRequest(
            unit_name="unit-a",
            output_prefixes=(),
            whole_payload=True,
            license_path="specs/LICENSE-CORE",
            package="retained-a",
            version="1.0.0",
            origin="misc/retained-a",
            prefix="/usr/local/retained",
            dependencies=(),
        )
        whole_b = RetainedUnitPackageRequest(
            unit_name="unit-b",
            output_prefixes=(),
            whole_payload=True,
            license_path="specs/LICENSE-ALIASES",
            package="retained-b",
            version="1.0.0",
            origin="misc/retained-b",
            prefix="/usr/local/retained",
            dependencies=(),
        )
        _f2, _, _, _, adm2 = self._build_multi_unit_admission(
            (
                ("specs/a.package-unit.json", whole_a),
                ("specs/b.package-unit.json", whole_b),
            )
        )
        with self.assertRaisesRegex(ValueError, "overlapping-whole-payload-owners"):
            RetainedProjectUnitPackages(
                adm2,
                pkg_tool=pkg_tool,
                tar_tool=tar_tool,
                **policy.owner_arguments(),
            )

        # 3. Missing/overlapping output prefix refuses.
        missing_prefix_req = replace(
            whole_a, whole_payload=False, output_prefixes=("nonexistent.bin",)
        )
        _f3, _, _, _, adm3 = self._build_multi_unit_admission(
            (("specs/missing.package-unit.json", missing_prefix_req),)
        )
        with self.assertRaisesRegex(ValueError, "missing-or-overlapping-output-prefix"):
            RetainedProjectUnitPackages(
                adm3,
                pkg_tool=pkg_tool,
                tar_tool=tar_tool,
                **policy.owner_arguments(),
            )

        # 4. Missing, empty, executable, or symlinked license refuses!
        for label, lic_kwargs, req_case in (
            ("missing", {"licenses": {}}, whole_a),
            ("empty", {"licenses": {"specs/LICENSE-CORE": b""}}, whole_a),
            (
                "executable",
                {
                    "licenses": {"specs/LICENSE-CORE": b"BSD-2-Clause\n"},
                    "license_modes": {"specs/LICENSE-CORE": 0o755},
                },
                whole_a,
            ),
            (
                "symlink",
                {"licenses": {}, "symlink_license": "src/LICENSE-LINK"},
                replace(whole_a, license_path="src/LICENSE-LINK"),
            ),
        ):
            with self.subTest(license_case=label):
                _f, _, _, _, adm_lic = self._build_multi_unit_admission(
                    (("specs/a.package-unit.json", req_case),),
                    **lic_kwargs,
                )
                with self.assertRaisesRegex(
                    ValueError, "authoritative-source-license-required"
                ):
                    RetainedProjectUnitPackages(
                        adm_lic,
                        pkg_tool=pkg_tool,
                        tar_tool=tar_tool,
                        **policy.owner_arguments(),
                    )


if __name__ == "__main__":
    unittest.main()
