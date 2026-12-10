"""Shared native tree HTML fixture helpers; no test cases live here."""

import json
import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from literate_ai.adapters import html_tree_output_initialization as output
from literate_ai.adapters import html_tree_restart_observation as restart
from literate_ai.adapters.html_tree_journal_observation import (
    JOURNAL_OBSERVATION_MEMORY_RESERVATION,
    observe_html_tree_journal,
)
from literate_ai.contracts import canonical_identity, canonical_json_bytes
from literate_ai.contracts.blobs import BlobRef
from literate_ai.storage import FileSystemCAS
from tests.support import fixtures_html_tree_publication_races as fixtures


@unittest.skipUnless(os.name == "posix", "native restart observation requires POSIX")
class HtmlTreeRestartObservationFixtures(unittest.TestCase):
    setUp = fixtures.HtmlTreePublicationRaceFixtures.setUp
    case = fixtures.HtmlTreePublicationRaceFixtures.case
    publish = fixtures.HtmlTreePublicationRaceFixtures.publish

    def recorded(self, case):
        journal = next((case.state / "tree-html").glob("*/journal"))
        data = json.loads((journal / "0002.json").read_bytes())["data"]
        request = case.declaration.resolve(
            fixtures.render._renderer_identity(fixtures.render._framework())
        )
        target = canonical_identity(
            {
                "schema": "literate-ai/tree-html-publication-target@1",
                "project_node": list(output._node(case.source.stat())),
                "index": str(case.index),
            }
        )
        expected = canonical_identity(
            {
                "plan_identity": case.acknowledgement.uri,
                "request_identity": request.identity.uri,
                "target_identity": target.uri,
                "intent_signature": output._local_identity_wire(
                    output._signature((journal.parent / "intent.json").stat())
                ),
            }
        )
        return SimpleNamespace(
            case=case,
            journal=journal,
            data=data,
            request=request,
            expected_prepared=expected,
            store=FileSystemCAS(journal.parent / "cas", create=False),
        )

    def interrupted(self, name, *, moved=False):
        case = self.case(name)
        selected = (
            patch.object(
                output,
                "publish_html",
                side_effect=InterruptedError("after owned generation move"),
            )
            if moved
            else patch.object(
                output.InitialHtmlTreeOutput,
                "publish_generation",
                side_effect=InterruptedError("before owned generation move"),
            )
        )
        with selected, self.assertRaises(InterruptedError):
            self.publish(case)
        self.assertFalse(case.index.exists())
        return self.recorded(case)

    @contextmanager
    def observe(self, info, **overrides):
        with observe_html_tree_journal(
            info.journal,
            expected_prepared_identity=info.expected_prepared,
            max_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
        ) as (_journal, guard):
            options = dict(
                checkpoint_bytes=canonical_json_bytes(info.data["output_checkpoint"]),
                expected_checkpoint_identity=canonical_identity(
                    info.data["output_checkpoint"]
                ),
                custody_reference=BlobRef.from_dict(info.data["file_custody"]),
                generation_manifest=BlobRef.from_dict(info.data["generation_manifest"]),
                store=info.store,
                require_evidence_current=guard,
                reserved_external_memory_bytes=JOURNAL_OBSERVATION_MEMORY_RESERVATION,
            )
            request = overrides.pop("request", info.request)
            options.update(overrides)
            with restart.observe_recorded_html_tree_output(
                info.case.source, request, **options
            ) as observed:
                yield observed

    def files(self, info):
        checkpoint = info.data["output_checkpoint"]
        wrapper = info.case.namespace / checkpoint["stage"]["name"]
        moved = info.case.namespace / (
            "g-" + BlobRef.from_dict(info.data["generation_manifest"]).digest
        )
        generation = moved if moved.exists() else wrapper / "payload"
        return wrapper, generation, next(generation.glob("*.html"))

    def snapshot(self, root):
        return {
            p.relative_to(root).as_posix(): (
                output._signature(p.lstat()),
                p.read_bytes() if p.is_file() else None,
            )
            for p in root.rglob("*")
        }


__all__ = ["HtmlTreeRestartObservationFixtures"]
