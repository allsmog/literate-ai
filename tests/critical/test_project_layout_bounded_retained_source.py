"""Owned local source + actual read owners; retained metadata explicitly modeled.

Installed-origin lookup is the established resource-fixture seam. No baseline,
native process, executable, source move, receipt or release success is fabricated.
"""

from __future__ import annotations

import copy
import os
import unittest
from unittest.mock import patch

from literate_ai.adapters import (
    project_layout_framework_observation as source_observation,
)
from literate_ai.adapters import project_layout_framework_resources as resources
from literate_ai.adapters import (
    project_layout_retained_source_observation as production,
)
from literate_ai.adapters.harness_inventory import HARNESS_INVENTORY_SCHEMA
from literate_ai.adapters.harness_tree import (
    SOURCE_SCOPE_SCHEMA,
    _identity,
    observe_retained_source_bytes,
    observe_retained_tree,
)
from literate_ai.adapters.project_layout_planning import (
    ProjectLayoutObservation,
    ProjectLayoutPlanError,
)
from literate_ai.contracts import canonical_json_bytes
from tests.critical import test_project_layout_framework_resources as support


class BoundedRetainedSourceTests(unittest.TestCase):
    def test_read_port_and_guard_code_are_checked_by_original_source_caller(self):
        _project, owner = self.fixture()
        for function in (
            production.retained_metadata_absence,
            production.retained_metadata_absence_guard,
        ):
            with self.subTest(boundary=function.__name__):
                original = function.__code__
                try:
                    function.__code__ = original.replace(co_name="changed")
                    with self.assertRaisesRegex(ValueError, "read port changed"):
                        production.require_original_bounded_retained_source(owner)
                finally:
                    function.__code__ = original

    def test_new_metadata_methods_reject_same_object_code_mutation(self):
        _project, owner = self.fixture()
        for name in ("__init__", "read_coordinate", "project_context"):
            with self.subTest(method=name):
                function = getattr(production._Metadata, name)
                original_code = function.__code__
                try:
                    function.__code__ = original_code.replace(co_name="changed")
                    with self.assertRaisesRegex(ValueError, "metadata method changed"):
                        production.require_original_bounded_retained_source(owner)
                finally:
                    function.__code__ = original_code

    def test_new_metadata_optional_default_rejects_in_place_mutation(self):
        _project, owner = self.fixture()
        keywords = production._Metadata.read_coordinate.__kwdefaults__
        with patch.dict(keywords, optional=True):
            with self.assertRaisesRegex(ValueError, "metadata method changed"):
                production.require_original_bounded_retained_source(owner)

    def fixture(self):
        project, _observed, origin = support.framework_fixture(self)
        implementation = "components/legacy-project-wrapper/implementation"
        source_root = project.root / implementation
        payload = b"# original never executed\r\n" + str(source_root).encode() + b"\r\n"
        project.write(implementation + "/main.py", payload)
        project.write(
            "litai/components/legacy-project-wrapper/component.md",
            b"# Original legacy wrapper role fixture; no execution admission\n",
        )
        scope = {
            "schema": SOURCE_SCOPE_SCHEMA,
            "policy": "filesystem-pruned@1",
            "paths": ["main.py"],
            "paths_identity": _identity(["main.py"]),
            "excluded_roots": [],
            "excluded": [],
        }
        inventory = {
            "schema": HARNESS_INVENTORY_SCHEMA,
            "findings": [],
            "commands": {},
            "stages": [],
            "ci": {},
            "source_scope": scope,
        }
        project.write(
            "litai/.literate/legacy-lift-shift.json",
            canonical_json_bytes({"implementation_directory": implementation}) + b"\n",
        )
        project.write(
            "litai/.literate/harness-inventory.json",
            canonical_json_bytes(inventory) + b"\n",
        )
        project.refresh()
        project.inventory["retained_implementation"] = implementation
        project.rehash()
        observed = ProjectLayoutObservation(
            project.snapshot,
            project.context,
            project.inventory,
            project.observations,
            project.contents,
            project.bases,
        )
        self.enterContext(
            patch.object(resources, "_read_current_origin", return_value=origin)
        )
        resource_owner = resources.observe_original_framework_resources(observed)
        owner = production.observe_original_bounded_retained_source(
            observed, resource_owner
        )
        self.addCleanup(production.close_original_bounded_retained_source, owner)
        return project, owner

    def test_actual_raw_and_normalized_source_protocol_match_original_observer(self):
        _project, owner = self.fixture()
        raw = observe_retained_source_bytes(owner.root, owner.scope)
        source_tree = observe_retained_tree(owner.root, owner.scope)["source_tree"]
        self.assertEqual(owner.raw, raw)
        self.assertEqual(
            production.bounded_retained_source_tree_for(
                owner, owner.root, owner.inventory
            ),
            source_tree,
        )

    def test_changed_source_refuses_even_after_restoring_bytes(self):
        _project, owner = self.fixture()
        original = (owner.root / "main.py").read_bytes()
        (owner.root / "main.py").write_bytes(original + b"changed\n")
        with self.assertRaises(ProjectLayoutPlanError):
            production.require_current_bounded_retained_source(owner)
        # Restoring exact bytes does not adopt a new inode/stamp baseline.
        (owner.root / "main.py").write_bytes(original)
        with self.assertRaises(ProjectLayoutPlanError):
            production.require_current_bounded_retained_source(owner)

    def test_closed_parent_source_owner_cannot_be_reopened_from_saved_data(self):
        _project, owner = self.fixture()
        production.close_original_bounded_retained_source(owner)
        with self.assertRaises(ProjectLayoutPlanError):
            production.require_current_bounded_retained_source(owner)
        with self.assertRaises(ProjectLayoutPlanError):
            production.require_original_bounded_retained_source(copy.copy(owner))

    def test_copied_or_forged_scope_and_changed_callback_never_dispatch(self):
        _project, owner = self.fixture()
        forged = object.__new__(type(owner))
        for name in production._FIELDS:
            object.__setattr__(forged, name, object.__getattribute__(owner, name))
        for foreign in (copy.copy(owner), forged):
            with self.assertRaises(ProjectLayoutPlanError) as refusal:
                production.require_current_bounded_retained_source(foreign)
            self.assertIn("factory", str(refusal.exception))
        calls = []
        object.__setattr__(owner, "_guard", lambda: calls.append(True))
        with self.assertRaises(ProjectLayoutPlanError):
            production.require_current_bounded_retained_source(owner)
        self.assertEqual(calls, [])

    def test_original_process_identity_cannot_be_recreated_from_saved_scope(self):
        _project, owner = self.fixture()
        original_pid = os.getpid()
        with patch.object(production.os, "getpid", return_value=original_pid + 1):
            with self.assertRaises(ProjectLayoutPlanError):
                production.require_original_bounded_retained_source(owner)

    def test_changed_original_scope_record_is_not_readopted(self):
        project, owner = self.fixture()
        path = "litai/.literate/harness-inventory.json"
        project.write(path, project.contents[path] + b" ")
        with self.assertRaises(ProjectLayoutPlanError):
            production.require_current_bounded_retained_source(owner)

    def test_source_root_replacement_and_new_undeclared_file_are_terminal(self):
        for mutation in ("replace", "extra"):
            with self.subTest(mutation=mutation):
                _project, owner = self.fixture()
                if mutation == "replace":
                    owner.root.rename(owner.root.with_name("original-retained"))
                    owner.root.mkdir()
                    (owner.root / "main.py").write_bytes(b"replacement\n")
                else:
                    (owner.root / "undeclared.py").write_bytes(b"not adopted\n")
                with self.assertRaises(ProjectLayoutPlanError):
                    production.require_current_bounded_retained_source(owner)

    def test_even_declared_private_source_stays_unopened_before_native_probe(self):
        _project, owner = self.fixture()
        (owner.root / ".env.local").write_bytes(b"public dummy fixture; never a key\n")
        native = owner.root.lstat()
        original = source_observation._named

        def named(cursor, name):
            if name == ".env.local":
                raise AssertionError("private fixture native probe")
            return original(cursor, name)

        with patch.object(source_observation, "_named", named):
            _nodes, contents, held = source_observation._capture_bound_source_scope(
                owner.root,
                (native.st_dev, native.st_ino, native.st_mode),
                required_paths=(".env.local", "main.py"),
            )
        self.assertNotIn(".env.local", contents)
        self.assertTrue(
            any(row["path"] == ".env.local" and row["source"] for row in held)
        )

    def test_last_original_resource_callback_cannot_change_source_or_producer(self):
        for subject in ("source", "producer"):
            with self.subTest(subject=subject):
                project, owner = self.fixture()
                calls = []

                def origin(calls=calls, subject=subject, owner=owner, project=project):
                    calls.append(True)
                    if len(calls) == 2:
                        if subject == "source":
                            (owner.root / "main.py").write_bytes(b"late mutation\n")
                        else:
                            path = "litai/.literate/harness-inventory.json"
                            project.write(path, project.contents[path] + b" ")
                    return owner.resources.origin

                with patch.object(resources, "_read_current_origin", origin):
                    with self.assertRaises(ProjectLayoutPlanError):
                        production.require_current_bounded_retained_source(owner)
                self.assertEqual(len(calls), 2)
