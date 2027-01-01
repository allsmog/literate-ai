"""AST SCC and architectural plane-boundary isolation contracts.

Guards against regression back toward the historical 511-module import cycle
(SCC) and ensures flavor/ecosystem adapters remain isolated behind lazy
registries and PEP 562 package barrels.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
FLAVOR_PLANES_MANIFEST = REPO_ROOT / ".github" / "ci-flavor-planes.json"

_MAX_ALLOWED_SCC_SIZE = 10
_MAX_ALLOWED_TOP_LEVEL_SCC_SIZE = 1
_MAX_MIGRATION_REVERSE_SRC = 15
_MAX_FLAVOR_BUILDER_REVERSE_SRC = 30


def _module_name(path: Path, base: Path) -> str:
    rel = path.relative_to(base).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _is_type_checking_guard(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _extract_static_imports(
    path: Path,
    module_name: str,
    *,
    is_package: bool,
) -> tuple[set[str], set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: set[str] = set()
    top_imports: set[str] = set()
    pkg_parts = module_name.split(".") if is_package else module_name.split(".")[:-1]

    def visit(node: ast.AST, top_level: bool) -> None:
        if isinstance(node, ast.If) and _is_type_checking_guard(node):
            for stmt in node.orelse:
                visit(stmt, top_level)
            return
        top_level = top_level and not isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        )
        if isinstance(node, ast.Import):
            for alias in node.names:
                record(alias.name, top_level)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                base = pkg_parts[: len(pkg_parts) - (node.level - 1)]
                target_base = (
                    ".".join(base + node.module.split("."))
                    if node.module
                    else ".".join(base)
                )
            else:
                target_base = node.module or ""
            if target_base:
                record(target_base, top_level)
                for alias in node.names:
                    if alias.name != "*":
                        record(f"{target_base}.{alias.name}", top_level)
        for child in ast.iter_child_nodes(node):
            visit(child, top_level)

    def record(target: str, top_level: bool) -> None:
        imports.add(target)
        if top_level:
            top_imports.add(target)

    visit(tree, True)
    return imports, top_imports


def _resolve_module(target: str, known: set[str]) -> str | None:
    if target in known:
        return target
    parts = target.split(".")
    while len(parts) > 1:
        parts.pop()
        candidate = ".".join(parts)
        if candidate in known:
            return candidate
    return None


def _build_src_import_graph() -> tuple[
    set[str], dict[str, set[str]], dict[str, set[str]], dict[str, set[str]]
]:
    src_mods = {
        _module_name(path, SRC_ROOT): path
        for path in sorted((SRC_ROOT / "literate_ai").rglob("*.py"))
    }
    known = set(src_mods)
    forward: dict[str, set[str]] = defaultdict(set)
    reverse: dict[str, set[str]] = defaultdict(set)
    top_forward: dict[str, set[str]] = defaultdict(set)
    for mod, path in src_mods.items():
        imports, top_imports = _extract_static_imports(
            path, mod, is_package=path.name == "__init__.py"
        )
        for imp in imports:
            resolved = _resolve_module(imp, known)
            if resolved is not None and resolved != mod:
                forward[mod].add(resolved)
                reverse[resolved].add(mod)
                if imp in top_imports:
                    top_forward[mod].add(resolved)
    return known, forward, reverse, top_forward


def _tarjan_sccs(nodes: set[str], adjacency: dict[str, set[str]]) -> list[list[str]]:
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []

    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old_limit, len(nodes) * 4 + 1000))
    try:

        def strongconnect(node: str) -> None:
            nonlocal index_counter
            indices[node] = lowlink[node] = index_counter
            index_counter += 1
            stack.append(node)
            on_stack.add(node)
            for neighbor in sorted(adjacency.get(node, ())):
                if neighbor not in indices:
                    strongconnect(neighbor)
                    lowlink[node] = min(lowlink[node], lowlink[neighbor])
                elif neighbor in on_stack:
                    lowlink[node] = min(lowlink[node], indices[neighbor])
            if lowlink[node] == indices[node]:
                comp: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.remove(member)
                    comp.append(member)
                    if member == node:
                        break
                components.append(sorted(comp))

        for mod in sorted(nodes):
            if mod not in indices:
                strongconnect(mod)
    finally:
        sys.setrecursionlimit(old_limit)

    components.sort(key=len, reverse=True)
    return components


def _reachable(start: str, adjacency: dict[str, set[str]]) -> set[str]:
    visited = {start}
    pending = [start]
    while pending:
        current = pending.pop()
        for nxt in adjacency.get(current, ()):
            if nxt not in visited:
                visited.add(nxt)
                pending.append(nxt)
    return visited


def _load_flavor_planes_manifest() -> dict[str, object]:
    return json.loads(FLAVOR_PLANES_MANIFEST.read_text(encoding="utf-8"))


def _module_relpath(module_name: str) -> str:
    rel = Path(*module_name.split("."))
    pkg_init = SRC_ROOT / rel / "__init__.py"
    if pkg_init.is_file():
        return pkg_init.relative_to(REPO_ROOT).as_posix()
    return (SRC_ROOT / rel).with_suffix(".py").relative_to(REPO_ROOT).as_posix()


def _classify_relpath_planes(
    relpath: str, manifest: dict[str, object], *, isolated_only: bool = False
) -> tuple[str, ...]:
    composites = {
        entry["path"]
        for entry in manifest.get("composite_modules", ())  # type: ignore[union-attr]
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
    }
    if isolated_only and relpath in composites:
        return ()
    matched: list[str] = []
    planes: dict[str, dict[str, object]] = manifest["planes"]  # type: ignore[assignment]
    for plane_name, spec in planes.items():
        if isolated_only and not spec.get("isolated", False):
            continue
        files = set(spec.get("module_files", ()))  # type: ignore[arg-type]
        prefixes = tuple(spec.get("module_prefixes", ()))  # type: ignore[arg-type]
        if relpath in files or any(relpath.startswith(prefix) for prefix in prefixes):
            matched.append(plane_name)
    return tuple(matched)


_FLAVOR_PLANES_CACHE: dict[str, object] | None = None


def _flavor_plane(module_name: str) -> str | None:
    global _FLAVOR_PLANES_CACHE
    if _FLAVOR_PLANES_CACHE is None:
        _FLAVOR_PLANES_CACHE = _load_flavor_planes_manifest()
    relpath = _module_relpath(module_name)
    planes = _classify_relpath_planes(
        relpath, _FLAVOR_PLANES_CACHE, isolated_only=True
    )
    if not planes:
        return None
    return f"flavor-{planes[0]}"


class DependencyChainIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.nodes, cls.forward, cls.reverse, cls.top_forward = _build_src_import_graph()

    def test_max_scc_is_collapsed_and_top_level_imports_are_acyclic(self) -> None:
        sccs = _tarjan_sccs(self.nodes, self.forward)
        max_scc = len(sccs[0])
        self.assertLessEqual(
            max_scc,
            _MAX_ALLOWED_SCC_SIZE,
            f"Max SCC regressed to {max_scc} modules: {sccs[0][:10]}",
        )

        top_sccs = _tarjan_sccs(self.nodes, self.top_forward)
        self.assertLessEqual(
            len(top_sccs[0]),
            _MAX_ALLOWED_TOP_LEVEL_SCC_SIZE,
            f"Top-level import cycle detected: {top_sccs[0]}",
        )

    def test_zero_cross_flavor_static_import_edges(self) -> None:
        violations: list[str] = []
        for source in sorted(self.nodes):
            source_flavor = _flavor_plane(source)
            if source_flavor is None:
                continue
            for target in sorted(self.forward.get(source, ())):
                target_flavor = _flavor_plane(target)
                if target_flavor is not None and target_flavor != source_flavor:
                    violations.append(
                        f"[{source_flavor}] {source} -> [{target_flavor}] {target}"
                    )
        self.assertEqual(
            violations,
            [],
            "Cross-flavor static import edges violate plane isolation:\n"
            + "\n".join(violations),
        )

    def test_flavor_plane_manifest_is_complete_disjoint_and_aligned_with_ci(
        self,
    ) -> None:
        """Fail closed if any builder or standard lifecycle module is unclassified."""
        manifest = _load_flavor_planes_manifest()
        self.assertEqual(manifest.get("schema"), "literate-ai/ci-flavor-planes@1")

        planes: dict[str, dict[str, object]] = manifest["planes"]  # type: ignore[assignment]
        composites: list[dict[str, object]] = manifest.get("composite_modules", [])  # type: ignore[assignment]
        neutral_map: dict[str, list[str]] = manifest.get("flavor_neutral_modules", {})  # type: ignore[assignment]

        composite_paths = {str(entry["path"]) for entry in composites}
        neutral_paths = {
            path for entries in neutral_map.values() for path in entries
        }

        all_src_relpaths = sorted(
            path.relative_to(REPO_ROOT).as_posix()
            for path in (SRC_ROOT / "literate_ai").rglob("*.py")
        )
        all_src_set = set(all_src_relpaths)

        # 1. Every declared file exists and every prefix matches >= 1 real module.
        missing_files: list[str] = []
        dead_prefixes: list[str] = []
        for plane_name, spec in planes.items():
            for rel in spec.get("module_files", ()):  # type: ignore[attr-defined]
                if rel not in all_src_set:
                    missing_files.append(f"plane:{plane_name}:{rel}")
            for prefix in spec.get("module_prefixes", ()):  # type: ignore[attr-defined]
                if not any(path.startswith(prefix) for path in all_src_relpaths):
                    dead_prefixes.append(f"plane:{plane_name}:{prefix}")
        for rel in sorted(composite_paths):
            if rel not in all_src_set:
                missing_files.append(f"composite:{rel}")
        for rel in sorted(neutral_paths):
            if rel not in all_src_set:
                missing_files.append(f"neutral:{rel}")
        self.assertEqual(missing_files, [], f"Stale manifest paths: {missing_files}")
        self.assertEqual(
            dead_prefixes, [], f"Unmatched manifest prefixes: {dead_prefixes}"
        )

        # 2. Flavor planes are pairwise disjoint across src/literate_ai/.
        overlaps: list[str] = []
        for rel in all_src_relpaths:
            matched = _classify_relpath_planes(rel, manifest, isolated_only=False)
            if len(matched) > 1:
                overlaps.append(f"{rel}: {matched}")
            if matched and rel in neutral_paths:
                overlaps.append(f"{rel}: both plane {matched} and flavor_neutral")
            if matched and rel in composite_paths:
                overlaps.append(f"{rel}: both plane {matched} and composite")
        self.assertEqual(overlaps, [], f"Overlapping classifications: {overlaps}")

        # 3. Fail closed: EVERY module under adapters/builders/ and
        # adapters/lifecycle/ (including all standard_*.py) MUST be explicitly
        # classified in a flavor plane, composite_modules, or flavor_neutral_modules.
        unclassified: list[str] = []
        for rel in all_src_relpaths:
            if not (
                rel.startswith("src/literate_ai/adapters/builders/")
                or rel.startswith("src/literate_ai/adapters/lifecycle/")
            ):
                continue
            matched = _classify_relpath_planes(rel, manifest, isolated_only=False)
            if not matched and rel not in composite_paths and rel not in neutral_paths:
                unclassified.append(rel)
        self.assertEqual(
            unclassified,
            [],
            "Unclassified builder or lifecycle modules must be added to "
            ".github/ci-flavor-planes.json:\n" + "\n".join(unclassified),
        )

        # 4. Alignment with scripts/select_ci_profile.py: every Tier-2 flavor
        # module must trigger its declared pack in CI profile selection.
        spec = importlib.util.spec_from_file_location(
            "select_ci_profile", REPO_ROOT / "scripts" / "select_ci_profile.py"
        )
        assert spec is not None and spec.loader is not None
        selector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(selector)

        ci_drift: list[str] = []
        for plane_name, plane_spec in planes.items():
            pack = plane_spec.get("tier2_pack")
            if not pack:
                continue
            self.assertIn(pack, selector.TIER2_ECOSYSTEM_PACKS)
            for rel in all_src_relpaths:
                if plane_name in _classify_relpath_planes(
                    rel, manifest, isolated_only=False
                ):
                    matched_packs = selector._matched_ecosystem_packs(rel)
                    if pack not in matched_packs:
                        ci_drift.append(
                            f"{rel} (plane={plane_name}) missing pack {pack!r} "
                            f"in select_ci_profile.py (got {sorted(matched_packs)})"
                        )
        for comp in composites:
            comp_path = str(comp["path"])
            matched_packs = selector._matched_ecosystem_packs(comp_path)
            for plane_name in comp.get("planes", ()):  # type: ignore[attr-defined]
                pack = planes[str(plane_name)].get("tier2_pack")
                if pack and pack not in matched_packs:
                    ci_drift.append(
                        f"composite {comp_path} missing pack {pack!r} "
                        f"in select_ci_profile.py"
                    )
        self.assertEqual(ci_drift, [], "\n".join(ci_drift))

    def test_blast_radius_of_migration_and_flavor_builders_is_bounded(self) -> None:
        migration = "literate_ai.adapters.project_identity_migration"
        migration_rev = _reachable(migration, self.reverse)
        migration_fwd = _reachable(migration, self.forward)
        self.assertLessEqual(
            len(migration_rev),
            _MAX_MIGRATION_REVERSE_SRC,
            f"{migration} reverse blast radius regressed to {len(migration_rev)}",
        )
        for forbidden in (
            "literate_ai.adapters.builders.elixir",
            "literate_ai.adapters.builders.rust",
            "literate_ai.adapters.builders.javascript",
        ):
            self.assertNotIn(forbidden, migration_rev)
            self.assertNotIn(forbidden, migration_fwd)

        # Ensure scripts/run_samples.py does not statically reach migration.
        run_samples = REPO_ROOT / "scripts" / "run_samples.py"
        if run_samples.is_file():
            sample_imports, _ = _extract_static_imports(
                run_samples, "scripts.run_samples", is_package=False
            )
            self.assertNotIn(migration, sample_imports)

        for builder in (
            "literate_ai.adapters.builders.elixir",
            "literate_ai.adapters.builders.rust",
            "literate_ai.adapters.builders.javascript",
        ):
            rev = _reachable(builder, self.reverse)
            self.assertLessEqual(
                len(rev),
                _MAX_FLAVOR_BUILDER_REVERSE_SRC,
                f"{builder} reverse blast radius regressed to {len(rev)}: "
                f"{sorted(rev)}",
            )

    def test_lazy_barrels_preserve_all_exports_without_eager_flavor_imports(
        self,
    ) -> None:
        for package_name in (
            "literate_ai.adapters.builders",
            "literate_ai.application",
            "literate_ai.adapters.lifecycle",
            "literate_ai.adapters.cache",
            "literate_ai.adapters.dependencies",
            "literate_ai.adapters.models",
            "literate_ai.adapters.intelligence",
            "literate_ai.storage",
        ):
            package = importlib.import_module(package_name)
            self.assertTrue(hasattr(package, "__all__"))
            for symbol in package.__all__:
                self.assertIsNotNone(getattr(package, symbol))

        # Fresh interpreter check: importing standard_project must NOT eagerly
        # import language-specific ecosystem builders.
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC_ROOT)
        probe = subprocess.run(
            (
                sys.executable,
                "-c",
                (
                    "import sys, typing; "
                    "from literate_ai.adapters import standard_project; "
                    "loaded = [m for m in ("
                    "'literate_ai.adapters.builders.elixir', "
                    "'literate_ai.adapters.builders.rust', "
                    "'literate_ai.adapters.builders.javascript', "
                    "'literate_ai.adapters.builders.go', "
                    "'literate_ai.adapters.builders.swift', "
                    "'literate_ai.adapters.builders.zig', "
                    "'literate_ai.adapters.builders.cpp', "
                    "'literate_ai.adapters.lifecycle.standard_mix', "
                    "'literate_ai.adapters.lifecycle.standard_cargo', "
                    "'literate_ai.adapters.lifecycle.standard_bazel'"
                    ") if m in sys.modules]; "
                    "assert not loaded, f'eagerly loaded: {loaded}'; "
                    "hints = typing.get_type_hints("
                    "standard_project.ProjectedStandardToolchainClosure); "
                    "assert typing.get_args(hints['bazel_targets'])[0] "
                    "is standard_project.StandardBazelTarget"
                ),
            ),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr or probe.stdout)

    def test_all_lazy_loader_calls_resolve_valid_modules_and_attributes(self) -> None:
        """Every load_module/load_symbol/load_symbols target in src/ must resolve."""
        known_modules = {
            _module_name(path, SRC_ROOT)
            for path in sorted((SRC_ROOT / "literate_ai").rglob("*.py"))
        }
        failures: list[str] = []
        for path in sorted((SRC_ROOT / "literate_ai").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in {"load_module", "load_symbol", "load_symbols"}
                ):
                    args = [
                        arg.value
                        for arg in node.args
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    ]
                    if not args:
                        continue
                    module_name = args[0]
                    if module_name not in known_modules:
                        failures.append(
                            f"{path.relative_to(REPO_ROOT)}:{node.lineno}: "
                            f"unknown module {module_name!r}"
                        )
                        continue
                    module = importlib.import_module(module_name)
                    if node.func.id == "load_module":
                        continue
                    for attr in args[1:]:
                        if f"{module_name}.{attr}" in known_modules:
                            failures.append(
                                f"{path.relative_to(REPO_ROOT)}:{node.lineno}: "
                                f"{node.func.id}({module_name!r}, {attr!r}) targets "
                                "a submodule; use load_module() instead"
                            )
                        elif not hasattr(module, attr):
                            failures.append(
                                f"{path.relative_to(REPO_ROOT)}:{node.lineno}: "
                                f"{module_name!r} has no attribute {attr!r}"
                            )
        self.assertEqual(failures, [], "\n".join(failures))

    def test_zero_upward_cli_plane_inversions_from_adapters_or_root(self) -> None:
        """Enforce F-08: 0 adapters->cli and 0 root->cli edges (except mcp_server)."""
        allowed_root_to_cli = {
            ("literate_ai.mcp_server", "literate_ai.cli.dispatch"),
        }
        violations: list[str] = []

        for source in sorted(self.nodes):
            parts = source.split(".")
            is_adapters = len(parts) >= 2 and parts[1] == "adapters"
            is_root = (
                len(parts) == 2 and parts[0] == "literate_ai" and parts[1] != "cli"
            )
            if not (is_adapters or is_root):
                continue
            for target in sorted(self.forward.get(source, ())):
                target_parts = target.split(".")
                if len(target_parts) >= 2 and target_parts[1] == "cli":
                    if (source, target) not in allowed_root_to_cli:
                        plane = "adapters" if is_adapters else "root"
                        violations.append(f"[{plane} -> cli] {source} -> {target}")

        # Also inspect dynamic load_module/load_symbol/load_symbols calls so
        # lazy loaders cannot reintroduce hidden upward inversions into cli.
        for path in sorted((SRC_ROOT / "literate_ai").rglob("*.py")):
            source = _module_name(path, SRC_ROOT)
            parts = source.split(".")
            is_adapters = len(parts) >= 2 and parts[1] == "adapters"
            is_root = (
                len(parts) == 2 and parts[0] == "literate_ai" and parts[1] != "cli"
            )
            if not (is_adapters or is_root):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in {"load_module", "load_symbol", "load_symbols"}
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    target = node.args[0].value
                    target_parts = target.split(".")
                    if (
                        len(target_parts) >= 2
                        and target_parts[0] == "literate_ai"
                        and target_parts[1] == "cli"
                        and (source, target) not in allowed_root_to_cli
                    ):
                        plane = "adapters" if is_adapters else "root"
                        violations.append(
                            f"[{plane} -> cli via {node.func.id}] {source} -> {target}"
                        )

        self.assertEqual(
            violations,
            [],
            "Upward plane inversions into literate_ai.cli are forbidden:\n"
            + "\n".join(violations),
        )

    def test_release_policy_and_evidence_modules_are_acyclic(self) -> None:
        """Enforce F-09: release policy/orchestration/evidence modules form no SCC."""
        release_modules = {
            "literate_ai.release_policy",
            "literate_ai.project_releases",
            "literate_ai.adapters.release_evidence",
            "literate_ai.adapters.release_conformance",
            "literate_ai.adapters.release_github_transport",
            "literate_ai.adapters.release_worker_execution",
        }
        self.assertTrue(release_modules <= self.nodes)
        # release_policy must remain a leaf relative to release orchestration/evidence.
        for forbidden in (
            "literate_ai.project_releases",
            "literate_ai.adapters.release_evidence",
            "literate_ai.adapters.release_conformance",
        ):
            self.assertNotIn(
                forbidden,
                self.forward.get("literate_ai.release_policy", set()),
            )
        sccs = _tarjan_sccs(self.nodes, self.forward)
        for comp in sccs:
            if len(comp) > 1:
                overlap = release_modules & set(comp)
                self.assertEqual(
                    overlap,
                    set(),
                    f"Release modules must not belong to any import cycle: {comp}",
                )

    def test_shadow_adapter_modules_are_acyclic_and_cli_free(self) -> None:
        """Enforce F-14 part 1: adapters.shadow is acyclic with zero cli/argparse."""
        shadow_modules = {
            "literate_ai.adapters.shadow",
            "literate_ai.adapters.shadow.errors",
            "literate_ai.adapters.shadow.git_transport",
            "literate_ai.adapters.shadow.isolation",
            "literate_ai.adapters.shadow.lifecycle",
        }
        self.assertTrue(shadow_modules <= self.nodes)
        sccs = _tarjan_sccs(self.nodes, self.forward)
        for comp in sccs:
            if len(comp) > 1:
                overlap = shadow_modules & set(comp)
                self.assertEqual(
                    overlap,
                    set(),
                    f"Shadow adapter modules must not belong to any cycle: {comp}",
                )
        for mod in sorted(shadow_modules):
            rel = Path(*mod.split("."))
            path = (
                SRC_ROOT / rel / "__init__.py"
                if (SRC_ROOT / rel / "__init__.py").is_file()
                else (SRC_ROOT / rel).with_suffix(".py")
            )
            imports, _ = _extract_static_imports(
                path, mod, is_package=path.name == "__init__.py"
            )
            forbidden = sorted(
                imp
                for imp in imports
                if imp == "argparse"
                or imp.startswith("argparse.")
                or imp == "literate_ai.cli"
                or imp.startswith("literate_ai.cli.")
            )
            self.assertEqual(
                forbidden,
                [],
                f"{mod} must not import argparse or literate_ai.cli: {forbidden}",
            )


    def test_standard_lifecycle_application_modules_are_acyclic(self) -> None:
        """Enforce F-13: standard lifecycle application modules form no SCC."""
        lifecycle_modules = {
            "literate_ai.application.release_artifacts",
            "literate_ai.application.standard_execution_inputs",
            "literate_ai.application.standard_lifecycle_models",
            "literate_ai.application.standard_project_lifecycle",
        }
        self.assertTrue(lifecycle_modules <= self.nodes)
        models_forward = self.forward.get(
            "literate_ai.application.standard_lifecycle_models", set()
        )
        for forbidden in (
            "literate_ai.application.standard_project_lifecycle",
            "literate_ai.application.release_artifacts",
            "literate_ai.application.standard_execution_inputs",
        ):
            self.assertNotIn(forbidden, models_forward)
        for target in sorted(models_forward):
            parts = target.split(".")
            self.assertFalse(
                len(parts) >= 2
                and parts[0] == "literate_ai"
                and parts[1] in {"adapters", "cli"},
                f"standard_lifecycle_models must not import {target}",
            )
        sccs = _tarjan_sccs(self.nodes, self.forward)
        for comp in sccs:
            if len(comp) > 1:
                overlap = lifecycle_modules & set(comp)
                self.assertEqual(
                    overlap,
                    set(),
                    f"Standard lifecycle application modules must not belong to "
                    f"any import cycle: {comp}",
                )


if __name__ == "__main__":
    unittest.main()
