"""Actual owned POSIX publication faults; framework measurement is a stand-in.

No installed-distribution, SDK, browser, scale or complete-ADR admission is claimed.
All capture, CAS, output-custody and publication paths are the production owners.
"""

import hashlib
import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from literate_ai.adapters import html_tree_apply as apply
from literate_ai.adapters import html_tree_file_custody as file_custody
from literate_ai.adapters import html_tree_inputs as inputs
from literate_ai.adapters import html_tree_journal as journal
from literate_ai.adapters import html_tree_output_checkpoint as checkpoint
from literate_ai.adapters import html_tree_output_initialization as output
from literate_ai.adapters import html_tree_render as render
from literate_ai.adapters import html_tree_restart_observation as restart
from literate_ai.adapters import native_sdk_tree_custody as capture
from literate_ai.adapters.html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    observe_html_tree_journal,
)
from literate_ai.contracts import canonical_identity, canonical_json_bytes
from literate_ai.contracts.blobs import BlobRef
from literate_ai.storage import BlobNotFoundError, FileSystemCAS
from tests.support import fixtures_html_tree_publication_races as _shared_fixtures


@unittest.skipUnless(os.name == "posix", "native initial output requires POSIX custody")
class HtmlTreePublicationRaceTests(_shared_fixtures.HtmlTreePublicationRaceFixtures):
    def test_source_edit_during_real_recapture_refuses_without_index(self):
        case = self.case("recapture")
        real_capture = inputs._capture_composed_native_tree
        real_stream = capture._stream
        calls, edits = [], []

        def recapture(*args, **options):
            calls.append(True)
            return real_capture(*args, **options)

        def stream_then_edit(*args, **options):
            result = real_stream(*args, **options)
            if len(calls) >= 2 and not edits:
                (case.source / "payload.txt").write_bytes(
                    b"test-owned concurrent edit\n"
                )
                edits.append(True)
            return result

        with (
            patch.object(inputs, "_capture_composed_native_tree", recapture),
            patch.object(capture, "_stream", stream_then_edit),
            self.assertRaises(ValueError),
        ):
            self.publish(case)
        self.assertTrue(edits)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(
            (case.source / "payload.txt").read_bytes(), b"test-owned concurrent edit\n"
        )
        self.require_unpublished(case)

    def test_equal_byte_foreign_index_before_commit_is_preserved(self):
        case = self.case("before")
        real_publish = output.publish_html
        foreign = []

        def inject(target, content, previous, **options):
            staged = options["revalidate_staged"]

            def stage_then_race(*args):
                staged(*args)
                case.index.write_bytes(content)
                foreign.append((case.index.stat().st_ino, content))

            options["revalidate_staged"] = stage_then_race
            return real_publish(target, content, previous, **options)

        with (
            patch.object(output, "publish_html", inject),
            self.assertRaises(ValueError),
        ):
            self.publish(case)
        self.assertEqual(len(foreign), 1)
        self.assertEqual(
            (case.index.stat().st_ino, case.index.read_bytes()), foreign[0]
        )
        self.assertEqual(
            (case.source / "payload.txt").read_bytes(), b"original payload\n"
        )

    def test_equal_byte_foreign_index_after_commit_cannot_report_success(self):
        case = self.case("after")
        real_publish = output.publish_html
        foreign = []

        def inject(target, content, previous, **options):
            snapshot = real_publish(target, content, previous, **options)
            replacement = self.root / "foreign-index"
            replacement.write_bytes(content)
            inode = replacement.stat().st_ino
            self.assertNotEqual(inode, target.stat().st_ino)
            replacement.replace(target)
            foreign.append((inode, content))
            return snapshot

        with (
            patch.object(output, "publish_html", inject),
            self.assertRaisesRegex(ValueError, "initial-index-publication-differs"),
        ):
            self.publish(case)
        self.assertEqual(len(foreign), 1)
        self.assertEqual(
            (case.index.stat().st_ino, case.index.read_bytes()), foreign[0]
        )

    def test_generation_tamper_after_owned_move_refuses_before_index(self):
        case = self.case("generation")
        real_move = output.publish_directory_between_owned_parents_exclusive
        edits = []

        def move_then_tamper(source, destination, **options):
            real_move(source, destination, **options)
            page = next(destination.glob("*.html"))
            page.write_bytes(b"test-owned generation mutation\n")
            edits.append(page)

        with (
            patch.object(
                output,
                "publish_directory_between_owned_parents_exclusive",
                move_then_tamper,
            ),
            self.assertRaises(ValueError),
        ):
            self.publish(case)
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0].read_bytes(), b"test-owned generation mutation\n")
        self.require_unpublished(case)

    def test_excluded_namespace_cannot_hide_foreign_member(self):
        case = self.case("excluded")
        real_capture = inputs._capture_composed_native_tree
        foreign = case.namespace / "foreign.txt"
        edits = []

        def capture_then_tamper(*args, **options):
            tree = real_capture(*args, **options)
            if not edits:
                foreign.write_bytes(b"foreign excluded bytes\n")
                edits.append(True)
            return tree

        with (
            patch.object(inputs, "_capture_composed_native_tree", capture_then_tamper),
            self.assertRaisesRegex(ValueError, "foreign-initial-output-member"),
        ):
            self.publish(case)
        self.assertTrue(edits)
        self.assertEqual(foreign.read_bytes(), b"foreign excluded bytes\n")
        self.require_unpublished(case)

    def test_partial_cas_output_budget_retains_evidence_without_index(self):
        baseline = self.case("baseline")
        published = self.publish(baseline)
        self.assertTrue(published["published"])
        generation = next(baseline.namespace.glob("g-*"))
        pages = list(generation.glob("*.html"))
        self.assertGreater(len(pages), 1)
        maximum = max(p.stat().st_size for p in pages)
        self.assertGreater(sum(p.stat().st_size for p in pages), maximum)
        bounded = self.case(
            "bounded",
            limits=replace(
                self.limits, max_page_bytes=maximum, max_total_generated_bytes=maximum
            ),
        )
        real_put = FileSystemCAS.put_bytes
        retained = []

        def put(*args, **options):
            reference = real_put(*args, **options)
            if options.get("media_type") == "text/html":
                retained.append((args[0], reference))
            return reference

        with (
            patch.object(FileSystemCAS, "put_bytes", put),
            self.assertRaisesRegex(ValueError, "generated-bytes-policy-exceeded"),
        ):
            self.publish(bounded)
        self.assertTrue(retained)
        for store, reference in retained:
            store.verify(reference)
        self.assertEqual(
            (bounded.source / "payload.txt").read_bytes(), b"original payload\n"
        )
        self.require_unpublished(bounded)

    def test_journal_precedes_first_output_mutation_and_retains_interruption(self):
        case = self.case("journal-before-output")

        def interrupt(*args, **options):
            journals = list((case.state / "tree-html").glob("*/journal"))
            self.assertEqual(len(journals), 1)
            records = list(journals[0].iterdir())
            self.assertEqual([path.name for path in records], ["0000.json"])
            record = json.loads(records[0].read_bytes())
            self.assertEqual(record["phase"], "prepared")
            self.assertFalse(record["grants_output_ownership"])
            self.assertEqual(record["data"]["plan_identity"], case.acknowledgement.uri)
            self.assertFalse(case.namespace.exists())
            self.assertFalse(case.index.exists())
            raise InterruptedError("test-owned interruption before output")

        with (
            patch.object(apply, "initialize_html_tree_output", interrupt),
            self.assertRaises(InterruptedError),
        ):
            self.publish(case)
        original = next((case.state / "tree-html").glob("*/journal/0000.json"))
        retained = original.read_bytes()
        with self.assertRaises(FileExistsError):
            self.publish(case)
        self.assertEqual(original.read_bytes(), retained)
        self.assertFalse(case.namespace.exists())

    def test_success_records_complete_phase_chain_after_index_commit(self):
        case = self.case("journal-success")
        published = self.publish(case)
        paths = sorted((case.state / "tree-html").glob("*/journal/*.json"))
        self.assertEqual(len(paths), 4)
        previous = None
        records = []
        for index, path in enumerate(paths):
            raw = path.read_bytes()
            record = json.loads(raw)
            self.assertEqual(record["sequence"], index)
            self.assertEqual(record["previous"], previous)
            self.assertFalse(record["grants_output_ownership"])
            previous = "sha256:" + hashlib.sha256(raw).hexdigest()
            records.append(record)
        self.assertEqual(
            [record["phase"] for record in records],
            ["prepared", "output-reserved", "generation-staged", "published"],
        )
        self.assertEqual(records[-1]["data"], published)
        self.assertEqual(
            records[-1]["data"]["index_identity"],
            "sha256:" + hashlib.sha256(case.index.read_bytes()).hexdigest(),
        )
        snapshot = apply.read_output(case.index, maximum_bytes=65536)
        self.assertIsNotNone(snapshot)
        self.assertEqual(
            published["index_signature"],
            apply._local_identity_wire(snapshot.signature),
        )
        # A later equal-byte replacement must differ from the original durable
        # index witness even though its content identity is unchanged.
        foreign = case.index.parent / "foreign-index"
        foreign.write_bytes(snapshot.content)
        os.replace(foreign, case.index)
        replacement = apply.read_output(case.index, maximum_bytes=65536)
        self.assertEqual(replacement.content, snapshot.content)
        self.assertNotEqual(
            published["index_signature"],
            apply._local_identity_wire(replacement.signature),
        )
        self.assertEqual(json.loads(paths[-1].read_bytes())["data"], published)

    def test_interrupted_publication_retains_original_stage_control_bindings(self):
        case = self.case("checkpoint-interruption")
        with (
            patch.object(
                output.InitialHtmlTreeOutput,
                "publish_generation",
                side_effect=InterruptedError("test interruption before publication"),
            ),
            self.assertRaises(InterruptedError),
        ):
            self.publish(case)
        self.require_unpublished(case)
        paths = sorted((case.state / "tree-html").glob("*/journal/*.json"))
        self.assertEqual(len(paths), 3)
        record = json.loads(paths[-1].read_bytes())
        self.assertEqual(record["phase"], "generation-staged")
        checkpoint = record["data"]["output_checkpoint"]
        self.assertFalse(checkpoint["grants_output_ownership"])
        self.assertFalse(checkpoint["descendant_file_custody_verified_after_restart"])
        self.assertEqual(
            checkpoint["namespace_node"], list(output._node(case.namespace.stat()))
        )
        stage = checkpoint["stage"]
        wrapper = case.namespace / stage["name"]
        self.assertEqual(stage["node"], list(output._node(wrapper.stat())))
        for field, path in (
            ("payload_node", wrapper / "payload"),
            ("metadata_node", wrapper / "payload/metadata"),
        ):
            self.assertEqual(stage[field], list(output._node(path.stat())))
        for description, directory in (
            (checkpoint["namespace_owner"], case.namespace),
            (stage["owner"], wrapper),
        ):
            control = directory / "owner.json"
            self.assertEqual(
                description["identity"],
                "sha256:" + hashlib.sha256(control.read_bytes()).hexdigest(),
            )
            expected = output._signature(control.stat())
            self.assertEqual(
                description["signature"], [list(expected[0]), *expected[1:]]
            )
        self.assertLessEqual(
            len(paths[-1].read_bytes()), journal.MAX_JOURNAL_RECORD_BYTES
        )

    def test_checkpoint_refuses_foreign_stage_control_and_preserves_it(self):
        case = self.case("checkpoint-foreign")
        actual = apply.snapshot_html_tree_output_checkpoint
        foreign_nodes = []

        def replace_control(owner, provisional):
            control = provisional.wrapper_path / "owner.json"
            foreign = self.root / "foreign-checkpoint-control"
            foreign.write_bytes(control.read_bytes())
            foreign.chmod(0o600)
            foreign_nodes.append((control, foreign.stat().st_ino, foreign.read_bytes()))
            os.replace(foreign, control)
            return actual(owner, provisional)

        with (
            patch.object(
                apply, "snapshot_html_tree_output_checkpoint", replace_control
            ),
            self.assertRaisesRegex(ValueError, "custody-changed"),
        ):
            self.publish(case)
        self.require_unpublished(case)
        control, inode, content = foreign_nodes[0]
        self.assertEqual(
            (control.stat().st_ino, control.read_bytes()), (inode, content)
        )
        self.assertEqual(
            len(list((case.state / "tree-html").glob("*/journal/*.json"))), 2
        )

    def test_checkpoint_cannot_reuse_expired_original_contexts(self):
        case = self.case("checkpoint-expired")
        actual = apply.snapshot_html_tree_output_checkpoint
        contexts = []

        def retain_contexts(owner, provisional):
            contexts.append((owner, provisional))
            return actual(owner, provisional)

        with patch.object(
            apply, "snapshot_html_tree_output_checkpoint", retain_contexts
        ):
            self.publish(case)
        self.assertEqual(len(contexts), 1)
        with self.assertRaisesRegex(ValueError, "context-ended"):
            actual(*contexts[0])

    def test_checkpoint_memory_refuses_before_control_snapshot_or_index(self):
        case = self.case("checkpoint-memory")
        with (
            patch.object(
                checkpoint,
                "CHECKPOINT_MEMORY_RESERVATION",
                self.limits.max_metadata_memory_bytes,
            ),
            patch.object(
                output.InitialHtmlTreeOutput,
                "checkpoint_controls",
                side_effect=AssertionError("snapshot before memory admission"),
            ),
            self.assertRaisesRegex(ValueError, "output-memory-policy-exceeded"),
        ):
            self.publish(case)
        self.require_unpublished(case)
        self.assertEqual(
            len(list((case.state / "tree-html").glob("*/journal/*.json"))), 2
        )

    def test_custody_chain_reopens_every_original_file_after_publication(self):
        case, data, store, reference, request = self.custody_case("custody-complete")
        generation = case.namespace / (
            "g-" + BlobRef.from_dict(data["generation_manifest"]).digest
        )
        wrapper = case.namespace / data["output_checkpoint"]["stage"]["name"]
        rows = []
        count = self.visit_custody(data, store, reference, request, rows.append)
        expected = {("control", "owner.json")}
        expected |= {("payload", p.name) for p in generation.iterdir() if p.is_file()}
        expected |= {("metadata", p.name) for p in (generation / "metadata").iterdir()}
        self.assertEqual({(r["group"], r["name"]) for r in rows}, expected)
        self.assertEqual(count, len(expected))
        for row in rows:
            parent = {
                "control": wrapper,
                "payload": generation,
                "metadata": generation / "metadata",
            }[row["group"]]
            path = parent / row["name"]
            signature = output._signature(path.stat())
            self.assertEqual(row["signature"], [list(signature[0]), *signature[1:]])
            self.assertEqual(
                row["identity"],
                "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        self.assertFalse(
            json.loads(store.get_bytes(reference))["grants_output_ownership"]
        )

    def test_foreign_equal_byte_page_replacement_during_custody_retention_refuses(self):
        case = self.case("custody-foreign-page")
        actual = FileSystemCAS.put_bytes
        foreign_nodes = []

        def put(store, content, **options):
            reference = actual(store, content, **options)
            if options.get("media_type") == "application/json" and len(content) <= 2048:
                value = json.loads(content)
                if (
                    not foreign_nodes
                    and value.get("schema")
                    == "literate-ai/tree-html-file-custody-record@1"
                    and value["file"]["group"] == "payload"
                    and value["file"]["name"].endswith(".html")
                ):
                    path = (
                        next(case.namespace.glob(".staging-*/payload"))
                        / value["file"]["name"]
                    )
                    foreign = self.root / "foreign-page"
                    foreign.write_bytes(path.read_bytes())
                    foreign.chmod(0o600)
                    foreign_nodes.append(
                        (path, foreign.stat().st_ino, foreign.read_bytes())
                    )
                    os.replace(foreign, path)
            return reference

        with (
            patch.object(FileSystemCAS, "put_bytes", put),
            self.assertRaisesRegex(ValueError, "custody-changed"),
        ):
            self.publish(case)
        self.require_unpublished(case)
        path, inode, content = foreign_nodes[0]
        self.assertEqual((path.stat().st_ino, path.read_bytes()), (inode, content))
        self.assertEqual(
            len(list((case.state / "tree-html").glob("*/journal/*.json"))), 2
        )

    def test_custody_missing_blob_refuses_without_changing_publication(self):
        case, data, store, reference, request = self.custody_case("custody-missing")
        root = json.loads(store.get_bytes(reference))
        tail = BlobRef.from_dict(root["tail"])
        path = store.path_for(tail)
        raw = path.read_bytes()
        original_index = case.index.read_bytes()
        path.unlink()
        with self.assertRaisesRegex(BlobNotFoundError, "not present"):
            self.visit_custody(data, store, reference, request, lambda _row: None)
        self.assertEqual(case.index.read_bytes(), original_index)
        self.assertFalse(path.exists())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), tail.digest)

    def test_custody_unknown_root_fields_and_wrong_intent_refuse(self):
        _case, data, store, reference, request = self.custody_case(
            "custody-root-invalid"
        )
        root = json.loads(store.get_bytes(reference))
        for changes in (
            {"unknown": True},
            {"request_identity": canonical_identity("different request").uri},
        ):
            candidate = dict(root, **changes)
            bound = store.put_bytes(
                canonical_json_bytes(candidate), media_type="application/json"
            )
            with self.assertRaisesRegex(ValueError, "custody-root-invalid"):
                self.visit_custody(
                    data,
                    store,
                    bound,
                    request,
                    lambda _row: self.fail("invalid root visited a row"),
                )
        store.verify(reference)

    def test_custody_duplicate_file_coordinates_refuse(self):
        _case, data, store, reference, request = self.custody_case("custody-duplicate")
        root = json.loads(store.get_bytes(reference))
        original = json.loads(store.get_bytes(BlobRef.from_dict(root["tail"])))
        rows = []
        previous = None
        total = 0
        for sequence in range(2):
            raw = canonical_json_bytes(
                {
                    "schema": "literate-ai/tree-html-file-custody-record@1",
                    "sequence": sequence,
                    "previous": None if previous is None else previous.to_dict(),
                    "file": original["file"],
                }
            )
            previous = store.put_bytes(raw, media_type="application/json")
            total += len(raw)
        root.update(record_count=2, record_bytes=total, tail=previous.to_dict())
        candidate = store.put_bytes(
            canonical_json_bytes(root), media_type="application/json"
        )
        with self.assertRaisesRegex(ValueError, "custody-file-duplicate"):
            self.visit_custody(data, store, candidate, request, rows.append)
        self.assertEqual(len(rows), 1)

    def test_custody_decode_requires_memory_admission(self):
        _case, data, store, reference, request = self.custody_case("custody-memory")
        with patch.object(
            FileSystemCAS,
            "get_bytes",
            side_effect=AssertionError("decode before memory admission"),
        ):
            with self.assertRaisesRegex(ValueError, "custody-memory-policy-exceeded"):
                self.visit_custody(
                    data,
                    store,
                    reference,
                    request,
                    lambda _row: None,
                    memory=file_custody.CUSTODY_MEMORY_RESERVATION - 1,
                )

    def test_custody_path_escape_refuses_before_visiting_any_file(self):
        case, data, store, reference, request = self.custody_case("custody-escape")
        root = json.loads(store.get_bytes(reference))
        value = json.loads(store.get_bytes(BlobRef.from_dict(root["tail"])))
        outside = case.source / "outside"
        outside.write_bytes(b"preserve outside bytes")
        value["sequence"], value["previous"] = 0, None
        value["file"]["name"] = "../outside"
        raw = canonical_json_bytes(value)
        tail = store.put_bytes(raw, media_type="application/json")
        root.update(record_count=1, record_bytes=len(raw), tail=tail.to_dict())
        candidate = store.put_bytes(
            canonical_json_bytes(root), media_type="application/json"
        )
        with self.assertRaisesRegex(ValueError, "custody-file-record-invalid"):
            self.visit_custody(
                data,
                store,
                candidate,
                request,
                lambda _row: self.fail("path escape reached visitor"),
            )
        self.assertEqual(outside.read_bytes(), b"preserve outside bytes")

    def test_custody_oversized_reference_refuses_before_cas_read(self):
        _case, data, store, reference, request = self.custody_case(
            "custody-large-reference"
        )
        oversized = BlobRef(
            reference.digest,
            file_custody.MAX_CUSTODY_RECORD_BYTES + 1,
            media_type="application/json",
        )
        with patch.object(
            FileSystemCAS,
            "get_bytes",
            side_effect=AssertionError("CAS read before reference admission"),
        ):
            with self.assertRaisesRegex(ValueError, "custody-record-reference-invalid"):
                self.visit_custody(data, store, oversized, request, lambda _row: None)

    def test_custody_understated_byte_budget_refuses_before_descendant_read(self):
        _case, data, store, reference, request = self.custody_case(
            "custody-byte-budget"
        )
        root = json.loads(store.get_bytes(reference))
        root["record_bytes"] = 1
        candidate = store.put_bytes(
            canonical_json_bytes(root), media_type="application/json"
        )
        actual = FileSystemCAS.get_bytes
        reads = []

        def read(selected_store, selected_reference):
            reads.append(selected_reference)
            if selected_reference != candidate:
                self.fail("descendant read preceded byte admission")
            return actual(selected_store, selected_reference)

        with patch.object(FileSystemCAS, "get_bytes", read):
            with self.assertRaisesRegex(ValueError, "custody-chain-bytes-differ"):
                self.visit_custody(
                    data,
                    store,
                    candidate,
                    request,
                    lambda _row: self.fail("unadmitted file visited"),
                )
        self.assertEqual(reads, [candidate])

    def test_abrupt_process_exit_retains_complete_custody_chain_without_index(self):
        case = self.case("custody-crash")
        script = """
import json,os,sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from literate_ai.adapters import html_tree_apply as apply, html_tree_render as render
from literate_ai.adapters.html_tree_output_initialization import InitialHtmlTreeOutput
from literate_ai.contracts import canonical_identity
from literate_ai.contracts.identity import ContentIdentity
from literate_ai.contracts.html_trees import HtmlTreeViewDeclaration
source,state,declaration_path,acknowledgement = sys.argv[1:]
path=Path(declaration_path)
original=path.read_bytes()
declaration=HtmlTreeViewDeclaration.from_dict(json.loads(original))
def current():
    if path.read_bytes() != original:
        raise ValueError("test declaration changed")
framework=SimpleNamespace(
    framework_distribution_identity=canonical_identity("test measurement only"),
    schema_catalog_release="2.0.0")
def crash(*args,**options):
    os._exit(29)
with (
    patch.object(render,"_framework",return_value=framework),
    patch.object(apply,"_framework",return_value=framework),
    patch.object(InitialHtmlTreeOutput,"publish_generation",crash),
):
    apply.apply_initial_html_tree(
        Path(source),declaration,
        acknowledged_plan_identity=ContentIdentity.parse_uri(acknowledgement),
        state_root=Path(state),require_declaration_current=current)
"""
        completed = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                script,
                str(case.source),
                str(case.state),
                str(case.source.parent / "declaration.json"),
                case.acknowledgement.uri,
            ],
            capture_output=True,
            timeout=90,
        )
        self.assertEqual(completed.returncode, 29, completed.stderr)
        self.require_unpublished(case)
        paths = sorted((case.state / "tree-html").glob("*/journal/*.json"))
        self.assertEqual(len(paths), 3)
        data = json.loads(paths[-1].read_bytes())["data"]
        store = FileSystemCAS(paths[-1].parent.parent / "cas", create=False)
        reference = BlobRef.from_dict(data["file_custody"])
        request = case.declaration.resolve(
            render._renderer_identity(render._framework())
        )
        wrapper = case.namespace / data["output_checkpoint"]["stage"]["name"]
        before = {
            p: (
                p.stat().st_ino,
                p.stat().st_mtime_ns,
                p.stat().st_ctime_ns,
                p.read_bytes(),
            )
            for p in wrapper.rglob("*")
            if p.is_file()
        }
        rows = []
        self.assertEqual(
            self.visit_custody(data, store, reference, request, rows.append),
            len(before),
        )
        self.assertEqual(len(rows), len(before))
        for row in rows:
            directory = {
                "control": wrapper,
                "payload": wrapper / "payload",
                "metadata": wrapper / "payload/metadata",
            }[row["group"]]
            path = directory / row["name"]
            signature = output._signature(path.stat())
            self.assertEqual(row["signature"], [list(signature[0]), *signature[1:]])
            self.assertEqual(
                row["identity"],
                "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        expected_prepared = canonical_identity(
            {
                "plan_identity": case.acknowledgement.uri,
                "request_identity": request.identity.uri,
                "intent_signature": output._local_identity_wire(
                    output._signature((paths[-1].parent.parent / "intent.json").stat())
                ),
                "target_identity": canonical_identity(
                    {
                        "schema": "literate-ai/tree-html-publication-target@1",
                        "project_node": list(output._node(case.source.stat())),
                        "index": str(case.index),
                    }
                ).uri,
            }
        )
        with observe_html_tree_journal(
            paths[-1].parent,
            expected_prepared_identity=expected_prepared,
            max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
        ) as (_journal, guard):
            with restart.observe_recorded_html_tree_output(
                case.source,
                request,
                checkpoint_bytes=canonical_json_bytes(data["output_checkpoint"]),
                expected_checkpoint_identity=canonical_identity(
                    data["output_checkpoint"]
                ),
                custody_reference=reference,
                generation_manifest=BlobRef.from_dict(data["generation_manifest"]),
                store=store,
                require_evidence_current=guard,
                reserved_external_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
            ) as observed:
                self.assertTrue(observed.to_dict()["original_file_bindings_verified"])
                self.assertEqual(observed.tree.identity.uri, data["source_identity"])
        after = {
            p: (
                p.stat().st_ino,
                p.stat().st_mtime_ns,
                p.stat().st_ctime_ns,
                p.read_bytes(),
            )
            for p in before
        }
        self.assertEqual(before, after)
        self.assertFalse(case.index.exists())
        with self.assertRaisesRegex(ValueError, "initial-output-already-exists"):
            self.publish(case)

    def test_custody_storage_reservation_refuses_before_physical_generation(self):
        case = self.case(
            "custody-storage",
            limits=replace(
                self.limits,
                max_total_generated_bytes=65536,
                max_retained_generation_bytes=65536,
            ),
        )
        with self.assertRaisesRegex(
            ValueError, "initial-generation-storage-policy-exceeded"
        ):
            self.publish(case)
        self.require_unpublished(case)
        self.assertEqual({p.name for p in case.namespace.iterdir()}, {"owner.json"})
        self.assertEqual(
            len(list((case.state / "tree-html").glob("*/journal/*.json"))), 2
        )
        self.assertTrue(list((case.state / "tree-html").glob("*/cas/blobs/sha256/*/*")))

    def test_journal_storage_reservation_refuses_before_output_mutation(self):
        maximum = journal.JOURNAL_STORAGE_RESERVATION + 4096
        case = self.case(
            "journal-budget",
            limits=replace(
                self.limits,
                max_page_bytes=4096,
                max_total_generated_bytes=maximum,
                max_retained_generation_bytes=maximum,
            ),
        )
        with self.assertRaisesRegex(ValueError, "journal-reservation-policy-exceeded"):
            self.publish(case)
        self.assertFalse(case.namespace.exists())
        self.assertFalse(case.index.exists())
        self.assertEqual(list((case.state / "tree-html").glob("*/journal")), [])


if __name__ == "__main__":
    unittest.main()
