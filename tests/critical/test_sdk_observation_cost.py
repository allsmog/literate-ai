"""Causal tests for bounded operation-scoped SDK and distribution observation (#117)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib.metadata import PathDistribution
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from literate_ai.adapters import standard_lifecycle_binding as binding_module
from literate_ai.adapters.native_sdk_consumer import NativeSdkConsumerInputs
from literate_ai.adapters.retained_project_inputs import (
    discover_retained_project_inputs,
    verify_retained_project_inputs,
)
from literate_ai.adapters.retained_project_sdk_runtime import (
    RetainedProjectSdkRuntime,
    invalidate_retained_sdk_observations,
    scoped_retained_sdk_observations,
)
from literate_ai.adapters.standard_lifecycle_binding import (
    StandardLifecycleBindingError,
    observe_installed_framework_distribution,
    resolve_standard_project_lifecycle_driver,
    scoped_installed_framework_distribution_observations,
)
from literate_ai.contracts import (
    StandardProjectLifecycleDriver,
    canonical_identity,
    canonical_json_bytes,
    load_current_standard_lifecycle_policy,
)
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.contracts.retained_project_sdks import (
    RetainedProjectSdkSelectionBinding,
    RetainedProjectSdkSelectionPolicy,
)
from literate_ai.security import (
    AuthorizationError,
    BuildAuthorization,
    BuildRequest,
    SecurityProfile,
)
from literate_ai.storage.cas import FileSystemCAS


def _write_recorded_distribution(
    root: Path,
    *,
    extra_members: int = 16,
    direct_url: object | None = None,
    age_seconds: int | None = None,
) -> tuple[Path, Path, PathDistribution]:
    metadata = root / "literate_ai-0.0.0.dist-info"
    payload: dict[str, bytes] = {
        "literate_ai/__init__.py": b'"""framework"""\n',
        "literate_ai/standard_policies/standard-lifecycle-v1.json": b"{}\n",
        "literate_ai/ordinary.py": b"original\n",
        "share/literate-ai/schemas/v2/projects.json": b"{}\n",
        "literate_ai-0.0.0.dist-info/METADATA": (
            b"Metadata-Version: 2.4\nName: literate-ai\nVersion: 0.0.0\n"
        ),
        "literate_ai-0.0.0.dist-info/WHEEL": b"Wheel-Version: 1.0\n",
    }
    for index in range(extra_members):
        payload[f"literate_ai/adapters/mod_{index:02d}.py"] = (
            f"# module {index}\nVALUE = {index}\n".encode()
        )
    old_ns = (
        time.time_ns() - age_seconds * 1_000_000_000
        if age_seconds is not None
        else None
    )
    for relpath, content in payload.items():
        path = root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        if old_ns is not None:
            os.utime(path, ns=(old_ns, old_ns))
    if direct_url is not None:
        direct_path = metadata / "direct_url.json"
        direct_path.write_text(
            direct_url if isinstance(direct_url, str) else json.dumps(direct_url),
            encoding="utf-8",
        )
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    for relpath in (*payload, "literate_ai/ignored.pyc"):
        writer.writerow((relpath, "", ""))
    record = metadata / "RECORD"
    record.write_bytes(stream.getvalue().encode("utf-8"))
    return root, record, PathDistribution(metadata)


class ScopedDistributionObservationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.policy = load_current_standard_lifecycle_policy()

    def _observe(self, distribution: PathDistribution):
        return observe_installed_framework_distribution(
            distribution_finder=lambda _name: (distribution,)
        )

    def _binding(self, distribution: PathDistribution, *, policy_loader=None):
        observed = self._observe(distribution)
        driver = StandardProjectLifecycleDriver(
            policy_identity=self.policy.identity,
            framework_distribution_identity=observed.identity,
        )
        return resolve_standard_project_lifecycle_driver(
            driver,
            distribution_observer=lambda: self._observe(distribution),
            policy_loader=policy_loader or (lambda: self.policy),
        )

    def _future_clock(self) -> int:
        return time.time_ns() + 30_000_000_000

    def test_bounded_scope_reuses_verified_members_and_reduces_full_wheel_hashing(
        self,
    ) -> None:
        _dist_root, _record, distribution = _write_recorded_distribution(
            self.root / "wheel", extra_members=16, age_seconds=30
        )
        member_count = 6 + 16
        with mock.patch.object(
            binding_module, "_current_time_ns", side_effect=self._future_clock
        ):
            binding = self._binding(distribution)
            with mock.patch.object(
                binding_module,
                "_read_stable_member_observed",
                wraps=binding_module._read_stable_member_observed,
            ) as read_member:
                with scoped_installed_framework_distribution_observations():
                    first = self._observe(distribution)
                    for _ in range(5):
                        self.assertEqual(self._observe(distribution), first)
                        binding.require_unchanged()
        # Only the first observation in the scope hashes the wheel; the 10
        # subsequent observations/rechecks verify live metadata and lstat stamps.
        self.assertEqual(read_member.call_count, member_count)

    def test_unscoped_calls_and_independent_operations_never_leak_state(self) -> None:
        _dist_root, _record, distribution = _write_recorded_distribution(
            self.root / "wheel-isolated", extra_members=4, age_seconds=30
        )
        member_count = 6 + 4
        with (
            mock.patch.object(
                binding_module, "_current_time_ns", side_effect=self._future_clock
            ),
            mock.patch.object(
                binding_module,
                "_read_stable_member_observed",
                wraps=binding_module._read_stable_member_observed,
            ) as read_member,
        ):
            # Outside any scope, every call performs a fresh read.
            self._observe(distribution)
            self._observe(distribution)
            self.assertEqual(read_member.call_count, 2 * member_count)

            # Operation 1 populates and clears on normal exit.
            read_member.reset_mock()
            with scoped_installed_framework_distribution_observations():
                self._observe(distribution)
                self._observe(distribution)
                with scoped_installed_framework_distribution_observations(
                    isolated=True
                ):
                    self._observe(distribution)
                    self._observe(distribution)
                # Outer scope is preserved after isolated child exits.
                self._observe(distribution)
            self.assertEqual(read_member.call_count, 2 * member_count)

            # Operation 2 must start completely fresh after Operation 1 exited.
            read_member.reset_mock()
            with self.assertRaises(RuntimeError):
                with scoped_installed_framework_distribution_observations():
                    self._observe(distribution)
                    raise RuntimeError("abort mid-operation")
            self.assertEqual(read_member.call_count, member_count)

            # Operation 3 after an aborted scope must also start fresh.
            read_member.reset_mock()
            with scoped_installed_framework_distribution_observations():
                self._observe(distribution)
            self.assertEqual(read_member.call_count, member_count)

    def test_racy_same_tick_same_length_overwrite_is_detected_inside_scope(
        self,
    ) -> None:
        dist_root, _record, distribution = _write_recorded_distribution(
            self.root / "wheel-racy", extra_members=2
        )
        target = dist_root / "literate_ai/ordinary.py"
        with scoped_installed_framework_distribution_observations():
            first = self._observe(distribution)
            # Same-length in-place overwrite within the same wall-clock tick.
            target.write_bytes(b"modified\n")
            second = self._observe(distribution)
        self.assertNotEqual(first.identity, second.identity)

    def test_non_racy_fast_path_fails_closed_on_all_mutations_and_redirections(
        self,
    ) -> None:
        cases = (
            "same_length_overwrite",
            "replace_file",
            "symlink_member",
            "delete_member",
            "redirect_parent_dir",
            "record_edit",
            "editable_direct_url",
            "policy_drift",
        )
        for case in cases:
            with self.subTest(case=case):
                dist_root, record, distribution = _write_recorded_distribution(
                    self.root / f"wheel-{case}", extra_members=3, age_seconds=30
                )
                active_policy = [self.policy]
                with mock.patch.object(
                    binding_module,
                    "_current_time_ns",
                    side_effect=self._future_clock,
                ):
                    binding = self._binding(
                        distribution, policy_loader=lambda p=active_policy: p[0]
                    )
                    with scoped_installed_framework_distribution_observations():
                        binding.require_unchanged()
                        member = dist_root / "literate_ai/ordinary.py"
                        if case == "same_length_overwrite":
                            member.write_bytes(b"modified\n")
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                binding.require_unchanged()
                            self.assertEqual(
                                ex.exception.code, "standard_binding.changed"
                            )
                        elif case == "replace_file":
                            staged = dist_root / "literate_ai/ordinary.tmp"
                            staged.write_bytes(b"replaced!\n")
                            staged.replace(member)
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                binding.require_unchanged()
                            self.assertEqual(
                                ex.exception.code, "standard_binding.changed"
                            )
                        elif case == "symlink_member":
                            if os.name == "nt":
                                self.skipTest("symlink creation requires POSIX")
                            backing = dist_root / "backing.py"
                            member.rename(backing)
                            member.symlink_to(backing)
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                self._observe(distribution)
                            self.assertEqual(
                                ex.exception.code,
                                "standard_binding.distribution_payload_unsafe",
                            )
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                binding.require_unchanged()
                            self.assertEqual(
                                ex.exception.code, "standard_binding.changed"
                            )
                        elif case == "delete_member":
                            member.unlink()
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                self._observe(distribution)
                            self.assertEqual(
                                ex.exception.code,
                                "standard_binding.distribution_payload_unavailable",
                            )
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                binding.require_unchanged()
                            self.assertEqual(
                                ex.exception.code, "standard_binding.changed"
                            )
                        elif case == "redirect_parent_dir":
                            if os.name == "nt":
                                self.skipTest("symlink creation requires POSIX")
                            adapters_dir = dist_root / "literate_ai/adapters"
                            moved = dist_root / "moved_adapters"
                            shutil.copytree(adapters_dir, moved)
                            shutil.rmtree(adapters_dir)
                            adapters_dir.symlink_to(moved)
                            (moved / "mod_00.py").write_bytes(b"# tampered\n")
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                binding.require_unchanged()
                            self.assertEqual(
                                ex.exception.code, "standard_binding.changed"
                            )
                        elif case == "record_edit":
                            extra = dist_root / "literate_ai/extra.py"
                            extra.write_bytes(b"extra = 1\n")
                            record.write_bytes(
                                record.read_bytes() + b"literate_ai/extra.py,,\n"
                            )
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                binding.require_unchanged()
                            self.assertEqual(
                                ex.exception.code, "standard_binding.changed"
                            )
                        elif case == "editable_direct_url":
                            (
                                dist_root
                                / "literate_ai-0.0.0.dist-info/direct_url.json"
                            ).write_text(
                                json.dumps(
                                    {
                                        "url": "file:///src",
                                        "dir_info": {"editable": True},
                                    }
                                ),
                                encoding="utf-8",
                            )
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                self._observe(distribution)
                            self.assertEqual(
                                ex.exception.code,
                                "standard_binding.distribution_editable",
                            )
                        elif case == "policy_drift":
                            active_policy[0] = replace(
                                self.policy,
                                policy_id=self.policy.policy_id + "-drifted",
                            )
                            with self.assertRaises(StandardLifecycleBindingError) as ex:
                                binding.require_unchanged()
                            self.assertEqual(
                                ex.exception.code, "standard_binding.changed"
                            )


class ScopedRetainedSdkRuntimeTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.policy = load_current_standard_lifecycle_policy()

    def _build_runtime_fixture(self, name: str, *, age_seconds: int | None = None):
        base = self.root / name
        dist_root, _record, distribution = _write_recorded_distribution(
            base / "wheel", extra_members=8, age_seconds=age_seconds
        )
        observed = observe_installed_framework_distribution(
            distribution_finder=lambda _name: (distribution,)
        )
        driver = StandardProjectLifecycleDriver(
            policy_identity=self.policy.identity,
            framework_distribution_identity=observed.identity,
        )
        binding = resolve_standard_project_lifecycle_driver(
            driver,
            distribution_observer=lambda: observe_installed_framework_distribution(
                distribution_finder=lambda _name: (distribution,)
            ),
            policy_loader=lambda: self.policy,
        )

        project_root = base / "project"
        (project_root / "src").mkdir(parents=True)
        project_manifest = project_root / "literate.project.json"
        project_manifest.write_text(
            json.dumps({"schema": "literate-ai/project@2", "project_id": "demo"})
            + "\n",
            encoding="utf-8",
        )
        source_file = project_root / "src/main.txt"
        source_file.write_bytes(b"original\n")
        lock_identity = canonical_identity(f"lock-{name}")
        sdk_policy = RetainedProjectSdkSelectionPolicy(
            (
                RetainedProjectSdkSelectionBinding(
                    lock_identity,
                    canonical_identity(f"selection-{name}"),
                    canonical_identity(f"snapshot-{name}"),
                    "vendor/lib",
                ),
            )
        )
        sdk_policy_file = project_root / "sdk-policy.json"
        sdk_policy_file.write_bytes(canonical_json_bytes(sdk_policy.to_dict()))
        if age_seconds is not None:
            old_ns = time.time_ns() - age_seconds * 1_000_000_000
            for path in (project_manifest, source_file, sdk_policy_file):
                os.utime(path, ns=(old_ns, old_ns))

        manifest = discover_retained_project_inputs(
            project_root,
            {"src": "source", "sdk-policy.json": "sdk-policy"},
            RetainedProjectLimits(64, 65536, 1048576),
        )
        plan = SimpleNamespace(
            identity=canonical_identity(f"plan-{name}"),
            component_locks=(lock_identity,),
            standard_binding_identity=canonical_identity(
                binding.trust_binding.to_dict()
            ),
        )
        project = SimpleNamespace(
            root=project_root,
            manifest_path=project_manifest,
        )
        lock = SimpleNamespace(identity=lock_identity, nodes=())
        state = {
            "plan": plan,
            "plan_calls": 0,
            "project_manifest_digest": hashlib.sha256(
                project_manifest.read_bytes()
            ).hexdigest(),
        }

        def current_plan():
            state["plan_calls"] += 1
            verify_retained_project_inputs(project_root, manifest)
            if (
                hashlib.sha256(project_manifest.read_bytes()).hexdigest()
                != state["project_manifest_digest"]
            ):
                return SimpleNamespace(
                    identity=canonical_identity("changed-manifest"),
                    component_locks=(lock_identity,),
                    standard_binding_identity=plan.standard_binding_identity,
                )
            return state["plan"]

        runtime = RetainedProjectSdkRuntime(
            project,
            binding,
            manifest,
            plan,
            component_locks=(lock,),
            current_plan=current_plan,
            cache_root=base / "cache",
            store=FileSystemCAS(base / "cas"),
            environment={},
        )
        return SimpleNamespace(
            runtime=runtime,
            state=state,
            dist_root=dist_root,
            project_root=project_root,
            project_manifest=project_manifest,
            source_file=source_file,
            sdk_policy_file=sdk_policy_file,
            binding=binding,
            plan=plan,
            lock_identity=lock_identity,
        )

    def test_scoped_runtime_eliminates_redundant_current_plan_and_wheel_hashes(
        self,
    ) -> None:
        fixture = self._build_runtime_fixture("reuse", age_seconds=30)
        fixture.state["plan_calls"] = 0
        future_ns = time.time_ns() + 30_000_000_000
        member_count = 6 + 8
        with (
            mock.patch.object(
                binding_module, "_current_time_ns", return_value=future_ns
            ),
            mock.patch.object(
                binding_module,
                "_read_stable_member_observed",
                wraps=binding_module._read_stable_member_observed,
            ) as read_member,
        ):
            with scoped_retained_sdk_observations():
                for _ in range(8):
                    fixture.runtime.require_current()
                    revocations = fixture.runtime.current_revocations()
                    self.assertEqual(revocations, fixture.runtime.revocations)
        # 16 currentness checks executed only 1 current_plan() call and 1 full
        # wheel hash pass (instead of 16 current_plan calls and 16 wheel passes).
        self.assertEqual(fixture.state["plan_calls"], 1)
        self.assertEqual(read_member.call_count, member_count)

    def test_scoped_runtime_fails_closed_on_mutations_revocations_and_invalidation(
        self,
    ) -> None:
        cases = (
            "source_racy_same_length",
            "source_non_racy_same_length",
            "source_replaced",
            "source_symlinked",
            "source_deleted",
            "sdk_policy_mutated",
            "project_manifest_mutated",
            "wheel_member_mutated",
            "revocation_updated",
            "owner_drift",
            "custody_drift",
            "explicit_invalidation_plan_change",
        )
        for case in cases:
            with self.subTest(case=case):
                aged = case != "source_racy_same_length"
                fixture = self._build_runtime_fixture(
                    f"mutate-{case}", age_seconds=30 if aged else None
                )
                clock_ctx = (
                    mock.patch.object(
                        binding_module,
                        "_current_time_ns",
                        return_value=time.time_ns() + 30_000_000_000,
                    )
                    if aged
                    else mock.patch.object(
                        binding_module, "_current_time_ns", wraps=time.time_ns
                    )
                )
                with clock_ctx:
                    fixture.state["plan_calls"] = 0
                    with scoped_retained_sdk_observations():
                        fixture.runtime.require_current()
                        self.assertEqual(fixture.state["plan_calls"], 1)

                        if case in {
                            "source_racy_same_length",
                            "source_non_racy_same_length",
                        }:
                            fixture.source_file.write_bytes(b"modified\n")
                            with self.assertRaises(ValueError):
                                fixture.runtime.require_current()
                            self.assertEqual(fixture.state["plan_calls"], 2)
                        elif case == "source_replaced":
                            staged = fixture.project_root / "src/staged.txt"
                            staged.write_bytes(b"replaced\n")
                            staged.replace(fixture.source_file)
                            with self.assertRaises(ValueError):
                                fixture.runtime.require_current()
                            self.assertEqual(fixture.state["plan_calls"], 2)
                        elif case == "source_symlinked":
                            if os.name == "nt":
                                self.skipTest("symlink creation requires POSIX")
                            target = fixture.project_root / "target.txt"
                            fixture.source_file.rename(target)
                            fixture.source_file.symlink_to(target)
                            with self.assertRaises(ValueError):
                                fixture.runtime.require_current()
                            self.assertEqual(fixture.state["plan_calls"], 2)
                        elif case == "source_deleted":
                            fixture.source_file.unlink()
                            with self.assertRaises((OSError, ValueError)):
                                fixture.runtime.require_current()
                            self.assertEqual(fixture.state["plan_calls"], 2)
                        elif case == "sdk_policy_mutated":
                            fixture.sdk_policy_file.write_bytes(
                                fixture.sdk_policy_file.read_bytes() + b" "
                            )
                            with self.assertRaises(ValueError):
                                fixture.runtime.require_current()
                            self.assertEqual(fixture.state["plan_calls"], 2)
                        elif case == "project_manifest_mutated":
                            fixture.project_manifest.write_text(
                                json.dumps(
                                    {
                                        "schema": "literate-ai/project@2",
                                        "project_id": "tampered",
                                    }
                                )
                                + "\n",
                                encoding="utf-8",
                            )
                            with self.assertRaises(AuthorizationError):
                                fixture.runtime.require_current()
                            self.assertEqual(fixture.state["plan_calls"], 2)
                        elif case == "wheel_member_mutated":
                            (fixture.dist_root / "literate_ai/ordinary.py").write_bytes(
                                b"tampered\n"
                            )
                            with self.assertRaises(StandardLifecycleBindingError):
                                fixture.runtime.require_current()
                        elif case == "revocation_updated":
                            fixture.runtime.revocations = (
                                fixture.runtime.revocations.revoke(
                                    "grant-1",
                                    actor="operator",
                                    reason="revoke active grant",
                                )
                            )
                            live = fixture.runtime.current_revocations()
                            self.assertEqual(len(live.entries), 1)
                            self.assertEqual(
                                live.entries[0].authorization_id, "grant-1"
                            )
                            # Revocation change forces fresh current_plan recheck too.
                            self.assertEqual(fixture.state["plan_calls"], 2)
                        elif case == "owner_drift":
                            owner = SimpleNamespace(
                                require_unchanged=mock.Mock(
                                    side_effect=ValueError("owner-drifted")
                                )
                            )
                            fixture.runtime.owners = (owner,)
                            with self.assertRaisesRegex(ValueError, "owner-drifted"):
                                fixture.runtime.require_current()
                        elif case == "custody_drift":
                            fixture.runtime.receiver_context = SimpleNamespace(
                                require_custody_current=mock.Mock(
                                    side_effect=AuthorizationError("custody-lost")
                                )
                            )
                            with self.assertRaises(AuthorizationError):
                                fixture.runtime.require_current()
                        elif case == "explicit_invalidation_plan_change":
                            fixture.state["plan"] = SimpleNamespace(
                                identity=canonical_identity("plan-mutated"),
                                component_locks=(fixture.lock_identity,),
                                standard_binding_identity=(
                                    fixture.plan.standard_binding_identity
                                ),
                            )
                            invalidate_retained_sdk_observations(
                                fixture.runtime._session_id
                            )
                            with self.assertRaises(AuthorizationError):
                                fixture.runtime.require_current()
                            self.assertEqual(fixture.state["plan_calls"], 2)

    def test_independent_runtime_operations_do_not_leak_state(self) -> None:
        fixture = self._build_runtime_fixture("isolated", age_seconds=30)
        future_ns = time.time_ns() + 30_000_000_000
        with mock.patch.object(
            binding_module, "_current_time_ns", return_value=future_ns
        ):
            fixture.state["plan_calls"] = 0
            # Unscoped calls always re-run current_plan.
            fixture.runtime.require_current()
            fixture.runtime.require_current()
            self.assertEqual(fixture.state["plan_calls"], 2)

            # Scope 1 reuses within itself, isolated nested scope runs fresh.
            fixture.state["plan_calls"] = 0
            with scoped_retained_sdk_observations():
                fixture.runtime.require_current()
                fixture.runtime.require_current()
                with scoped_retained_sdk_observations(isolated=True):
                    fixture.runtime.require_current()
                    fixture.runtime.require_current()
                fixture.runtime.require_current()
            self.assertEqual(fixture.state["plan_calls"], 2)

            # Scope 2 starts completely fresh after Scope 1 exited.
            fixture.state["plan_calls"] = 0
            with scoped_retained_sdk_observations():
                fixture.runtime.require_current()
            self.assertEqual(fixture.state["plan_calls"], 1)

    def test_multi_service_consumer_revocation_reuses_plan_and_checks_live_revocation(
        self,
    ) -> None:
        fixture = self._build_runtime_fixture("consumer", age_seconds=30)
        revision = canonical_identity("component-revision")
        now = datetime.now(UTC)
        request = BuildRequest(
            effective_revision_digest=revision.uri,
            source_bundle_digest=canonical_identity("source-bundle").uri,
            builder_id="retained-command:test",
            toolchain_digest=canonical_identity("toolchain").uri,
            sandbox_profile=SecurityProfile.CONSTRAINED,
            requested_privileges=("execute-native-sdk",),
            allowed_outputs=("outputs/scale.txt",),
        )
        grant = BuildAuthorization(
            authorization_id="retained-sdk:test:1",
            classification_digest=canonical_identity("runtime").uri,
            request_digest=canonical_identity(request.to_dict()).uri,
            effective_revision_digest=revision.uri,
            actor="standard-retained-project",
            reason="Test multi-service authorization",
            profile=SecurityProfile.CONSTRAINED,
            privileges=("execute-native-sdk",),
            issued_at=now - timedelta(seconds=5),
            expires_at=now + timedelta(minutes=5),
        )
        consumer = object.__new__(NativeSdkConsumerInputs)
        consumer.require_unchanged = lambda: None
        services = []
        for idx in range(3):
            service = SimpleNamespace(revocations=fixture.runtime.current_revocations)
            item_binding = SimpleNamespace(
                identity=canonical_identity(f"sdk-input-{idx}"),
                build=SimpleNamespace(
                    selection=SimpleNamespace(component_revision=revision)
                ),
            )
            services.append((service, item_binding))
        consumer._inputs = tuple(services)

        future_ns = time.time_ns() + 30_000_000_000
        with mock.patch.object(
            binding_module, "_current_time_ns", return_value=future_ns
        ):
            fixture.state["plan_calls"] = 0
            evidence = consumer.require_execution_authorized(
                revision, request, grant, now=now
            )
            self.assertEqual(len(evidence), 3)
            # Three services in one sweep only ran current_plan() once.
            self.assertEqual(fixture.state["plan_calls"], 1)

            # Revoking the grant immediately fails closed on the next sweep.
            fixture.runtime.revocations = fixture.runtime.revocations.revoke(
                grant.authorization_id,
                actor="operator",
                reason="stop execution",
            )
            with self.assertRaises(AuthorizationError):
                consumer.require_execution_authorized(revision, request, grant, now=now)


if __name__ == "__main__":
    unittest.main()
