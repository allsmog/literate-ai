"""Tree-aware retained-unit PACKAGE worker envelope round-trip and refusal controls."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from literate_ai.adapters.action_capabilities import ActionWorkerCapabilities
from literate_ai.adapters.action_dispatch_wire import (
    ActionDispatchDeadline,
    ActionWireError,
    record_identity,
)
from literate_ai.adapters.action_retained_unit_package_worker import (
    INPUT_SCHEMA,
    MAX_RETAINED_PACKAGE_INTENT_BYTES,
    RESULT_SCHEMA,
    VERIFICATION_INPUT_SCHEMA,
    VERIFICATION_RESULT_SCHEMA,
    ConfiguredRetainedUnitPackageWorker,
    retained_unit_package_action,
    retained_unit_package_input,
    retained_unit_verification_input,
)
from literate_ai.adapters.retained_original_unit_evidence import (
    OriginalRetainedUnitEvidence,
)
from literate_ai.adapters.retained_unit_verification import (
    RetainedUnitVerificationSelection,
)
from literate_ai.application.action_dag_scheduler import (
    LifecycleActionDispatchRequest,
    LifecycleActionKind,
    LifecycleActionNode,
    LifecycleActionWorker,
)
from literate_ai.contracts import (
    BlobRef,
    ContentIdentity,
    canonical_identity,
)
from literate_ai.contracts.executable_components.packages import PackagePlan
from literate_ai.contracts.execution_dispatch import (
    ExecutionWorker,
    ExecutionWorkerKind,
)
from literate_ai.storage.cas import BlobIntegrityError, FileSystemCAS, StorageError


def _sha(label: str) -> ContentIdentity:
    return canonical_identity({"worker-envelope-fixture": label})


def _remote_worker() -> ExecutionWorker:
    return ExecutionWorker(
        "freebsd-pkg-worker",
        ExecutionWorkerKind.SSH,
        endpoint="builder@127.0.0.1",
        workspace="/var/tmp/retained-unit-worker",
    )


def _worker_capabilities(
    worker: ExecutionWorker, package_profile: ContentIdentity
) -> ActionWorkerCapabilities:
    return ActionWorkerCapabilities(
        request_identity=_sha("cap-req"),
        worker_identity=worker.identity,
        receiver_identity=_sha("receiver"),
        python_identity=_sha("python"),
        python_version=(3, 12, 0),
        actions=(LifecycleActionKind.PACKAGE,),
        source_handoff=("filesystem-cas",),
        observed_at=datetime.now(UTC),
        package_profile=package_profile,
    )


def _fresh_deadline(seconds: int = 300) -> ActionDispatchDeadline:
    return ActionDispatchDeadline(datetime.now(UTC) + timedelta(seconds=seconds))


def _seed_cas_roots(cas: FileSystemCAS, request_doc: dict) -> dict[str, BlobRef]:
    return {
        "execution_request": cas.put_manifest(
            request_doc, media_type="application/json"
        ),
        "retained_receipt": cas.put_manifest(
            {"fixture": "receipt"}, media_type="application/json"
        ),
        "planning_evidence": cas.put_manifest(
            {"fixture": "planning-evidence"}, media_type="application/json"
        ),
        "accepted_run_evidence": cas.put_manifest(
            {"fixture": "accepted-run-evidence"}, media_type="application/json"
        ),
        "link_proof": cas.put_manifest(
            {"fixture": "link-proof"}, media_type="application/json"
        ),
        "result_index": cas.put_manifest(
            {"fixture": "result-index"}, media_type="application/json"
        ),
        "original_verification_proof": cas.put_manifest(
            {"fixture": "original-verification-proof"}, media_type="application/json"
        ),
    }


def _make_dispatch_request(
    worker: ExecutionWorker,
    catalog_identity: ContentIdentity,
    plan_identity: ContentIdentity,
    input_bytes: bytes,
    deadline: ActionDispatchDeadline,
) -> tuple[LifecycleActionDispatchRequest, dict[ContentIdentity, bytes]]:
    input_id = record_identity(input_bytes)
    action = retained_unit_package_action(plan_identity, worker.worker_id, input_id)
    dispatch = LifecycleActionDispatchRequest(
        _sha("schedule"),
        action,
        LifecycleActionWorker(
            worker.worker_id, worker.identity, catalog_identity, _sha("worker-obs")
        ),
        0,
        (),
        deadline.identity,
        (input_id,),
    )
    return dispatch, {input_id: input_bytes}


class RetainedUnitPackageWorkerEnvelopeTests(unittest.TestCase):
    def test_construction_envelope_roundtrip_verifies_cas_roots_and_stays_isolated(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cas = FileSystemCAS(Path(tmp) / "cas")
            worker = _remote_worker()
            catalog_id = _sha("catalog")
            plan_id = _sha("retained-plan")
            reg_id = _sha("registration")
            deadline = _fresh_deadline()

            exec_request = {
                "authority_mode": "retained-project",
                "operation": "execute",
                "retained_plan_identity": plan_id.uri,
                "worker_selection_identity": _sha("worker-sel").uri,
                "policy_identity": _sha("policy").uri,
                "native_tool_observations_identity": _sha("tools").uri,
                "requires_host_execution_authorization": True,
                "release_authorized": False,
            }
            roots = _seed_cas_roots(cas, exec_request)
            auth_id = ContentIdentity.parse_uri(roots["execution_request"].identity)
            input_bytes = retained_unit_package_input(exec_request)

            # Distinct envelope family cannot decode as legacy file-only PackagePlan.
            self.assertEqual(json.loads(input_bytes)["schema"], INPUT_SCHEMA)
            with self.assertRaises(ValueError):
                PackagePlan.from_dict(json.loads(input_bytes))

            received_contexts = []

            def run_retained(context):
                received_contexts.append(context)
                context.require_current()
                return {
                    "authorization_identity": auth_id.uri,
                    "execution_request": roots["execution_request"].to_dict(),
                    "retained_plan_identity": plan_id.uri,
                    "retained_receipt_identity": roots["retained_receipt"].identity,
                    "planning_evidence": roots["planning_evidence"].to_dict(),
                    "accepted_run_evidence": roots["accepted_run_evidence"].to_dict(),
                    "link_proof": roots["link_proof"].to_dict(),
                    "set_plan_identity": _sha("set-plan").uri,
                    "result_index": roots["result_index"].to_dict(),
                    "archive_bytes": 4096,
                    "unit_count": 2,
                    "custody_root": str(cas.root),
                    "workspace": "/should-not-leak-on-wire",
                    "admitted": True,
                    "native_verified": True,
                    "release_authorized": False,
                }

            configured = ConfiguredRetainedUnitPackageWorker(
                worker=worker,
                catalog_identity=catalog_id,
                retained_plan_identity=plan_id,
                registration_identity=reg_id,
                execution_authorization=auth_id,
                execution_request_bytes=input_bytes,
                run_retained=run_retained,
                require_current=lambda: None,
            )
            capabilities = _worker_capabilities(worker, configured.identity)
            dispatch, records = _make_dispatch_request(
                worker, catalog_id, plan_id, input_bytes, deadline
            )
            response_bytes = configured.execute(
                dispatch,
                deadline,
                records,
                expected_worker_identity=worker.identity,
                cas=cas,
                admission_guard=lambda: None,
                capability_identity=capabilities.capability_identity,
                measure_capability=lambda: capabilities,
            )
            self.assertEqual(len(received_contexts), 1)
            payload = json.loads(response_bytes)
            self.assertEqual(payload["schema"], RESULT_SCHEMA)
            self.assertEqual(payload["request_identity"], dispatch.identity.uri)
            self.assertEqual(payload["registration_identity"], reg_id.uri)
            self.assertIs(payload["admitted"], False)
            self.assertIs(payload["release_authorized"], False)
            execution = payload["execution"]
            self.assertEqual(
                execution["retained_receipt"], roots["retained_receipt"].to_dict()
            )
            self.assertEqual(execution["result_index"], roots["result_index"].to_dict())
            self.assertEqual(execution["archive_bytes"], 4096)
            self.assertEqual(execution["unit_count"], 2)
            # Host filesystem paths are stripped from the data-only wire assertion.
            self.assertNotIn("custody_root", execution)
            self.assertNotIn("workspace", execution)

    def test_verification_envelope_roundtrip_with_original_evidence_proof(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cas = FileSystemCAS(Path(tmp) / "cas")
            worker = _remote_worker()
            catalog_id = _sha("catalog")
            plan_id = _sha("retained-plan")
            reg_id = _sha("registration")
            deadline = _fresh_deadline()

            result_ref = cas.put_manifest(
                {"fixture": "original-result-index"}, media_type="application/json"
            )
            orig_exec_req = cas.put_manifest(
                {"fixture": "original-exec-request"}, media_type="application/json"
            )
            orig_receipt = cas.put_manifest(
                {"fixture": "original-receipt"}, media_type="application/json"
            )
            orig_plan_ev = cas.put_manifest(
                {"fixture": "original-planning-ev"}, media_type="application/json"
            )
            orig_run_ev = cas.put_manifest(
                {"fixture": "original-run-ev"}, media_type="application/json"
            )
            orig_link = cas.put_manifest(
                {"fixture": "original-link-proof"}, media_type="application/json"
            )
            original_evidence = OriginalRetainedUnitEvidence(
                retained_plan_identity=plan_id,
                worker_identity=worker.identity,
                execution_request=orig_exec_req,
                retained_receipt=orig_receipt,
                planning_evidence=orig_plan_ev,
                accepted_run_evidence=orig_run_ev,
                link_proof=orig_link,
                result_index=result_ref,
            )
            selection = RetainedUnitVerificationSelection(
                result=result_ref,
                custody_identity=_sha("source-custody"),
                original_evidence=original_evidence,
            )
            verify_request = {
                "authority_mode": "retained-project",
                "operation": "verify",
                "retained_plan_identity": plan_id.uri,
                "worker_selection_identity": _sha("worker-sel").uri,
                "policy_identity": _sha("policy").uri,
                "native_tool_observations_identity": _sha("tools").uri,
                "requires_host_execution_authorization": True,
                "release_authorized": False,
                **selection.to_dict(),
            }
            roots = _seed_cas_roots(cas, verify_request)
            roots["result_index"] = result_ref
            auth_id = ContentIdentity.parse_uri(roots["execution_request"].identity)
            input_bytes = retained_unit_verification_input(verify_request)
            self.assertEqual(
                json.loads(input_bytes)["schema"], VERIFICATION_INPUT_SCHEMA
            )

            def run_verify(context):
                context.require_current()
                return {
                    "operation": "verify",
                    "authorization_identity": auth_id.uri,
                    "execution_request": roots["execution_request"].to_dict(),
                    "retained_plan_identity": plan_id.uri,
                    "retained_receipt_identity": roots["retained_receipt"].identity,
                    "planning_evidence": roots["planning_evidence"].to_dict(),
                    "accepted_run_evidence": roots["accepted_run_evidence"].to_dict(),
                    "link_proof": roots["link_proof"].to_dict(),
                    "set_plan_identity": _sha("set-plan").uri,
                    "result_index": result_ref.to_dict(),
                    "verified_result_index": result_ref.to_dict(),
                    "original_verification_proof": roots[
                        "original_verification_proof"
                    ].to_dict(),
                    "archive_bytes": 2048,
                    "unit_count": 2,
                    "admitted": True,
                    "native_verified": True,
                    "release_authorized": False,
                }

            configured = ConfiguredRetainedUnitPackageWorker(
                worker=worker,
                catalog_identity=catalog_id,
                retained_plan_identity=plan_id,
                registration_identity=reg_id,
                execution_authorization=auth_id,
                execution_request_bytes=input_bytes,
                run_retained=run_verify,
                require_current=lambda: None,
                verification_selection=selection,
            )
            capabilities = _worker_capabilities(worker, configured.identity)
            dispatch, records = _make_dispatch_request(
                worker, catalog_id, plan_id, input_bytes, deadline
            )
            response_bytes = configured.execute(
                dispatch,
                deadline,
                records,
                expected_worker_identity=worker.identity,
                cas=cas,
                admission_guard=lambda: None,
                capability_identity=capabilities.capability_identity,
                measure_capability=lambda: capabilities,
            )
            payload = json.loads(response_bytes)
            self.assertEqual(payload["schema"], VERIFICATION_RESULT_SCHEMA)
            self.assertEqual(payload["execution"]["operation"], "verify")
            self.assertEqual(
                payload["execution"]["verified_result_index"], result_ref.to_dict()
            )
            self.assertEqual(
                payload["execution"]["original_verification_proof"],
                roots["original_verification_proof"].to_dict(),
            )

            # Verification callback returning wrong verified_result_index refuses!
            wrong_ref = cas.put_manifest({"wrong": True}, media_type="application/json")
            bad_worker = replace(
                configured,
                run_retained=lambda ctx: {
                    **run_verify(ctx),
                    "verified_result_index": wrong_ref.to_dict(),
                },
            )
            with self.assertRaisesRegex(
                ValueError, "original-result-verification-required"
            ):
                bad_worker.execute(
                    dispatch,
                    deadline,
                    records,
                    expected_worker_identity=worker.identity,
                    cas=cas,
                    admission_guard=lambda: None,
                    capability_identity=capabilities.capability_identity,
                    measure_capability=lambda: capabilities,
                )

    def test_worker_envelope_refusal_controls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cas = FileSystemCAS(Path(tmp) / "cas")
            worker = _remote_worker()
            catalog_id = _sha("catalog")
            plan_id = _sha("retained-plan")
            reg_id = _sha("registration")
            deadline = _fresh_deadline()

            exec_request = {
                "authority_mode": "retained-project",
                "operation": "execute",
                "retained_plan_identity": plan_id.uri,
                "worker_selection_identity": _sha("worker-sel").uri,
                "policy_identity": _sha("policy").uri,
                "native_tool_observations_identity": _sha("tools").uri,
                "requires_host_execution_authorization": True,
                "release_authorized": False,
            }
            roots = _seed_cas_roots(cas, exec_request)
            auth_id = ContentIdentity.parse_uri(roots["execution_request"].identity)
            input_bytes = retained_unit_package_input(exec_request)

            # 1. Oversized intent refused before dispatch.
            with self.assertRaisesRegex(ValueError, "bounded-worker-intent-required"):
                retained_unit_package_input(
                    {"pad": "x" * MAX_RETAINED_PACKAGE_INTENT_BYTES}
                )

            # 2. Local (non-remote) worker refused at registration.
            local_worker = ExecutionWorker("local-host", ExecutionWorkerKind.LOCAL)
            with self.assertRaisesRegex(
                TypeError, "private-package-registration-required"
            ):
                ConfiguredRetainedUnitPackageWorker(
                    worker=local_worker,
                    catalog_identity=catalog_id,
                    retained_plan_identity=plan_id,
                    registration_identity=reg_id,
                    execution_authorization=auth_id,
                    execution_request_bytes=input_bytes,
                    run_retained=lambda ctx: {},
                    require_current=lambda: None,
                )

            # 3. Verification input with wrong operation or release_authorized=True.
            with self.assertRaisesRegex(
                ValueError, "explicit-verification-intent-required"
            ):
                retained_unit_verification_input(
                    {**exec_request, "operation": "execute"}
                )

            callback_calls = 0

            def good_result(_ctx):
                nonlocal callback_calls
                callback_calls += 1
                return {
                    "authorization_identity": auth_id.uri,
                    "execution_request": roots["execution_request"].to_dict(),
                    "retained_plan_identity": plan_id.uri,
                    "retained_receipt_identity": roots["retained_receipt"].identity,
                    "planning_evidence": roots["planning_evidence"].to_dict(),
                    "accepted_run_evidence": roots["accepted_run_evidence"].to_dict(),
                    "link_proof": roots["link_proof"].to_dict(),
                    "set_plan_identity": _sha("set-plan").uri,
                    "result_index": roots["result_index"].to_dict(),
                    "archive_bytes": 1024,
                    "unit_count": 1,
                    "admitted": True,
                    "native_verified": True,
                    "release_authorized": False,
                }

            configured = ConfiguredRetainedUnitPackageWorker(
                worker=worker,
                catalog_identity=catalog_id,
                retained_plan_identity=plan_id,
                registration_identity=reg_id,
                execution_authorization=auth_id,
                execution_request_bytes=input_bytes,
                run_retained=good_result,
                require_current=lambda: None,
            )
            capabilities = _worker_capabilities(worker, configured.identity)
            cap_id = capabilities.capability_identity
            dispatch, records = _make_dispatch_request(
                worker, catalog_id, plan_id, input_bytes, deadline
            )

            # 4. Request mismatches refuse BEFORE invoking run_retained!
            wrong_action = LifecycleActionNode(
                dispatch.action.action_id,
                plan_id,
                LifecycleActionKind.TEST,
                record_identity(input_bytes),
                (),
                (worker.worker_id,),
            )
            mismatch_cases = [
                (
                    replace(
                        dispatch,
                        worker=replace(dispatch.worker, catalog_identity=_sha("other")),
                    ),
                    records,
                    worker.identity,
                ),
                (replace(dispatch, action=wrong_action), records, worker.identity),
                (
                    replace(dispatch, predecessor_result_identities=(_sha("pred"),)),
                    records,
                    worker.identity,
                ),
                (
                    dispatch,
                    {record_identity(input_bytes): b"tampered"},
                    worker.identity,
                ),
                (dispatch, records, _sha("other-worker")),
            ]
            for bad_dispatch, bad_records, bad_worker_id in mismatch_cases:
                with self.assertRaises(ActionWireError) as raised:
                    configured.execute(
                        bad_dispatch,
                        deadline,
                        bad_records,
                        expected_worker_identity=bad_worker_id,
                        cas=cas,
                        admission_guard=lambda: None,
                        capability_identity=cap_id,
                        measure_capability=lambda: capabilities,
                    )
                self.assertEqual(
                    raised.exception.code, "retained_unit_package.request_mismatch"
                )
            self.assertEqual(callback_calls, 0)

            # 5. Expired deadline, cancelled dispatch & revoked guards refuse early.
            expired = ActionDispatchDeadline(datetime.now(UTC) - timedelta(seconds=5))
            expired_dispatch, expired_records = _make_dispatch_request(
                worker, catalog_id, plan_id, input_bytes, expired
            )
            with self.assertRaises(ActionWireError) as raised:
                configured.execute(
                    expired_dispatch,
                    expired,
                    expired_records,
                    expected_worker_identity=worker.identity,
                    cas=cas,
                    admission_guard=lambda: None,
                    capability_identity=cap_id,
                    measure_capability=lambda: capabilities,
                )
            self.assertEqual(raised.exception.code, "action_wire.expired")
            self.assertEqual(callback_calls, 0)

            with self.assertRaises(ActionWireError) as raised:
                configured.execute(
                    dispatch,
                    deadline,
                    records,
                    expected_worker_identity=worker.identity,
                    cas=cas,
                    admission_guard=lambda: None,
                    capability_identity=cap_id,
                    measure_capability=lambda: capabilities,
                    cancelled=lambda: True,
                )
            self.assertEqual(raised.exception.code, "retained_unit_package.cancelled")
            self.assertEqual(callback_calls, 0)

            revoked = replace(
                configured,
                require_current=lambda: (_ for _ in ()).throw(
                    ActionWireError("retained.revoked", "owner stale")
                ),
            )
            with self.assertRaises(ActionWireError) as raised:
                revoked.execute(
                    dispatch,
                    deadline,
                    records,
                    expected_worker_identity=worker.identity,
                    cas=cas,
                    admission_guard=lambda: None,
                    capability_identity=cap_id,
                    measure_capability=lambda: capabilities,
                )
            self.assertEqual(raised.exception.code, "retained.revoked")
            self.assertEqual(callback_calls, 0)

            # 6. Post-callback tamper, incomplete admission, or release_authorized.
            for bad_patch in (
                {"admitted": False},
                {"native_verified": False},
                {"release_authorized": True},
                {"retained_plan_identity": _sha("other-plan").uri},
                {"authorization_identity": _sha("other-auth").uri},
            ):
                bad_cb = replace(
                    configured,
                    run_retained=lambda ctx, p=bad_patch: {**good_result(ctx), **p},
                )
                with self.assertRaisesRegex(
                    ValueError, "complete-native-execution-required"
                ):
                    bad_cb.execute(
                        dispatch,
                        deadline,
                        records,
                        expected_worker_identity=worker.identity,
                        cas=cas,
                        admission_guard=lambda: None,
                        capability_identity=cap_id,
                        measure_capability=lambda: capabilities,
                    )

            # 7. Missing or corrupted CAS root refuses before returning wire bytes!
            missing_ref = BlobRef("f" * 64, 16, media_type="application/json")
            missing_cb = replace(
                configured,
                run_retained=lambda ctx: {
                    **good_result(ctx),
                    "link_proof": missing_ref.to_dict(),
                },
            )
            with self.assertRaises(StorageError):
                missing_cb.execute(
                    dispatch,
                    deadline,
                    records,
                    expected_worker_identity=worker.identity,
                    cas=cas,
                    admission_guard=lambda: None,
                    capability_identity=cap_id,
                    measure_capability=lambda: capabilities,
                )

            link_path = cas.path_for(roots["link_proof"])
            orig_bytes = link_path.read_bytes()
            link_path.write_bytes(b" " * len(orig_bytes))
            try:
                with self.assertRaises(BlobIntegrityError):
                    configured.execute(
                        dispatch,
                        deadline,
                        records,
                        expected_worker_identity=worker.identity,
                        cas=cas,
                        admission_guard=lambda: None,
                        capability_identity=cap_id,
                        measure_capability=lambda: capabilities,
                    )
            finally:
                link_path.write_bytes(orig_bytes)

            # 8. Post-execution custody revocation (admission_guard fails after run).
            guard_checks = 0

            def fail_after_run():
                nonlocal guard_checks
                guard_checks += 1
                if guard_checks >= 3:
                    raise ActionWireError("retained.custody_changed", "custody drifted")

            with self.assertRaises(ActionWireError) as raised:
                configured.execute(
                    dispatch,
                    deadline,
                    records,
                    expected_worker_identity=worker.identity,
                    cas=cas,
                    admission_guard=fail_after_run,
                    capability_identity=cap_id,
                    measure_capability=lambda: capabilities,
                )
            self.assertEqual(raised.exception.code, "retained.custody_changed")

            # 9. Capability drift (wrong capability_identity) refuses before callback!
            with self.assertRaisesRegex(ValueError, "capability-changed"):
                configured.execute(
                    dispatch,
                    deadline,
                    records,
                    expected_worker_identity=worker.identity,
                    cas=cas,
                    admission_guard=lambda: None,
                    capability_identity=_sha("stale-capability"),
                    measure_capability=lambda: capabilities,
                )


if __name__ == "__main__":
    unittest.main()
