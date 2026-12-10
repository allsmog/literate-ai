"""Shared native tree HTML fixture helpers; no test cases live here."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from literate_ai.adapters import html_tree_apply as apply
from literate_ai.adapters import html_tree_file_custody as file_custody
from literate_ai.adapters import html_tree_output_initialization as output
from literate_ai.adapters import html_tree_render as render
from literate_ai.contracts import canonical_identity, canonical_json_bytes
from literate_ai.contracts.blobs import BlobRef
from literate_ai.contracts.html_trees import HtmlTreeLimits, HtmlTreeViewDeclaration
from literate_ai.contracts.retained_project import RetainedProjectLimits
from literate_ai.projects import PinnedInputClosure
from literate_ai.storage import FileSystemCAS


@unittest.skipUnless(os.name == "posix", "native initial output requires POSIX custody")
class HtmlTreePublicationRaceFixtures(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        framework = SimpleNamespace(
            framework_distribution_identity=canonical_identity("test measurement only"),
            schema_catalog_release="2.0.0",
        )
        self.enterContext(patch.object(render, "_framework", return_value=framework))
        self.enterContext(patch.object(apply, "_framework", return_value=framework))
        self.limits = HtmlTreeLimits(
            RetainedProjectLimits(100, 1048576, 16777216),
            32768,
            524288,
            65536,
            67108864,
            16,
            2,
            1,
            128,
            32768,
            4194304,
            8388608,
        )

    def case(self, name, *, limits=None, source_root=".", output_root="."):
        root = self.root / name
        root.mkdir(mode=0o700)
        source = root / "source"
        source.mkdir(mode=0o700)
        authored = source / source_root
        authored.mkdir(parents=True, exist_ok=True)
        (authored / "empty").mkdir()
        (authored / "payload.txt").write_bytes(b"original payload\n")
        destination = source / output_root
        destination.mkdir(parents=True, exist_ok=True)
        declaration = HtmlTreeViewDeclaration(
            "fixture-tree",
            source_root,
            output_root,
            self.limits if limits is None else limits,
            True,
        )
        path = root / "declaration.json"
        path.write_bytes(canonical_json_bytes(declaration.to_dict()))
        pinned = PinnedInputClosure(
            maximum_files=1, maximum_file_bytes=65536, maximum_total_bytes=65536
        )
        raw = pinned.pin(path, boundary=root, label="owned-test-declaration")
        declaration = HtmlTreeViewDeclaration.from_dict(json.loads(raw))
        plan = render.plan_html_tree_render(source, declaration)
        return SimpleNamespace(
            source=source,
            declaration=declaration,
            guard=pinned.require_unchanged,
            acknowledgement=canonical_identity(plan),
            state=root / "state",
            namespace=destination / ".litai-tree-fixture-tree",
            index=destination / "index.html",
        )

    def publish(self, case):
        return apply.apply_initial_html_tree(
            case.source,
            case.declaration,
            acknowledged_plan_identity=case.acknowledgement,
            state_root=case.state,
            require_declaration_current=case.guard,
        )

    def require_unpublished(self, case):
        self.assertFalse(case.index.exists())
        self.assertTrue((case.namespace / "owner.json").is_file())
        request = case.declaration.resolve(
            render._renderer_identity(render._framework())
        )
        with self.assertRaisesRegex(ValueError, "initial-output-already-exists"):
            output.plan_initial_html_tree_output(case.source, request)

    def custody_case(self, name):
        case = self.case(name)
        self.publish(case)
        path = next((case.state / "tree-html").glob("*/journal/0002.json"))
        data = json.loads(path.read_bytes())["data"]
        store = FileSystemCAS(path.parent.parent / "cas", create=False)
        reference = BlobRef.from_dict(data["file_custody"])
        request = case.declaration.resolve(
            render._renderer_identity(render._framework())
        )
        return case, data, store, reference, request

    def visit_custody(self, data, store, reference, request, visit, *, memory=None):
        return file_custody.visit_html_tree_file_custody(
            store,
            reference,
            request_identity=request.identity,
            generation_manifest=BlobRef.from_dict(data["generation_manifest"]),
            checkpoint_identity=canonical_identity(data["output_checkpoint"]),
            maximum_records=1024,
            max_memory_bytes=self.limits.max_metadata_memory_bytes
            if memory is None
            else memory,
            visit=visit,
        )


if __name__ == "__main__":
    unittest.main()


__all__ = ["HtmlTreePublicationRaceFixtures", "render"]
