"""Critical tests for StandardTargetHandler composition and MRO-synthesis retirement."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from literate_ai.adapters.lifecycle import standard_mix
from literate_ai.adapters.lifecycle.standard_local import (
    LocalComponentToolBinding,
    LocalSourceTreeRegistry,
    LocalStandardLifecyclePorts,
)
from literate_ai.adapters.lifecycle.standard_target_handler import (
    StandardTargetHandler,
    StandardTargetHandlerBase,
)
from literate_ai.contracts.executable_components import (
    ComponentArtifactExportShape,
    ComponentCommandContract,
    ComponentCommandPhase,
    ComponentCommandToolBinding,
    ComponentLifecycleCommand,
)
from literate_ai.contracts.identity import ContentIdentity, canonical_identity


def _id(tag: str) -> ContentIdentity:
    return canonical_identity({"test": tag})


def _make_contract(
    revision: ContentIdentity,
    *,
    tool_identity: ContentIdentity,
    build_authority_identity: ContentIdentity | None = None,
    resolver_identity: ContentIdentity | None = None,
    compiler_identity: ContentIdentity | None = None,
    runtime_identity: ContentIdentity | None = None,
    export_id: str = "app",
) -> ComponentCommandContract:
    compiler = compiler_identity or tool_identity
    runtime = runtime_identity or compiler
    return ComponentCommandContract(
        component_revision=revision,
        locked_build_authority_identity=build_authority_identity
        or _id(f"auth:{export_id}"),
        build_system_resolver_identity=resolver_identity
        or _id(f"resolver:{export_id}"),
        build_system_toolchain_identity=tool_identity,
        language_compiler_identity=compiler,
        language_runtime_identity=runtime,
        commands=(
            ComponentLifecycleCommand(
                ComponentCommandPhase.BUILD,
                (
                    "{tool}",
                    "-c",
                    "pass",
                    "{source_root}",
                    "{object_root}",
                    "{export_path}",
                ),
            ),
            ComponentLifecycleCommand(
                ComponentCommandPhase.TEST,
                ("{tool}", "-c", "pass", "{artifact_root}", "{export_path}"),
            ),
            ComponentLifecycleCommand(
                ComponentCommandPhase.EXECUTE,
                ("{tool}", "-c", "pass", "{artifact_root}", "{export_path}"),
            ),
        ),
        tool_bindings=(
            ComponentCommandToolBinding(ComponentCommandPhase.BUILD, tool_identity),
            ComponentCommandToolBinding(ComponentCommandPhase.TEST, runtime),
            ComponentCommandToolBinding(ComponentCommandPhase.EXECUTE, runtime),
        ),
        artifact_export=ComponentArtifactExportShape(
            export_id=export_id,
            role="executable",
            abi_identity=_id("abi:host"),
            target_identity=_id("target:host"),
            media_type="application/octet-stream",
            producer_identity=_id(f"producer:{export_id}"),
        ),
    )


class _RecordingTargetHandler(StandardTargetHandlerBase):
    """Minimal flavor-neutral target handler recording hook invocations."""

    def __init__(self, name: str, revisions: tuple[ContentIdentity, ...]) -> None:
        self.name = name
        self._uris = frozenset(item.uri for item in revisions)
        self.calls: list[tuple[str, str]] = []
        self.bound_ports: LocalStandardLifecyclePorts | None = None

    @property
    def target_uris(self) -> frozenset[str]:
        return self._uris

    def bind(self, ports: LocalStandardLifecyclePorts) -> None:
        super().bind(ports)
        self.bound_ports = ports

    def source_bytes_exact(self, component_revision: ContentIdentity) -> bool:
        self.calls.append(("source_bytes_exact", component_revision.uri))
        return self.name == "mix"

    def allow_missing_cargo_lock(self, plan) -> bool:
        self.calls.append(("allow_missing_cargo_lock", plan.component_revision.uri))
        return self.name == "cargo"

    def build_component(self, plan, provider_artifacts, contract):
        del provider_artifacts, contract
        self.calls.append(("build_component", plan.component_revision.uri))
        return f"built-by:{self.name}:{plan.component_revision.uri}"

    def write_resolved_sbom(
        self, plan, artifact_root, *, managed_component_properties=None
    ):
        del artifact_root, managed_component_properties
        self.calls.append(("write_resolved_sbom", plan.component_revision.uri))
        return f"sbom-by:{self.name}:{plan.component_revision.uri}"

    def adjust_project_export_destinations(
        self, destinations, closure, root_export, grouped_roots
    ):
        del closure, grouped_roots
        self.calls.append(
            ("adjust_project_export_destinations", root_export.component_revision.uri)
        )
        updated = dict(destinations)
        updated["marker"] = self.name
        return updated


class StandardTargetHandlerCompositionTest(unittest.TestCase):
    def _tool_binding(
        self,
        tool_id: ContentIdentity,
        *,
        executable: str = sys.executable,
        arguments: tuple[str, ...] = (),
    ) -> LocalComponentToolBinding:
        return LocalComponentToolBinding(
            executable=executable,
            arguments=arguments,
            authority_identity=tool_id,
        )

    def test_dynamic_mro_synthesis_is_retired_from_standard_mix(self) -> None:
        self.assertFalse(
            hasattr(standard_mix, "_COMPOSITE_MIX_CARGO_CLASS"),
            "_COMPOSITE_MIX_CARGO_CLASS dynamic MRO cache must be deleted",
        )
        self.assertIs(
            standard_mix.StandardMixLifecyclePorts.__new__,
            object.__new__,
            "StandardMixLifecyclePorts must not synthesize classes in __new__",
        )

    def test_n_way_handler_composition_routes_each_component_uri(self) -> None:
        rev_mix = _id("rev:mix")
        rev_cargo = _id("rev:cargo")
        rev_bazel = _id("rev:bazel")
        tool_id = _id("tool:python")
        contracts = (
            _make_contract(rev_mix, tool_identity=tool_id, export_id="mix_app"),
            _make_contract(rev_cargo, tool_identity=tool_id, export_id="cargo_app"),
            _make_contract(rev_bazel, tool_identity=tool_id, export_id="bazel_app"),
        )
        mix_handler = _RecordingTargetHandler("mix", (rev_mix,))
        cargo_handler = _RecordingTargetHandler("cargo", (rev_cargo,))
        bazel_handler = _RecordingTargetHandler("bazel", (rev_bazel,))
        self.assertIsInstance(mix_handler, StandardTargetHandler)

        with tempfile.TemporaryDirectory() as tmp:
            ports = LocalStandardLifecyclePorts(
                source_trees=LocalSourceTreeRegistry(),
                object_root=Path(tmp) / "objects",
                contracts=contracts,
                tool_bindings=(self._tool_binding(tool_id),),
                target_handlers=(mix_handler, cargo_handler, bazel_handler),
            )
            self.assertIs(type(ports), LocalStandardLifecyclePorts)
            self.assertEqual(
                ports.target_handlers, (mix_handler, cargo_handler, bazel_handler)
            )
            self.assertIs(mix_handler.bound_ports, ports)
            self.assertIs(cargo_handler.bound_ports, ports)
            self.assertIs(bazel_handler.bound_ports, ports)

            # URI lookup routes each Component to its exact handler.
            self.assertIs(ports.target_handler_for(rev_mix), mix_handler)
            self.assertIs(ports.target_handler_for(rev_cargo), cargo_handler)
            self.assertIs(ports.target_handler_for(rev_bazel), bazel_handler)
            self.assertIsNone(ports.target_handler_for(_id("rev:other")))

            # Lifecycle hooks dispatch exclusively to the owning handler.
            for rev, expected_name in (
                (rev_mix, "mix"),
                (rev_cargo, "cargo"),
                (rev_bazel, "bazel"),
            ):
                fake_plan = SimpleNamespace(component_revision=rev)
                fake_export = SimpleNamespace(
                    identity=_id(f"export:{expected_name}"),
                    component_revision=rev,
                    export_id=f"{expected_name}_app",
                )
                self.assertEqual(
                    ports._build_locked(fake_plan, (), ports.contracts[rev.uri]),
                    f"built-by:{expected_name}:{rev.uri}",
                )
                self.assertEqual(
                    ports._write_resolved_sbom(fake_plan, Path(tmp)),
                    f"sbom-by:{expected_name}:{rev.uri}",
                )
                destinations = ports._project_export_destinations(
                    (fake_export,), fake_export, frozenset({fake_export.identity})
                )
                self.assertEqual(destinations["marker"], expected_name)

            self.assertTrue(ports._source_bytes_exact(rev_mix))
            self.assertFalse(ports._source_bytes_exact(rev_cargo))
            self.assertTrue(
                ports._allow_missing_cargo_lock(
                    SimpleNamespace(component_revision=rev_cargo)
                )
            )
            self.assertFalse(
                ports._allow_missing_cargo_lock(
                    SimpleNamespace(component_revision=rev_bazel)
                )
            )

    def test_duplicate_uri_registration_fails_closed(self) -> None:
        rev_shared = _id("rev:shared")
        tool_id = _id("tool:python")
        contract = _make_contract(rev_shared, tool_identity=tool_id, export_id="shared")
        first = _RecordingTargetHandler("bazel", (rev_shared,))
        second = _RecordingTargetHandler("cargo", (rev_shared,))

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(
                ValueError, "Standard target handlers must own unique, disjoint"
            ):
                LocalStandardLifecyclePorts(
                    source_trees=LocalSourceTreeRegistry(),
                    object_root=Path(tmp) / "objects",
                    contracts=(contract,),
                    tool_bindings=(self._tool_binding(tool_id),),
                    target_handlers=(first, second),
                )

            with self.assertRaises(TypeError):
                LocalStandardLifecyclePorts(
                    source_trees=LocalSourceTreeRegistry(),
                    object_root=Path(tmp) / "objects",
                    contracts=(contract,),
                    tool_bindings=(self._tool_binding(tool_id),),
                    target_handlers=("not-a-handler",),  # type: ignore[arg-type]
                )

    def test_mix_plus_cargo_and_bazel_plus_cargo_real_handler_composition(self) -> None:
        from literate_ai.adapters.lifecycle.standard_bazel import (
            StandardBazelTarget,
            StandardBazelTargetHandler,
        )
        from literate_ai.adapters.lifecycle.standard_cargo import (
            StandardCargoTarget,
            StandardCargoTargetHandler,
        )
        from literate_ai.adapters.lifecycle.standard_mix import (
            StandardMixLifecyclePorts,
            StandardMixTarget,
            StandardMixTargetHandler,
        )
        from literate_ai.adapters.standard_project import (
            ProjectedStandardToolchainClosure,
            assemble_standard_lifecycle_ports,
        )
        from tests.support.fixtures_test_elixir_standard_mix import _tool

        rev_bazel = _id("rev:bazel-real")
        rev_cargo = _id("rev:cargo-real")
        rev_mix = _id("rev:mix-real")
        bazel_tool = _id("tool:bazel")
        cargo_tool = _id("tool:cargo")
        rustc_tool = _id("tool:rustc")
        bazel_resolver = _id("resolver:bazel")
        cargo_resolver = _id("resolver:cargo")
        mix_resolver = _id("resolver:mix")

        with tempfile.TemporaryDirectory() as tmp:
            hex_toolchain = _tool(Path(tmp))
            mix_tool = ContentIdentity.parse_uri(hex_toolchain.identity)
            elixir_tool = ContentIdentity.parse_uri(hex_toolchain.mix.elixir.identity)

            bazel_target = StandardBazelTarget(
                component_revision=rev_bazel,
                build_system_resolver_identity=bazel_resolver,
                build_system_toolchain_identity=bazel_tool,
                target_label="//app:main",
                output_path="app/main",
            )
            cargo_target = StandardCargoTarget(
                component_revision=rev_cargo,
                build_system_resolver_identity=cargo_resolver,
                build_system_toolchain_identity=cargo_tool,
                language_compiler_identity=rustc_tool,
                rustc_command=(sys.executable,),
                manifest="source/Cargo.toml",
                binary="demo",
            )
            mix_target = StandardMixTarget(
                component_revision=rev_mix,
                build_system_resolver_identity=mix_resolver,
                hex_toolchain=hex_toolchain,
            )

            bazel_contract = _make_contract(
                rev_bazel,
                tool_identity=bazel_tool,
                build_authority_identity=bazel_target.identity,
                resolver_identity=bazel_resolver,
                export_id="bazel_bin",
            )
            cargo_contract = _make_contract(
                rev_cargo,
                tool_identity=cargo_tool,
                build_authority_identity=cargo_target.identity,
                resolver_identity=cargo_resolver,
                compiler_identity=rustc_tool,
                export_id="cargo_bin",
            )
            mix_contract = _make_contract(
                rev_mix,
                tool_identity=mix_tool,
                build_authority_identity=mix_target.identity,
                resolver_identity=mix_resolver,
                compiler_identity=elixir_tool,
                runtime_identity=elixir_tool,
                export_id="mix_app",
            )

            # 1) Legacy wrapper StandardMixLifecyclePorts with cargo_targets composes
            #    handlers cleanly without synthesizing StandardMixCargoLifecyclePorts.
            mix_cargo_wrapper = StandardMixLifecyclePorts(
                source_trees=LocalSourceTreeRegistry(),
                object_root=Path(tmp) / "objects-mix-cargo",
                contracts=(mix_contract, cargo_contract),
                tool_bindings=(
                    self._tool_binding(
                        mix_tool,
                        executable=hex_toolchain.command[0],
                        arguments=hex_toolchain.command[1:],
                    ),
                    self._tool_binding(
                        elixir_tool,
                        executable=hex_toolchain.mix.elixir.command[0],
                        arguments=hex_toolchain.mix.elixir.command[1:],
                    ),
                    self._tool_binding(cargo_tool),
                    self._tool_binding(rustc_tool),
                ),
                mix_targets=(mix_target,),
                cargo_targets=(cargo_target,),
            )
            self.assertIs(type(mix_cargo_wrapper), StandardMixLifecyclePorts)
            self.assertIsInstance(mix_cargo_wrapper, LocalStandardLifecyclePorts)
            self.assertEqual(len(mix_cargo_wrapper.target_handlers), 2)
            self.assertIsInstance(
                mix_cargo_wrapper.target_handlers[0], StandardMixTargetHandler
            )
            self.assertIsInstance(
                mix_cargo_wrapper.target_handlers[1], StandardCargoTargetHandler
            )
            self.assertIs(
                mix_cargo_wrapper.target_handler_for(rev_mix),
                mix_cargo_wrapper.target_handlers[0],
            )
            self.assertIs(
                mix_cargo_wrapper.target_handler_for(rev_cargo),
                mix_cargo_wrapper.target_handlers[1],
            )

            # 2) assemble_standard_lifecycle_ports composes Bazel + Cargo + Mix
            #    directly into LocalStandardLifecyclePorts(target_handlers=...).
            closure = ProjectedStandardToolchainClosure(
                record=SimpleNamespace(
                    execution_plan_identity=_id("plan"),
                    component_lock_identity=_id("lock"),
                    component_authorities=(),
                ),
                contracts=(bazel_contract, mix_contract, cargo_contract),
                tool_bindings=(
                    self._tool_binding(bazel_tool),
                    self._tool_binding(
                        mix_tool,
                        executable=hex_toolchain.command[0],
                        arguments=hex_toolchain.command[1:],
                    ),
                    self._tool_binding(
                        elixir_tool,
                        executable=hex_toolchain.mix.elixir.command[0],
                        arguments=hex_toolchain.mix.elixir.command[1:],
                    ),
                    self._tool_binding(cargo_tool),
                    self._tool_binding(rustc_tool),
                ),
                toolchain_authorities=(),
                bazel_targets=(bazel_target,),
                cargo_targets=(cargo_target,),
                mix_targets=(mix_target,),
                npm_targets=(),
                provider_environment={},
                dependency_observation=None,
            )
            with patch.object(
                ProjectedStandardToolchainClosure,
                "require_unchanged",
                lambda self: None,
            ):
                composition = assemble_standard_lifecycle_ports(
                    source_trees=LocalSourceTreeRegistry(),
                    object_root=Path(tmp) / "objects-all",
                    toolchain_closure=closure,
                )
            ports = composition.ports
            self.assertIs(type(ports), LocalStandardLifecyclePorts)
            self.assertEqual(len(ports.target_handlers), 3)
            self.assertIsInstance(ports.target_handlers[0], StandardBazelTargetHandler)
            self.assertIsInstance(ports.target_handlers[1], StandardMixTargetHandler)
            self.assertIsInstance(ports.target_handlers[2], StandardCargoTargetHandler)
            self.assertIs(
                ports.target_handler_for(rev_bazel), ports.target_handlers[0]
            )
            self.assertIs(ports.target_handler_for(rev_mix), ports.target_handlers[1])
            self.assertIs(
                ports.target_handler_for(rev_cargo), ports.target_handlers[2]
            )
            self.assertEqual(ports.cargo_targets, {rev_cargo.uri: cargo_target})

    def test_fresh_interpreter_standard_project_does_not_load_ecosystem_handlers(
        self,
    ) -> None:
        script = (
            "import json, sys; "
            "import literate_ai.adapters.standard_project; "
            "import literate_ai.adapters.lifecycle.standard_local; "
            "forbidden = ["
            "'literate_ai.adapters.lifecycle.standard_mix', "
            "'literate_ai.adapters.lifecycle.standard_cargo', "
            "'literate_ai.adapters.lifecycle.standard_bazel', "
            "'literate_ai.adapters.builders.mix', "
            "'literate_ai.adapters.builders.cargo', "
            "'literate_ai.adapters.builders.bazel'"
            "]; "
            "loaded = [m for m in forbidden if m in sys.modules]; "
            "print(json.dumps(loaded))"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
        self.assertEqual(json.loads(result.stdout.strip()), [])


if __name__ == "__main__":
    unittest.main()
