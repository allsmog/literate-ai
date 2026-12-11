"""Critical fail-closed attribution, conflict, tamper, and receipt controls."""

from __future__ import annotations

import copy
import unittest

from literate_ai.adapters.collaboration_providers import (
    create_cli_surface_adapter,
    create_hosted_web_surface_adapter,
    create_unsupported_surface_adapter,
)
from literate_ai.application.collaboration import (
    BoundaryEnforcementPolicy,
    CollaborationError,
    ObservationSyncStream,
    RequirementRevisionLedger,
    assemble_scoped_context_package,
    confirm_work_association,
    create_collaboration_handoff,
    create_heuristic_drift_request,
    derive_checkpoint_identity,
    detect_assumption_mismatches,
    record_per_run_receipt,
    validate_artifact_acceptance_boundary,
    validate_authenticated_run,
    validate_context_delivery,
    verify_per_run_receipt,
)
from literate_ai.application.collaboration_authentication import (
    CollaborationSigningCredential,
    sign_membership_mapping_payload,
)
from literate_ai.contracts import (
    AcceptanceDisposition,
    AgentRunRecord,
    AssociationStatus,
    AuthenticatedMembershipMapping,
    CostBasisStatus,
    EnforcementBoundaryKind,
    EvidenceSourceKind,
    EvidenceVisibility,
    ExactArtifactRef,
    MemberPermission,
    PerRunRevisionReceipt,
    ProviderSurfaceKind,
    RunObservationEvent,
    RunReceiptState,
    SharedWorkReference,
    SurfaceCoverageLevel,
    WorkRecordState,
    WorkspaceMember,
    canonical_identity,
)


def _cid(name: str):
    return canonical_identity({"fixture": name})


class CollaborationFailClosedControlsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = _cid("ws-critical")
        self.project = _cid("proj-critical")
        self.repo = _cid("repo-critical")
        self.issuer_cred = CollaborationSigningCredential(_cid("issuer"), b"I" * 32)
        self.receipt_cred = CollaborationSigningCredential(_cid("receipt"), b"R" * 32)
        self.cli_collector_cred = CollaborationSigningCredential(
            _cid("collector-cli"), b"C" * 32
        )
        self.web_collector_cred = CollaborationSigningCredential(
            _cid("collector-web"), b"W" * 32
        )
        self.cli_adapter = create_cli_surface_adapter(
            provider_id="provider-cli",
            collector_credential=self.cli_collector_cred,
            source_id="src-cli",
        )
        self.web_adapter = create_hosted_web_surface_adapter(
            provider_id="provider-web",
            collector_credential=self.web_collector_cred,
            source_id="src-web",
            supports_checkpoint_confirm=False,
        )
        self.alice = WorkspaceMember(
            workspace_identity=self.ws,
            member_identity=_cid("alice"),
            display_handle="alice",
            permissions=(
                MemberPermission.ACCEPT_OUTCOME,
                MemberPermission.CONFIRM_ASSOCIATION,
                MemberPermission.CONTROL_RUN,
                MemberPermission.READ_EVIDENCE,
                MemberPermission.REVISE_INTENT,
            ),
            revoked=False,
            enrollment_provenance_identity=_cid("enroll-alice"),
        )
        self.bob = WorkspaceMember(
            workspace_identity=self.ws,
            member_identity=_cid("bob"),
            display_handle="bob",
            permissions=(MemberPermission.READ_EVIDENCE,),
            revoked=False,
            enrollment_provenance_identity=_cid("enroll-bob"),
        )
        self.conn_alice = _cid("conn-alice")
        self.mapping_alice = self._make_mapping(
            member_id=self.alice.member_identity,
            provider_id="provider-cli",
            provider_account_id="cli-acct-alice",
            connection_id=self.conn_alice,
            collector_id=self.cli_adapter.collector_identity,
        )
        self.work_ref = SharedWorkReference(
            project_identity=self.project,
            repository_identity=self.repo,
            work_item_id="work-101",
            association_status=AssociationStatus.CONFIRMED,
            confirmed_by_member_identity=self.alice.member_identity,
        )
        self.run_alice = AgentRunRecord(
            run_identity=_cid("run-alice"),
            workspace_identity=self.ws,
            work_reference=self.work_ref,
            provider_id="provider-cli",
            surface=ProviderSurfaceKind.CLI,
            connection_identity=self.conn_alice,
            collector_identity=self.cli_adapter.collector_identity,
            provider_account_id="cli-acct-alice",
            membership_mapping_identity=self.mapping_alice.identity,
            run_initiator_member_identity=self.alice.member_identity,
            work_owner_member_identity=self.bob.member_identity,
            service_actor_identity=_cid("svc-bot"),
            outcome_approver_member_identity=None,
            capability_report_identity=self.cli_adapter.capability.identity,
            cost_basis_status=CostBasisStatus.UNKNOWN,
            measured_cost_micro_usd=None,
            started_at_ms=10_000,
        )
        self.artifact = ExactArtifactRef(
            repository_identity=self.repo,
            artifact_path="src/retry.py",
            content_identity=_cid("blob-retry-v1"),
            custody_reference="git-blob:" + "1" * 40,
            commit_sha="1" * 40,
        )

    def _make_mapping(
        self,
        *,
        member_id,
        provider_id: str,
        provider_account_id: str,
        connection_id,
        collector_id,
        revoked: bool = False,
        issued_at_ms: int = 1_000,
        expires_at_ms: int = 100_000,
        cred: CollaborationSigningCredential | None = None,
    ) -> AuthenticatedMembershipMapping:
        signer = cred or self.issuer_cred
        unsigned = {
            "schema": AuthenticatedMembershipMapping.SCHEMA,
            "workspace_identity": self.ws.uri,
            "member_identity": member_id.uri,
            "provider_id": provider_id,
            "provider_account_id": provider_account_id,
            "connection_identity": connection_id.uri,
            "collector_identity": collector_id.uri,
            "issuer_identity": signer.principal_identity.uri,
            "issued_at_ms": issued_at_ms,
            "expires_at_ms": expires_at_ms,
            "revoked": revoked,
        }
        return AuthenticatedMembershipMapping(
            workspace_identity=self.ws,
            member_identity=member_id,
            provider_id=provider_id,
            provider_account_id=provider_account_id,
            connection_identity=connection_id,
            collector_identity=collector_id,
            issuer_identity=signer.principal_identity,
            issued_at_ms=issued_at_ms,
            expires_at_ms=expires_at_ms,
            revoked=revoked,
            attestation_signature=sign_membership_mapping_payload(unsigned, signer),
        )

    def test_membership_spoofing_wrong_issuer_tamper_revocation_and_expiry_refuse(
        self,
    ) -> None:
        # Valid run passes.
        validate_authenticated_run(
            self.run_alice,
            self.alice,
            self.mapping_alice,
            self.cli_adapter.capability,
            issuer_credential=self.issuer_cred,
            now_ms=20_000,
        )

        # Forged signature fails closed.
        forged_dict = copy.deepcopy(self.mapping_alice.to_dict())
        forged_dict["attestation_signature"] = "0" * 64
        forged_mapping = AuthenticatedMembershipMapping.from_dict(forged_dict)
        with self.assertRaises(CollaborationError) as ctx:
            validate_authenticated_run(
                self.run_alice,
                self.alice,
                forged_mapping,
                self.cli_adapter.capability,
                issuer_credential=self.issuer_cred,
                now_ms=20_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.membership_spoofed")

        # Wrong issuer credential fails closed.
        rogue_cred = CollaborationSigningCredential(_cid("rogue"), b"X" * 32)
        with self.assertRaises(CollaborationError) as ctx:
            validate_authenticated_run(
                self.run_alice,
                self.alice,
                self.mapping_alice,
                self.cli_adapter.capability,
                issuer_credential=rogue_cred,
                now_ms=20_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.membership_spoofed")

        # Spoofing another member as run_initiator fails closed.
        spoofed_run = AgentRunRecord.from_dict(
            {
                **self.run_alice.to_dict(),
                "run_initiator_member_identity": self.bob.member_identity.uri,
            }
        )
        with self.assertRaises(CollaborationError) as ctx:
            validate_authenticated_run(
                spoofed_run,
                self.alice,
                self.mapping_alice,
                self.cli_adapter.capability,
                issuer_credential=self.issuer_cred,
                now_ms=20_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.membership_spoofed")

        # Expired mapping fails closed.
        with self.assertRaises(CollaborationError) as ctx:
            validate_authenticated_run(
                self.run_alice,
                self.alice,
                self.mapping_alice,
                self.cli_adapter.capability,
                issuer_credential=self.issuer_cred,
                now_ms=200_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.membership_expired")

        # Revoked member fails closed.
        revoked_alice = WorkspaceMember.from_dict(
            {**self.alice.to_dict(), "revoked": True}
        )
        with self.assertRaises(CollaborationError) as ctx:
            validate_authenticated_run(
                self.run_alice,
                revoked_alice,
                self.mapping_alice,
                self.cli_adapter.capability,
                issuer_credential=self.issuer_cred,
                now_ms=20_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.membership_revoked")

    def test_ambiguous_work_association_refused_until_authorized_confirmation(
        self,
    ) -> None:
        proposed = SharedWorkReference(
            project_identity=self.project,
            repository_identity=self.repo,
            work_item_id="work-101",
            association_status=AssociationStatus.PROPOSED_AMBIGUOUS,
            confirmed_by_member_identity=None,
        )
        ambiguous_run = AgentRunRecord.from_dict(
            {**self.run_alice.to_dict(), "work_reference": proposed.to_dict()}
        )
        with self.assertRaises(CollaborationError) as ctx:
            validate_authenticated_run(
                ambiguous_run,
                self.alice,
                self.mapping_alice,
                self.cli_adapter.capability,
                issuer_credential=self.issuer_cred,
                now_ms=20_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.ambiguous_association")

        # Bob lacks confirm-association permission.
        with self.assertRaises(CollaborationError) as ctx:
            confirm_work_association(proposed, self.bob)
        self.assertEqual(ctx.exception.code, "collaboration.permission_denied")

        # Alice confirms association explicitly.
        confirmed = confirm_work_association(proposed, self.alice)
        self.assertEqual(confirmed.association_status, AssociationStatus.CONFIRMED)
        self.assertEqual(
            confirmed.confirmed_by_member_identity, self.alice.member_identity
        )

    def test_observation_sync_rejects_tamper_and_event_id_or_sequence_conflicts(
        self,
    ) -> None:
        stream = ObservationSyncStream()
        ev1 = self.cli_adapter.emit_observation(
            event_id="ev-1",
            run_identity=self.run_alice.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="initial finding",
            observed_at_ms=20_000,
            artifact_refs=(self.artifact,),
        )
        ack1 = stream.ingest_batch(
            self.cli_adapter.source_id,
            self.cli_adapter.collector_identity,
            (ev1,),
            collector_credential=self.cli_collector_cred,
            synced_at_ms=21_000,
        )
        self.assertEqual(ack1.accepted_event_ids, ("ev-1",))
        self.assertEqual(ack1.missing_sequence_ranges, ())

        # Tampered summary breaks provenance signature.
        tampered = RunObservationEvent.from_dict(
            {**ev1.to_dict(), "summary": "tampered finding"}
        )
        with self.assertRaises(CollaborationError) as ctx:
            stream.ingest_batch(
                self.cli_adapter.source_id,
                self.cli_adapter.collector_identity,
                (tampered,),
                collector_credential=self.cli_collector_cred,
                synced_at_ms=22_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.provenance_tampered")

        # Conflicting payload signed with the same event_id refuses.
        conflicting = self.cli_adapter.emit_observation(
            event_id="ev-1",
            run_identity=self.run_alice.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="different body reusing ev-1",
            observed_at_ms=23_000,
            sequence_override=2,
        )
        with self.assertRaises(CollaborationError) as ctx:
            stream.ingest_batch(
                self.cli_adapter.source_id,
                self.cli_adapter.collector_identity,
                (conflicting,),
                collector_credential=self.cli_collector_cred,
                synced_at_ms=24_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.event_id_conflict")

        # Conflicting event_id claiming an already-occupied sequence refuses.
        seq_conflict = self.cli_adapter.emit_observation(
            event_id="ev-different",
            run_identity=self.run_alice.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="trying to overwrite seq 1",
            observed_at_ms=25_000,
            sequence_override=1,
        )
        with self.assertRaises(CollaborationError) as ctx:
            stream.ingest_batch(
                self.cli_adapter.source_id,
                self.cli_adapter.collector_identity,
                (seq_conflict,),
                collector_credential=self.cli_collector_cred,
                synced_at_ms=26_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.sequence_conflict")

    def test_revision_ledger_enforces_optimistic_concurrency_and_permissions(
        self,
    ) -> None:
        ledger = RequirementRevisionLedger(self.ws, "work-101")
        # Unauthorized approver (Bob) refused.
        with self.assertRaises(CollaborationError) as ctx:
            ledger.approve_revision(
                expected_prior_revision_identity=None,
                author=self.bob,
                approver=self.bob,
                decision_owner=self.alice,
                objective="Objective v1",
                acceptance_criteria=("crit-1",),
                constraints=(),
                dependencies=(),
                assigned_run_identities=(self.run_alice.run_identity,),
                evidence_identities=(),
                approved_at_ms=30_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.permission_denied")

        # Unapproved state (finding/proposal) refused.
        with self.assertRaises(CollaborationError) as ctx:
            ledger.approve_revision(
                expected_prior_revision_identity=None,
                author=self.alice,
                approver=self.alice,
                decision_owner=self.alice,
                objective="Objective v1",
                acceptance_criteria=("crit-1",),
                constraints=(),
                dependencies=(),
                assigned_run_identities=(self.run_alice.run_identity,),
                evidence_identities=(),
                approved_at_ms=30_000,
                proposed_state=WorkRecordState.FINDING,
            )
        self.assertEqual(ctx.exception.code, "collaboration.unapproved_state")

        rev1 = ledger.approve_revision(
            expected_prior_revision_identity=None,
            author=self.alice,
            approver=self.alice,
            decision_owner=self.alice,
            objective="Objective v1",
            acceptance_criteria=("crit-1",),
            constraints=(),
            dependencies=(),
            assigned_run_identities=(self.run_alice.run_identity,),
            evidence_identities=(),
            approved_at_ms=30_000,
        )
        rev2 = ledger.approve_revision(
            expected_prior_revision_identity=rev1.identity,
            author=self.alice,
            approver=self.alice,
            decision_owner=self.alice,
            objective="Objective v2",
            acceptance_criteria=("crit-2",),
            constraints=("bounded-retry",),
            dependencies=(),
            assigned_run_identities=(self.run_alice.run_identity,),
            evidence_identities=(),
            approved_at_ms=31_000,
        )
        self.assertEqual(rev2.revision_number, 2)

        # Concurrent edit against stale rev1 refuses.
        with self.assertRaises(CollaborationError) as ctx:
            ledger.approve_revision(
                expected_prior_revision_identity=rev1.identity,
                author=self.alice,
                approver=self.alice,
                decision_owner=self.alice,
                objective="Concurrent stale edit",
                acceptance_criteria=("crit-stale",),
                constraints=(),
                dependencies=(),
                assigned_run_identities=(self.run_alice.run_identity,),
                evidence_identities=(),
                approved_at_ms=32_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.revision_conflict")

    def test_cross_member_restricted_summary_and_transcript_refusals(self) -> None:
        ledger = RequirementRevisionLedger(self.ws, "work-101")
        rev1 = ledger.approve_revision(
            expected_prior_revision_identity=None,
            author=self.alice,
            approver=self.alice,
            decision_owner=self.alice,
            objective="Protected context test",
            acceptance_criteria=("crit-1",),
            constraints=(),
            dependencies=(),
            assigned_run_identities=(self.run_alice.run_identity,),
            evidence_identities=(),
            approved_at_ms=30_000,
        )
        public_ev = self.cli_adapter.emit_observation(
            event_id="ev-pub",
            run_identity=self.run_alice.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="public observation",
            observed_at_ms=31_000,
        )
        restricted_ev = self.cli_adapter.emit_observation(
            event_id="ev-restricted",
            run_identity=self.run_alice.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="alice-only restricted security note",
            observed_at_ms=32_000,
            visibility=EvidenceVisibility.RESTRICTED,
            allowed_member_identities=(self.alice.member_identity,),
        )
        transcript_ev = self.cli_adapter.emit_observation(
            event_id="ev-transcript",
            run_identity=self.run_alice.run_identity,
            evidence_source=EvidenceSourceKind.AGENT_STATEMENT,
            record_state=WorkRecordState.FINDING,
            summary="full provider transcript",
            observed_at_ms=33_000,
            contains_full_transcript=True,
        )

        # Bob's filtered package omits both restricted and transcript events.
        pkg_bob = assemble_scoped_context_package(
            target_run=self.run_alice,
            target_member=self.bob,
            requirement_revision=rev1,
            candidate_events=(public_ev, restricted_ev, transcript_ev),
            assembled_at_ms=34_000,
        )
        self.assertEqual(pkg_bob.included_evidence_identities, (public_ev.identity,))
        self.assertEqual(pkg_bob.omitted_restricted_evidence_count, 2)
        self.assertFalse(pkg_bob.inherits_restricted_visibility)
        self.assertFalse(pkg_bob.includes_full_transcripts)

        # Explicit request for Alice's restricted evidence by Bob fails closed.
        with self.assertRaises(CollaborationError) as ctx:
            assemble_scoped_context_package(
                target_run=self.run_alice,
                target_member=self.bob,
                requirement_revision=rev1,
                candidate_events=(public_ev, restricted_ev),
                assembled_at_ms=34_000,
                explicit_requested_evidence_identities=(restricted_ev.identity,),
            )
        self.assertEqual(ctx.exception.code, "collaboration.restricted_summary_leak")

        # Workspace-visible derived summary refuses restricted inclusion even for Alice.
        with self.assertRaises(CollaborationError) as ctx:
            assemble_scoped_context_package(
                target_run=self.run_alice,
                target_member=self.alice,
                requirement_revision=rev1,
                candidate_events=(restricted_ev,),
                assembled_at_ms=34_000,
                explicit_requested_evidence_identities=(restricted_ev.identity,),
                allow_restricted_inclusion=False,
            )
        self.assertEqual(ctx.exception.code, "collaboration.restricted_summary_leak")

        # Transcript request without READ_TRANSCRIPTS permission fails closed.
        with self.assertRaises(CollaborationError) as ctx:
            assemble_scoped_context_package(
                target_run=self.run_alice,
                target_member=self.alice,
                requirement_revision=rev1,
                candidate_events=(transcript_ev,),
                assembled_at_ms=34_000,
                explicit_requested_evidence_identities=(transcript_ev.identity,),
            )
        self.assertEqual(
            ctx.exception.code, "collaboration.transcript_permission_denied"
        )

        # Delivery recheck catches revoked member after assembly.
        revoked_bob = WorkspaceMember.from_dict({**self.bob.to_dict(), "revoked": True})
        with self.assertRaises(CollaborationError) as ctx:
            validate_context_delivery(
                pkg_bob, revoked_bob, {public_ev.identity: public_ev}
            )
        self.assertEqual(ctx.exception.code, "collaboration.permission_denied")

        # Handoff refuses restricted evidence inaccessible to Bob.
        with self.assertRaises(CollaborationError) as ctx:
            create_collaboration_handoff(
                from_run=self.run_alice,
                from_member=self.alice,
                to_member=self.bob,
                requirement_revision=rev1,
                evidence_events=(restricted_ev,),
                established_findings=("found-issue",),
                accepted_constraints=(),
                remaining_uncertainty=("pending",),
                created_at_ms=35_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.restricted_summary_leak")

    def test_unauthorized_control_unsupported_surface_and_receipt_tamper_refuse(
        self,
    ) -> None:
        ledger = RequirementRevisionLedger(self.ws, "work-101")
        rev1 = ledger.approve_revision(
            expected_prior_revision_identity=None,
            author=self.alice,
            approver=self.alice,
            decision_owner=self.alice,
            objective="Receipt verification test",
            acceptance_criteria=("crit-1",),
            constraints=(),
            dependencies=(),
            assigned_run_identities=(self.run_alice.run_identity,),
            evidence_identities=(),
            approved_at_ms=30_000,
        )

        # Bob lacks CONTROL_RUN permission.
        with self.assertRaises(CollaborationError) as ctx:
            record_per_run_receipt(
                run=self.run_alice,
                requirement_revision=rev1,
                capability=self.cli_adapter.capability,
                actor=self.bob,
                state=RunReceiptState.DELIVERED,
                receipt_credential=self.receipt_cred,
                recorded_at_ms=40_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.permission_denied")

        # Unsupported control on hosted surface without checkpoint-confirm refuses.
        mapping_web = self._make_mapping(
            member_id=self.alice.member_identity,
            provider_id="provider-web",
            provider_account_id="web-acct-alice",
            connection_id=_cid("conn-web"),
            collector_id=self.web_adapter.collector_identity,
        )
        run_web = AgentRunRecord.from_dict(
            {
                **self.run_alice.to_dict(),
                "run_identity": _cid("run-web").uri,
                "provider_id": "provider-web",
                "surface": ProviderSurfaceKind.HOSTED.value,
                "connection_identity": _cid("conn-web").uri,
                "collector_identity": self.web_adapter.collector_identity.uri,
                "provider_account_id": "web-acct-alice",
                "membership_mapping_identity": mapping_web.identity.uri,
                "capability_report_identity": self.web_adapter.capability.identity.uri,
            }
        )
        cp = derive_checkpoint_identity(
            run_identity=run_web.run_identity,
            requirement_revision_identity=rev1.identity,
            checkpoint_label="cp-unsupported",
            recorded_at_ms=41_000,
        )
        with self.assertRaises(CollaborationError) as ctx:
            record_per_run_receipt(
                run=run_web,
                requirement_revision=rev1,
                capability=self.web_adapter.capability,
                actor=self.alice,
                state=RunReceiptState.APPLICATION_CONFIRMED,
                receipt_credential=self.receipt_cred,
                recorded_at_ms=41_000,
                checkpoint_identity=cp,
            )
        self.assertEqual(ctx.exception.code, "collaboration.unsupported_control")

        # Unsupported/disconnected surface cannot emit observations or perform controls.
        unsupported = create_unsupported_surface_adapter(
            provider_id="provider-legacy",
            surface=ProviderSurfaceKind.DESKTOP,
            collector_credential=self.cli_collector_cred,
            source_id="src-legacy",
            disconnected=True,
            coverage=SurfaceCoverageLevel.UNSUPPORTED,
        )
        with self.assertRaises(CollaborationError) as ctx:
            unsupported.emit_observation(
                event_id="ev-bad",
                run_identity=self.run_alice.run_identity,
                evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
                record_state=WorkRecordState.FINDING,
                summary="should not emit",
                observed_at_ms=41_500,
            )
        self.assertEqual(ctx.exception.code, "collaboration.surface_unavailable")

        # Valid signed receipt verifies, then tampered receipt fails closed.
        cp_cli = derive_checkpoint_identity(
            run_identity=self.run_alice.run_identity,
            requirement_revision_identity=rev1.identity,
            checkpoint_label="cp-cli-1",
            recorded_at_ms=42_000,
        )
        receipt = record_per_run_receipt(
            run=self.run_alice,
            requirement_revision=rev1,
            capability=self.cli_adapter.capability,
            actor=self.alice,
            state=RunReceiptState.APPLICATION_CONFIRMED,
            receipt_credential=self.receipt_cred,
            recorded_at_ms=42_000,
            checkpoint_identity=cp_cli,
        )
        verify_per_run_receipt(
            receipt,
            run=self.run_alice,
            requirement_revision=rev1,
            capability=self.cli_adapter.capability,
            receipt_credential=self.receipt_cred,
        )
        tampered = PerRunRevisionReceipt.from_dict(
            {**receipt.to_dict(), "recorded_at_ms": 99_999}
        )
        with self.assertRaises(CollaborationError) as ctx:
            verify_per_run_receipt(
                tampered,
                run=self.run_alice,
                requirement_revision=rev1,
                capability=self.cli_adapter.capability,
                receipt_credential=self.receipt_cred,
            )
        self.assertEqual(ctx.exception.code, "collaboration.receipt_tampered")

    def test_boundary_stale_evidence_heuristic_auto_hold_and_disproved_outcome(
        self,
    ) -> None:
        ledger = RequirementRevisionLedger(self.ws, "work-101")
        rev1 = ledger.approve_revision(
            expected_prior_revision_identity=None,
            author=self.alice,
            approver=self.alice,
            decision_owner=self.alice,
            objective="v1",
            acceptance_criteria=("crit-1",),
            constraints=(),
            dependencies=(),
            assigned_run_identities=(self.run_alice.run_identity,),
            evidence_identities=(),
            approved_at_ms=30_000,
        )
        rev2 = ledger.approve_revision(
            expected_prior_revision_identity=rev1.identity,
            author=self.alice,
            approver=self.alice,
            decision_owner=self.alice,
            objective="v2",
            acceptance_criteria=("crit-2",),
            constraints=(),
            dependencies=(),
            assigned_run_identities=(self.run_alice.run_identity,),
            evidence_identities=(),
            approved_at_ms=35_000,
        )
        ev1 = self.cli_adapter.emit_observation(
            event_id="ev-a1",
            run_identity=self.run_alice.run_identity,
            evidence_source=EvidenceSourceKind.EXTERNAL_TEST_RESULT,
            record_state=WorkRecordState.FINDING,
            summary="test passed on v1",
            observed_at_ms=32_000,
            artifact_refs=(self.artifact,),
            assumptions=("retry-policy=automatic",),
        )
        ev2 = self.web_adapter.emit_observation(
            event_id="ev-b1",
            run_identity=_cid("run-bob"),
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="manual recovery in worker",
            observed_at_ms=33_000,
            artifact_refs=(
                ExactArtifactRef(
                    repository_identity=self.repo,
                    artifact_path="src/worker.py",
                    content_identity=_cid("blob-worker"),
                    custody_reference="git-blob:" + "2" * 40,
                ),
            ),
            assumptions=("retry-policy=manual-recovery",),
        )
        creds = {
            self.cli_adapter.collector_identity: self.cli_collector_cred,
            self.web_adapter.collector_identity: self.web_collector_cred,
        }
        strict_policy = BoundaryEnforcementPolicy(
            policy_identity=_cid("pol-strict"),
            boundary=EnforcementBoundaryKind.MERGE,
            require_current_coverage=True,
            allow_automatic_hold=True,
            enforcement_point_supported=True,
        )

        # Stale evidence against rev2 refuses.
        stale = validate_artifact_acceptance_boundary(
            requirement_revision=rev2,
            artifact_refs=(self.artifact,),
            evidence_events=(ev1,),
            evidence_requirement_revision_identity=rev1.identity,
            policy=strict_policy,
            approver=self.alice,
            checked_at_ms=40_000,
            outcome_notes="Attempted merge with stale rev1 evidence",
            collector_credentials=creds,
        )
        self.assertEqual(
            stale.disposition, AcceptanceDisposition.REFUSED_STALE_EVIDENCE
        )

        # Heuristic concern stays REVIEW_REQUESTED even with request_auto_hold=True.
        heuristic = create_heuristic_drift_request(
            rev2,
            assumption_key="timeout-style",
            observed_values=("short", "long"),
            artifact_refs=(self.artifact,),
            evidence_event_ids=("ev-a1",),
        )
        heuristic_check = validate_artifact_acceptance_boundary(
            requirement_revision=rev2,
            artifact_refs=(self.artifact,),
            evidence_events=(ev1,),
            evidence_requirement_revision_identity=rev2.identity,
            policy=strict_policy,
            approver=self.alice,
            checked_at_ms=41_000,
            outcome_notes="Heuristic drift concern",
            collector_credentials=creds,
            mismatch_candidates=(heuristic,),
            request_auto_hold=True,
        )
        self.assertEqual(
            heuristic_check.disposition, AcceptanceDisposition.REVIEW_REQUESTED
        )

        # Deterministic conflict auto-holds ONLY when policy + actor + gate allow.
        mismatches = detect_assumption_mismatches(
            rev2, (ev1, ev2), policy_allows_auto_hold=True
        )
        self.assertEqual(len(mismatches), 1)
        held = validate_artifact_acceptance_boundary(
            requirement_revision=rev2,
            artifact_refs=(self.artifact,),
            evidence_events=(ev1, ev2),
            evidence_requirement_revision_identity=rev2.identity,
            policy=strict_policy,
            approver=self.alice,
            checked_at_ms=42_000,
            outcome_notes="Held due to deterministic retry-policy mismatch",
            collector_credentials=creds,
            mismatch_candidates=mismatches,
            request_auto_hold=True,
        )
        self.assertEqual(held.disposition, AcceptanceDisposition.HELD)

        # Unsupported enforcement point refuses auto-hold.
        unsupported_policy = BoundaryEnforcementPolicy(
            policy_identity=_cid("pol-no-enforce"),
            boundary=EnforcementBoundaryKind.RELEASE,
            require_current_coverage=True,
            allow_automatic_hold=True,
            enforcement_point_supported=False,
        )
        refused_hold = validate_artifact_acceptance_boundary(
            requirement_revision=rev2,
            artifact_refs=(self.artifact,),
            evidence_events=(ev1, ev2),
            evidence_requirement_revision_identity=rev2.identity,
            policy=unsupported_policy,
            approver=self.alice,
            checked_at_ms=43_000,
            outcome_notes="Enforcement point unsupported",
            collector_credentials=creds,
            mismatch_candidates=mismatches,
            request_auto_hold=True,
        )
        self.assertEqual(
            refused_hold.disposition, AcceptanceDisposition.REFUSED_UNAUTHORIZED
        )

        # Investigation / disproved approach is a legitimate accepted outcome.
        disproved = validate_artifact_acceptance_boundary(
            requirement_revision=rev2,
            artifact_refs=(self.artifact,),
            evidence_events=(ev1,),
            evidence_requirement_revision_identity=rev2.identity,
            policy=strict_policy,
            approver=self.alice,
            checked_at_ms=44_000,
            outcome_notes=(
                "Investigation disproved speculative cache optimization; no PR needed"
            ),
            collector_credentials=creds,
        )
        self.assertEqual(disproved.disposition, AcceptanceDisposition.ACCEPTED)


if __name__ == "__main__":
    unittest.main()
