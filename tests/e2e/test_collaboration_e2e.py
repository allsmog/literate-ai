"""End-to-end ADR 0065 qualification scenarios across members, surfaces, and apps."""

from __future__ import annotations

import unittest

from literate_ai.adapters.collaboration_providers import (
    ReferenceCollaborationApplication,
    create_cli_surface_adapter,
    create_hosted_web_surface_adapter,
    create_mcp_gateway_surface_adapter,
    create_unsupported_surface_adapter,
)
from literate_ai.application.collaboration import (
    BoundaryEnforcementPolicy,
    CollaborationError,
    validate_authenticated_run,
)
from literate_ai.application.collaboration_authentication import (
    CollaborationSigningCredential,
)
from literate_ai.contracts import (
    AcceptanceDisposition,
    AgentRunRecord,
    AssociationStatus,
    CostBasisStatus,
    EnforcementBoundaryKind,
    EvidenceSourceKind,
    EvidenceVisibility,
    ExactArtifactRef,
    MemberPermission,
    MismatchKind,
    ProviderSurfaceKind,
    RunReceiptState,
    SharedWorkReference,
    SurfaceCoverageLevel,
    WorkRecordState,
    canonical_identity,
)


def _cid(label: str):
    return canonical_identity({"e2e": label})


class CrossProviderCollaborationE2ETests(unittest.TestCase):
    def test_two_members_two_surfaces_full_adr_0065_qualification_journey(self) -> None:
        ws = _cid("workspace-shared-stream")
        project = _cid("project-payments")
        repo = _cid("repo-payments")
        work_item_id = "work-retry-alignment-321"

        app = ReferenceCollaborationApplication(
            workspace_identity=ws,
            issuer_credential=CollaborationSigningCredential(
                _cid("app-issuer"), b"A" * 32
            ),
            receipt_credential=CollaborationSigningCredential(
                _cid("app-receipt"), b"B" * 32
            ),
        )

        # Enroll two teammates with distinct, independent permissions.
        alice_id = _cid("member-alice")
        bob_id = _cid("member-bob")
        approver_id = _cid("member-approver")
        service_actor_id = _cid("service-ci-bot")

        app.enroll_member(
            member_identity=alice_id,
            display_handle="alice",
            permissions=(
                MemberPermission.CONFIRM_ASSOCIATION,
                MemberPermission.CONTROL_RUN,
                MemberPermission.READ_EVIDENCE,
                MemberPermission.REVISE_INTENT,
            ),
            enrollment_provenance_identity=_cid("enroll-alice"),
        )
        app.enroll_member(
            member_identity=bob_id,
            display_handle="bob",
            permissions=(MemberPermission.READ_EVIDENCE,),
            enrollment_provenance_identity=_cid("enroll-bob"),
        )
        app.enroll_member(
            member_identity=approver_id,
            display_handle="carol-approver",
            permissions=(
                MemberPermission.ACCEPT_OUTCOME,
                MemberPermission.CONTROL_RUN,
                MemberPermission.READ_EVIDENCE,
                MemberPermission.REVISE_INTENT,
            ),
            enrollment_provenance_identity=_cid("enroll-carol"),
        )

        # Two supported surfaces + one disconnected/unsupported surface.
        cli_adapter = create_cli_surface_adapter(
            provider_id="provider-cli",
            collector_credential=CollaborationSigningCredential(
                _cid("collector-alice-cli"), b"1" * 32
            ),
            source_id="src-alice-cli",
        )
        hosted_adapter = create_hosted_web_surface_adapter(
            provider_id="provider-hosted",
            collector_credential=CollaborationSigningCredential(
                _cid("collector-bob-hosted"), b"2" * 32
            ),
            source_id="src-bob-hosted",
            supports_checkpoint_confirm=False,
        )
        offline_adapter = create_unsupported_surface_adapter(
            provider_id="provider-offline-ide",
            surface=ProviderSurfaceKind.DESKTOP,
            collector_credential=CollaborationSigningCredential(
                _cid("collector-bob-offline"), b"3" * 32
            ),
            source_id="src-bob-offline",
            disconnected=True,
            coverage=SurfaceCoverageLevel.UNKNOWN,
        )

        mapping_alice = app.authorize_provider_connection(
            member_identity=alice_id,
            provider_id="provider-cli",
            provider_account_id="cli-user-alice-42",
            connection_identity=_cid("conn-alice-cli"),
            collector_credential=cli_adapter.collector_credential,
            issued_at_ms=1_000,
            expires_at_ms=900_000,
        )
        mapping_bob = app.authorize_provider_connection(
            member_identity=bob_id,
            provider_id="provider-hosted",
            provider_account_id="hosted-user-bob-77",
            connection_identity=_cid("conn-bob-hosted"),
            collector_credential=hosted_adapter.collector_credential,
            issued_at_ms=1_000,
            expires_at_ms=900_000,
        )
        mapping_bob_offline = app.authorize_provider_connection(
            member_identity=bob_id,
            provider_id="provider-offline-ide",
            provider_account_id="desktop-user-bob-77",
            connection_identity=_cid("conn-bob-offline"),
            collector_credential=offline_adapter.collector_credential,
            issued_at_ms=1_000,
            expires_at_ms=900_000,
        )

        # 1. Ambiguous semantic association refuses until explicitly confirmed.
        proposed_work = SharedWorkReference(
            project_identity=project,
            repository_identity=repo,
            work_item_id=work_item_id,
            association_status=AssociationStatus.PROPOSED_AMBIGUOUS,
            confirmed_by_member_identity=None,
            issue_ref="github#321",
            local_path_hint="/Users/alice/src/payments",
            hint_host_scope="alice-laptop",
            hint_collector_identity=cli_adapter.collector_identity,
        )
        run_alice_unconfirmed = AgentRunRecord(
            run_identity=_cid("run-alice-cli"),
            workspace_identity=ws,
            work_reference=proposed_work,
            provider_id="provider-cli",
            surface=ProviderSurfaceKind.CLI,
            connection_identity=mapping_alice.connection_identity,
            collector_identity=cli_adapter.collector_identity,
            provider_account_id="cli-user-alice-42",
            membership_mapping_identity=mapping_alice.identity,
            run_initiator_member_identity=alice_id,
            work_owner_member_identity=bob_id,
            service_actor_identity=service_actor_id,
            outcome_approver_member_identity=approver_id,
            capability_report_identity=cli_adapter.capability.identity,
            cost_basis_status=CostBasisStatus.MEASURED,
            measured_cost_micro_usd=42_000,
            started_at_ms=10_000,
        )
        with self.assertRaises(CollaborationError) as ctx:
            app.register_run(
                run_alice_unconfirmed,
                mapping=mapping_alice,
                capability=cli_adapter.capability,
                now_ms=10_500,
            )
        self.assertEqual(ctx.exception.code, "collaboration.ambiguous_association")

        confirmed_alice_work = app.confirm_work_reference(proposed_work, alice_id)
        confirmed_bob_work = SharedWorkReference(
            project_identity=project,
            repository_identity=repo,
            work_item_id=work_item_id,
            association_status=AssociationStatus.CONFIRMED,
            confirmed_by_member_identity=alice_id,
            issue_ref="github#321",
            local_path_hint="/srv/hosted/bob/payments",
            hint_host_scope="hosted-runner-9",
            hint_collector_identity=hosted_adapter.collector_identity,
        )
        self.assertEqual(
            confirmed_alice_work.canonical_work_identity,
            confirmed_bob_work.canonical_work_identity,
        )

        run_alice = AgentRunRecord.from_dict(
            {
                **run_alice_unconfirmed.to_dict(),
                "work_reference": confirmed_alice_work.to_dict(),
            }
        )
        run_bob = AgentRunRecord(
            run_identity=_cid("run-bob-hosted"),
            workspace_identity=ws,
            work_reference=confirmed_bob_work,
            provider_id="provider-hosted",
            surface=ProviderSurfaceKind.HOSTED,
            connection_identity=mapping_bob.connection_identity,
            collector_identity=hosted_adapter.collector_identity,
            provider_account_id="hosted-user-bob-77",
            membership_mapping_identity=mapping_bob.identity,
            run_initiator_member_identity=bob_id,
            work_owner_member_identity=bob_id,
            service_actor_identity=None,
            outcome_approver_member_identity=approver_id,
            capability_report_identity=hosted_adapter.capability.identity,
            cost_basis_status=CostBasisStatus.UNKNOWN,
            measured_cost_micro_usd=None,
            started_at_ms=11_000,
        )
        run_offline = AgentRunRecord(
            run_identity=_cid("run-bob-offline"),
            workspace_identity=ws,
            work_reference=confirmed_bob_work,
            provider_id="provider-offline-ide",
            surface=ProviderSurfaceKind.DESKTOP,
            connection_identity=mapping_bob_offline.connection_identity,
            collector_identity=offline_adapter.collector_identity,
            provider_account_id="desktop-user-bob-77",
            membership_mapping_identity=mapping_bob_offline.identity,
            run_initiator_member_identity=bob_id,
            work_owner_member_identity=bob_id,
            service_actor_identity=None,
            outcome_approver_member_identity=None,
            capability_report_identity=offline_adapter.capability.identity,
            cost_basis_status=CostBasisStatus.UNKNOWN,
            measured_cost_micro_usd=None,
            started_at_ms=11_500,
        )

        app.register_run(
            run_alice,
            mapping=mapping_alice,
            capability=cli_adapter.capability,
            now_ms=12_000,
        )
        app.register_run(
            run_bob,
            mapping=mapping_bob,
            capability=hosted_adapter.capability,
            now_ms=12_000,
        )
        app.register_run(
            run_offline,
            mapping=mapping_bob_offline,
            capability=offline_adapter.capability,
            now_ms=12_000,
        )

        # Approve initial Requirement Revision 1.
        rev1 = app.approve_requirement_revision(
            work_item_id=work_item_id,
            expected_prior_revision_identity=None,
            author_member_identity=alice_id,
            approver_member_identity=approver_id,
            decision_owner_member_identity=approver_id,
            objective="Implement payment settlement retry handling",
            acceptance_criteria=("client-and-worker-agree-on-retry-policy",),
            constraints=("no-duplicate-charges",),
            dependencies=("settlement-ledger@2",),
            assigned_run_identities=(
                run_alice.run_identity,
                run_bob.run_identity,
                run_offline.run_identity,
            ),
            evidence_identities=(),
            approved_at_ms=15_000,
        )

        # 2. Capture conflicting retry assumptions with exact artifacts.
        art_client = ExactArtifactRef(
            repository_identity=repo,
            artifact_path="src/client/retry.py",
            content_identity=_cid("blob-client-auto-retry"),
            custody_reference="git-blob:" + "a" * 40,
            commit_sha="a" * 40,
        )
        art_worker = ExactArtifactRef(
            repository_identity=repo,
            artifact_path="src/worker/recovery.py",
            content_identity=_cid("blob-worker-manual-recovery"),
            custody_reference="git-blob:" + "b" * 40,
            commit_sha="b" * 40,
        )

        ev_cli_1 = cli_adapter.emit_observation(
            event_id="ev-cli-1",
            run_identity=run_alice.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="Client implements automatic retries on timeout",
            observed_at_ms=20_000,
            artifact_refs=(art_client,),
            assumptions=("retry-policy=automatic",),
        )
        ev_cli_2 = cli_adapter.emit_observation(
            event_id="ev-cli-2",
            run_identity=run_alice.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="Restricted Alice local notes",
            observed_at_ms=21_000,
            visibility=EvidenceVisibility.RESTRICTED,
            allowed_member_identities=(alice_id,),
        )
        ev_bob_1 = hosted_adapter.emit_observation(
            event_id="ev-bob-1",
            run_identity=run_bob.run_identity,
            evidence_source=EvidenceSourceKind.COLLECTOR_OBSERVATION,
            record_state=WorkRecordState.FINDING,
            summary="Worker assumes manual operator recovery",
            observed_at_ms=22_000,
            artifact_refs=(art_worker,),
            assumptions=("retry-policy=manual-recovery",),
        )

        assert cli_adapter.queue is not None
        ack_cli_initial = app.ingest_observations(
            cli_adapter, cli_adapter.queue.pending_events(), synced_at_ms=23_000
        )
        self.assertEqual(ack_cli_initial.acknowledged_through_sequence, 2)
        self.assertEqual(cli_adapter.queue.pending_events(), ())
        ack_bob_initial = app.ingest_observations(
            hosted_adapter, (ev_bob_1,), synced_at_ms=23_500
        )
        self.assertEqual(ack_bob_initial.acknowledged_through_sequence, 1)

        view_v1 = app.shared_work_view(work_item_id)
        self.assertEqual(len(view_v1.mismatches), 1)
        mismatch = view_v1.mismatches[0]
        self.assertEqual(mismatch.mismatch_kind, MismatchKind.DETERMINISTIC_CONFLICT)
        self.assertEqual(mismatch.assumption_key, "retry-policy")
        self.assertEqual(mismatch.conflicting_values, ("automatic", "manual-recovery"))
        self.assertTrue(mismatch.review_required)
        self.assertEqual(
            {ref.artifact_path for ref in mismatch.artifact_refs},
            {"src/client/retry.py", "src/worker/recovery.py"},
        )
        self.assertIn(run_bob.run_identity, view_v1.unknown_cost_run_identities)
        self.assertIn(run_offline.run_identity, view_v1.unknown_cost_run_identities)
        self.assertNotIn(run_alice.run_identity, view_v1.unknown_cost_run_identities)

        # Authorized approver approves Requirement Revision 2 resolving the conflict.
        rev2 = app.approve_requirement_revision(
            work_item_id=work_item_id,
            expected_prior_revision_identity=rev1.identity,
            author_member_identity=alice_id,
            approver_member_identity=approver_id,
            decision_owner_member_identity=approver_id,
            objective="Standardize on manual-recovery with idempotency keys",
            acceptance_criteria=("manual-recovery-verified-across-client-and-worker",),
            constraints=("no-automatic-retry-on-settlement", "no-duplicate-charges"),
            dependencies=("settlement-ledger@2",),
            assigned_run_identities=(
                run_alice.run_identity,
                run_bob.run_identity,
                run_offline.run_identity,
            ),
            evidence_identities=(ev_cli_1.identity, ev_bob_1.identity),
            approved_at_ms=30_000,
        )
        self.assertEqual(rev2.revision_number, 2)

        # Concurrent edit against stale rev1 is refused.
        with self.assertRaises(CollaborationError) as ctx:
            app.approve_requirement_revision(
                work_item_id=work_item_id,
                expected_prior_revision_identity=rev1.identity,
                author_member_identity=alice_id,
                approver_member_identity=approver_id,
                decision_owner_member_identity=approver_id,
                objective="Stale competing revision",
                acceptance_criteria=("stale",),
                constraints=(),
                dependencies=(),
                assigned_run_identities=(run_alice.run_identity,),
                evidence_identities=(),
                approved_at_ms=30_500,
            )
        self.assertEqual(ctx.exception.code, "collaboration.revision_conflict")

        # 3. Record all distinct per-run receipt states across surfaces.
        _, r_pending = app.deliver_context_and_record_receipt(
            run_identity=run_alice.run_identity,
            work_item_id=work_item_id,
            actor_member_identity=approver_id,
            state=RunReceiptState.NOTIFICATION_PENDING,
            now_ms=31_000,
        )
        self.assertFalse(r_pending.incorporation_proven)
        self.assertFalse(r_pending.artifact_compliance_proven)

        pkg_alice, r_delivered_alice = app.deliver_context_and_record_receipt(
            run_identity=run_alice.run_identity,
            work_item_id=work_item_id,
            actor_member_identity=approver_id,
            state=RunReceiptState.DELIVERED,
            now_ms=32_000,
        )
        assert pkg_alice is not None
        self.assertTrue(pkg_alice.inherits_restricted_visibility)
        self.assertFalse(r_delivered_alice.incorporation_proven)
        self.assertFalse(r_delivered_alice.artifact_compliance_proven)

        _, r_confirmed_alice = app.deliver_context_and_record_receipt(
            run_identity=run_alice.run_identity,
            work_item_id=work_item_id,
            actor_member_identity=approver_id,
            state=RunReceiptState.APPLICATION_CONFIRMED,
            now_ms=33_000,
            checkpoint_label="alice-cli-rev2-checkpoint",
        )
        self.assertTrue(r_confirmed_alice.incorporation_proven)
        self.assertFalse(r_confirmed_alice.artifact_compliance_proven)
        self.assertIsNotNone(r_confirmed_alice.checkpoint_identity)

        # Bob's hosted surface delivers context (omitting Alice's restricted ev_cli_2)
        # and truthfully records APPLICATION_UNCONFIRMED (checkpoint unsupported).
        pkg_bob, r_unconfirmed_bob = app.deliver_context_and_record_receipt(
            run_identity=run_bob.run_identity,
            work_item_id=work_item_id,
            actor_member_identity=approver_id,
            state=RunReceiptState.APPLICATION_UNCONFIRMED,
            now_ms=34_000,
        )
        assert pkg_bob is not None
        self.assertEqual(pkg_bob.omitted_restricted_evidence_count, 1)
        self.assertNotIn(ev_cli_2.identity, pkg_bob.included_evidence_identities)
        self.assertFalse(r_unconfirmed_bob.incorporation_proven)

        # Offline desktop surface records OFFLINE and MANUAL_REFRESH_REQUIRED.
        _, r_offline = app.deliver_context_and_record_receipt(
            run_identity=run_offline.run_identity,
            work_item_id=work_item_id,
            actor_member_identity=approver_id,
            state=RunReceiptState.OFFLINE,
            now_ms=35_000,
        )
        self.assertIsNone(r_offline.control_used)
        self.assertFalse(r_offline.incorporation_proven)

        _, r_manual = app.deliver_context_and_record_receipt(
            run_identity=run_offline.run_identity,
            work_item_id=work_item_id,
            actor_member_identity=approver_id,
            state=RunReceiptState.MANUAL_REFRESH_REQUIRED,
            now_ms=36_000,
        )
        self.assertEqual(r_manual.state, RunReceiptState.MANUAL_REFRESH_REQUIRED)
        self.assertIsNone(r_manual.control_used)
        self.assertFalse(r_manual.incorporation_proven)

        # 4. Offline reconnect: replay ev-cli-2 + missing seq 3 gap + new seq 4.
        art_client_v2 = ExactArtifactRef(
            repository_identity=repo,
            artifact_path="src/client/retry.py",
            content_identity=_cid("blob-client-manual-v2"),
            custody_reference="git-blob:" + "c" * 40,
            commit_sha="c" * 40,
        )
        ev_cli_4 = cli_adapter.emit_observation(
            event_id="ev-cli-4",
            run_identity=run_alice.run_identity,
            evidence_source=EvidenceSourceKind.EXTERNAL_TEST_RESULT,
            record_state=WorkRecordState.FINDING,
            summary=(
                "Client updated to manual-recovery and verified by integration tests"
            ),
            observed_at_ms=40_000,
            artifact_refs=(art_client_v2,),
            assumptions=("retry-policy=manual-recovery",),
            sequence_override=4,
        )
        # Replay ev_cli_2 alongside ev_cli_4 on reconnect; seq 3 remains missing.
        reconnect_ack = app.ingest_observations(
            cli_adapter, (ev_cli_2, ev_cli_4), synced_at_ms=41_000
        )
        self.assertEqual(reconnect_ack.deduplicated_event_ids, ("ev-cli-2",))
        self.assertEqual(reconnect_ack.accepted_event_ids, ("ev-cli-4",))
        self.assertEqual(reconnect_ack.missing_sequence_ranges, ((3, 3),))
        self.assertEqual(reconnect_ack.acknowledged_through_sequence, 2)
        self.assertEqual(cli_adapter.queue.pending_events(), ())

        # Handoff from Alice to Bob retains uncertainty without claiming incorporation.
        handoff = app.create_handoff(
            from_run_identity=run_alice.run_identity,
            to_member_identity=bob_id,
            work_item_id=work_item_id,
            evidence_identities=(ev_cli_1.identity, ev_cli_4.identity),
            established_findings=("client-migrated-to-manual-recovery",),
            accepted_constraints=rev2.constraints,
            remaining_uncertainty=(
                "cli-source-sequence-3-gap-unobserved",
                "bob-hosted-run-incorporation-unconfirmed",
            ),
            created_at_ms=42_000,
        )
        self.assertFalse(handoff.claims_incorporation)
        self.assertIn(
            "cli-source-sequence-3-gap-unobserved", handoff.remaining_uncertainty
        )

        # 5. Artifact acceptance boundary check at MERGE boundary.
        merge_policy = BoundaryEnforcementPolicy(
            policy_identity=_cid("policy-merge-current"),
            boundary=EnforcementBoundaryKind.MERGE,
            require_current_coverage=True,
            allow_automatic_hold=True,
            enforcement_point_supported=True,
        )
        stale_attempt = app.check_artifact_boundary(
            work_item_id=work_item_id,
            artifact_refs=(art_client, art_worker),
            evidence_events=(ev_cli_1, ev_bob_1),
            evidence_requirement_revision_identity=rev1.identity,
            policy=merge_policy,
            approver_member_identity=approver_id,
            checked_at_ms=45_000,
            outcome_notes="Attempted merge using stale rev1 evidence",
        )
        self.assertEqual(
            stale_attempt.disposition, AcceptanceDisposition.REFUSED_STALE_EVIDENCE
        )

        accepted = app.check_artifact_boundary(
            work_item_id=work_item_id,
            artifact_refs=(art_client_v2, art_worker),
            evidence_events=(ev_cli_4, ev_bob_1),
            evidence_requirement_revision_identity=rev2.identity,
            policy=merge_policy,
            approver_member_identity=approver_id,
            checked_at_ms=46_000,
            outcome_notes=(
                "Both client and worker exact artifacts verified against revision 2"
            ),
        )
        self.assertEqual(accepted.disposition, AcceptanceDisposition.ACCEPTED)
        self.assertEqual(accepted.requirement_revision_identity, rev2.identity)

    def test_framework_reusability_across_two_independent_consuming_applications(
        self,
    ) -> None:
        app_a = ReferenceCollaborationApplication(
            workspace_identity=_cid("ws-org-a"),
            issuer_credential=CollaborationSigningCredential(
                _cid("issuer-a"), b"a" * 32
            ),
            receipt_credential=CollaborationSigningCredential(
                _cid("receipt-a"), b"b" * 32
            ),
        )
        app_b = ReferenceCollaborationApplication(
            workspace_identity=_cid("ws-org-b"),
            issuer_credential=CollaborationSigningCredential(
                _cid("issuer-b"), b"c" * 32
            ),
            receipt_credential=CollaborationSigningCredential(
                _cid("receipt-b"), b"d" * 32
            ),
        )

        member_a_id = _cid("org-a-member")
        member_b_id = _cid("org-b-member")
        app_a.enroll_member(
            member_identity=member_a_id,
            display_handle="dana-a",
            permissions=(MemberPermission.READ_EVIDENCE,),
            enrollment_provenance_identity=_cid("enroll-a"),
        )
        member_b = app_b.enroll_member(
            member_identity=member_b_id,
            display_handle="evan-b",
            permissions=(MemberPermission.READ_EVIDENCE,),
            enrollment_provenance_identity=_cid("enroll-b"),
        )

        mcp_adapter = create_mcp_gateway_surface_adapter(
            provider_id="shared-mcp-provider",
            collector_credential=CollaborationSigningCredential(
                _cid("shared-mcp-collector"), b"m" * 32
            ),
            source_id="src-mcp",
        )
        self.assertTrue(mcp_adapter.capability.mcp_gateway_scoped_only)
        self.assertEqual(
            mcp_adapter.capability.coverage, SurfaceCoverageLevel.MCP_GATEWAY_ONLY
        )

        mapping_a = app_a.authorize_provider_connection(
            member_identity=member_a_id,
            provider_id="shared-mcp-provider",
            provider_account_id="acct-shared-1",
            connection_identity=_cid("conn-a"),
            collector_credential=mcp_adapter.collector_credential,
            issued_at_ms=1_000,
            expires_at_ms=100_000,
        )
        mapping_b = app_b.authorize_provider_connection(
            member_identity=member_b_id,
            provider_id="shared-mcp-provider",
            provider_account_id="acct-shared-2",
            connection_identity=_cid("conn-b"),
            collector_credential=mcp_adapter.collector_credential,
            issued_at_ms=1_000,
            expires_at_ms=100_000,
        )

        work_b = SharedWorkReference(
            project_identity=_cid("proj-b"),
            repository_identity=_cid("repo-b"),
            work_item_id="work-b-1",
            association_status=AssociationStatus.CONFIRMED,
            confirmed_by_member_identity=member_b_id,
        )
        run_b = AgentRunRecord(
            run_identity=_cid("run-b"),
            workspace_identity=app_b.workspace_identity,
            work_reference=work_b,
            provider_id="shared-mcp-provider",
            surface=ProviderSurfaceKind.MCP_GATEWAY,
            connection_identity=mapping_b.connection_identity,
            collector_identity=mcp_adapter.collector_identity,
            provider_account_id="acct-shared-2",
            membership_mapping_identity=mapping_b.identity,
            run_initiator_member_identity=member_b_id,
            work_owner_member_identity=member_b_id,
            service_actor_identity=None,
            outcome_approver_member_identity=None,
            capability_report_identity=mcp_adapter.capability.identity,
            cost_basis_status=CostBasisStatus.UNKNOWN,
            measured_cost_micro_usd=None,
            started_at_ms=5_000,
        )
        app_b.register_run(
            run_b,
            mapping=mapping_b,
            capability=mcp_adapter.capability,
            now_ms=6_000,
        )

        # App A's mapping cannot authenticate a run in App B.
        with self.assertRaises(CollaborationError) as ctx:
            validate_authenticated_run(
                run_b,
                member_b,
                mapping_a,
                mcp_adapter.capability,
                issuer_credential=app_b.issuer_credential,
                now_ms=6_000,
            )
        self.assertEqual(ctx.exception.code, "collaboration.membership_spoofed")


if __name__ == "__main__":
    unittest.main()
