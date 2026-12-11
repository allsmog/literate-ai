"""Unit tests for ADR 0070 reviewed retained command renewal contracts."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from literate_ai.adapters.harness_inventory import inspect_harness
from literate_ai.adapters.retained_command_renewal import (
    COMMAND_SELECTION_SCHEMA,
    PLAN_SCHEMA_V1,
    PLAN_SCHEMA_V2,
    RetainedCommandRenewalError,
    apply_command_renewal_to_inventory,
    build_cli_command_renewal_selection,
    capture_supporting_files,
    load_command_renewal_selection_file,
    load_retained_harness_readmission_record,
    validate_command_renewal_selection_object,
    validate_renewal_commands,
    validate_retained_harness_readmission_plan,
)
from literate_ai.contracts import canonical_identity, canonical_json_bytes


def _write_make_tree(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "rules.mk").write_text("APP_NAME := demo\n", encoding="utf-8")
    (root / "Makefile").write_text(
        "\n".join(
            [
                "include rules.mk",
                ".PHONY: help build-all test test-alt run setup sneaky-build",
                "help:",
                "\t@printf 'Usage: make <target>\\n'",
                "build-all:",
                "\t@printf 'built $(APP_NAME)\\n'",
                "test:",
                "\t@printf 'Ran 2 tests\\nOK\\n'",
                "test-alt:",
                "\t@printf 'Ran 3 tests\\nOK\\n'",
                "run:",
                "\t@printf 'hello-from-run\\n'",
                "setup:",
                "\t@printf 'trap\\n' > setup.invoked",
                "\t@exit 99",
                "sneaky-build: setup",
                "\t@printf 'sneaky\\n'",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "app.py").write_text("print('ok')\n", encoding="utf-8")


class RetainedCommandRenewalUnitTests(unittest.TestCase):
    def test_selection_file_parsing_and_closed_schema_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            valid_payload = {
                "schema": COMMAND_SELECTION_SCHEMA,
                "owner": "components/legacy-project-wrapper",
                "commands": [
                    {
                        "id": "build",
                        "command": "make -f Makefile build-all",
                        "cwd": ".",
                        "evidence": "Makefile",
                    },
                    {
                        "id": "run",
                        "command": "make -f Makefile run",
                        "cwd": ".",
                        "evidence": "Makefile",
                    },
                ],
            }
            path = base / "selection.json"
            path.write_text(json.dumps(valid_payload), encoding="utf-8")
            parsed, file_id = load_command_renewal_selection_file(path)
            self.assertEqual(parsed, valid_payload)
            self.assertTrue(file_id.startswith("sha256:"))

            # Duplicate JSON key must refuse.
            dup_path = base / "dup.json"
            dup_path.write_text(
                '{"schema":"a","schema":"b","owner":"x","commands":[]}',
                encoding="utf-8",
            )
            with self.assertRaises(RetainedCommandRenewalError) as err:
                load_command_renewal_selection_file(dup_path)
            self.assertEqual(err.exception.code, "retained_harness.selection_invalid")

            # Oversized selection (> 256 KiB) must refuse.
            big_path = base / "big.json"
            big_path.write_bytes(b" " * (256 * 1024 + 1))
            with self.assertRaises(RetainedCommandRenewalError) as err:
                load_command_renewal_selection_file(big_path)
            self.assertEqual(err.exception.code, "retained_harness.selection_invalid")

            # Symlink selection file must refuse.
            if hasattr(os, "symlink"):
                link_path = base / "link.json"
                link_path.symlink_to(path)
                with self.assertRaises(RetainedCommandRenewalError) as err:
                    load_command_renewal_selection_file(link_path)
                self.assertEqual(err.exception.code, "retained_harness.unsafe_path")

    def test_phase_removal_duplicates_and_invalid_phases_refuse(self) -> None:
        base_cmd = {
            "id": "build",
            "command": "make -f Makefile build-all",
            "cwd": ".",
            "evidence": "Makefile",
        }
        cases = (
            (
                {
                    "schema": COMMAND_SELECTION_SCHEMA,
                    "owner": "components/legacy-project-wrapper",
                    "commands": [{**base_cmd, "command": None}],
                },
                "retained_harness.phase_removal_unsupported",
            ),
            (
                {
                    "schema": COMMAND_SELECTION_SCHEMA,
                    "owner": "components/legacy-project-wrapper",
                    "commands": [{**base_cmd, "command": "   "}],
                },
                "retained_harness.phase_removal_unsupported",
            ),
            (
                {
                    "schema": COMMAND_SELECTION_SCHEMA,
                    "owner": "components/legacy-project-wrapper",
                    "commands": [base_cmd],
                    "remove_phases": ["test"],
                },
                "retained_harness.phase_removal_unsupported",
            ),
            (
                {
                    "schema": COMMAND_SELECTION_SCHEMA,
                    "owner": "components/legacy-project-wrapper",
                    "commands": [{**base_cmd, "omit": True}],
                },
                "retained_harness.phase_removal_unsupported",
            ),
            (
                {
                    "schema": COMMAND_SELECTION_SCHEMA,
                    "owner": "components/legacy-project-wrapper",
                    "commands": [base_cmd, base_cmd],
                },
                "retained_harness.duplicate_phase",
            ),
            (
                {
                    "schema": COMMAND_SELECTION_SCHEMA,
                    "owner": "components/legacy-project-wrapper",
                    "commands": [{**base_cmd, "id": "deploy"}],
                },
                "retained_harness.command_invalid",
            ),
            (
                {
                    "schema": COMMAND_SELECTION_SCHEMA,
                    "owner": "components/legacy-project-wrapper",
                    "commands": [{**base_cmd, "command": "make build\nmake setup"}],
                },
                "retained_harness.command_invalid",
            ),
            (
                {
                    "schema": "literate-ai/wrong-schema@1",
                    "owner": "components/legacy-project-wrapper",
                    "commands": [base_cmd],
                },
                "retained_harness.selection_invalid",
            ),
        )
        for payload, expected_code in cases:
            with self.subTest(expected_code=expected_code):
                with self.assertRaises(RetainedCommandRenewalError) as err:
                    validate_command_renewal_selection_object(payload)
                self.assertEqual(err.exception.code, expected_code)

    def test_cli_renew_command_builder_validates_syntax_and_refuses_removal(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            impl = Path(tmp).resolve() / "impl"
            _write_make_tree(impl)
            old_inventory = inspect_harness(impl)

            selection = build_cli_command_renewal_selection(
                ("build=make -f Makefile build-all", "run=make -f Makefile run"),
                owner="components/legacy-project-wrapper",
                implementation=impl,
                old_inventory=old_inventory,
            )
            self.assertEqual(selection["schema"], COMMAND_SELECTION_SCHEMA)
            self.assertEqual(
                [item["id"] for item in selection["commands"]], ["build", "run"]
            )
            self.assertEqual(selection["commands"][0]["evidence"], "Makefile")

            for bad_specs, expected_code in (
                (("build=",), "retained_harness.phase_removal_unsupported"),
                (("build",), "retained_harness.selection_invalid"),
                (
                    ("build=make -f Makefile build-all", "build=make -f Makefile run"),
                    "retained_harness.duplicate_phase",
                ),
                (("setup=make setup",), "retained_harness.command_invalid"),
            ):
                with self.subTest(bad_specs=bad_specs):
                    with self.assertRaises(RetainedCommandRenewalError) as err:
                        build_cli_command_renewal_selection(
                            bad_specs,
                            owner="components/legacy-project-wrapper",
                            implementation=impl,
                            old_inventory=old_inventory,
                        )
                    self.assertEqual(err.exception.code, expected_code)

    def test_make_target_chain_dry_run_and_evidence_custody_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            impl = root / "impl"
            _write_make_tree(impl)
            outside = root / "foreign.mk"
            outside.write_text("all:\n\ttrue\n", encoding="utf-8")
            detected = inspect_harness(impl)
            captured = set(detected["source_scope"]["paths"])

            good_selection = {
                "schema": COMMAND_SELECTION_SCHEMA,
                "owner": "components/legacy-project-wrapper",
                "commands": [
                    {
                        "id": "build",
                        "command": "make -f Makefile build-all",
                        "cwd": ".",
                        "evidence": "Makefile",
                    }
                ],
            }
            validated, supporting, cwds = validate_renewal_commands(
                good_selection, implementation=impl, captured_paths=captured
            )
            self.assertEqual(len(validated), 1)
            self.assertIn("Makefile", supporting)
            self.assertIn("rules.mk", supporting)
            self.assertEqual(cwds, [{"phase": "build", "cwd": "."}])
            bound = capture_supporting_files(impl, supporting)
            self.assertEqual([item["path"] for item in bound], ["Makefile", "rules.mk"])

            bad_commands = (
                ("make -f Makefile", "retained_harness.help_only_command"),
                ("make -f Makefile help", "retained_harness.help_only_command"),
                ("make -f Makefile missing", "retained_harness.unknown_build_target"),
                (
                    "make -f Makefile setup",
                    "retained_harness.provisioning_target_forbidden",
                ),
                (
                    "make -f Makefile sneaky-build",
                    "retained_harness.provisioning_target_forbidden",
                ),
                (
                    "make -f Makefile build-all && make -f Makefile setup",
                    "retained_harness.provisioning_target_forbidden",
                ),
                (
                    "env FOO=1 make -f Makefile setup",
                    "retained_harness.provisioning_target_forbidden",
                ),
                ("make -n -f Makefile build-all", "retained_harness.command_invalid"),
                (
                    "make --dry-run -f Makefile build-all",
                    "retained_harness.command_invalid",
                ),
                ("make -f ../foreign.mk all", "retained_harness.path_invalid"),
                ("make -C .. build-all", "retained_harness.path_invalid"),
                (
                    ".venv/bin/python app.py",
                    "retained_harness.environment_bound_command",
                ),
            )
            for cmd, expected_code in bad_commands:
                with self.subTest(command=cmd):
                    sel = {
                        "schema": COMMAND_SELECTION_SCHEMA,
                        "owner": "components/legacy-project-wrapper",
                        "commands": [
                            {
                                "id": "build",
                                "command": cmd,
                                "cwd": ".",
                                "evidence": "Makefile",
                            }
                        ],
                    }
                    with self.assertRaises(RetainedCommandRenewalError) as err:
                        validate_renewal_commands(
                            sel, implementation=impl, captured_paths=captured
                        )
                    self.assertEqual(err.exception.code, expected_code)

            # Foreign/unadmitted evidence path refuses.
            unadmitted = impl / "ignored.txt"
            unadmitted.write_text("untracked\n", encoding="utf-8")
            with self.assertRaises(RetainedCommandRenewalError) as err:
                validate_renewal_commands(
                    {
                        "schema": COMMAND_SELECTION_SCHEMA,
                        "owner": "components/legacy-project-wrapper",
                        "commands": [
                            {
                                "id": "build",
                                "command": "make -f Makefile build-all",
                                "cwd": ".",
                                "evidence": "ignored.txt",
                            }
                        ],
                    },
                    implementation=impl,
                    captured_paths=captured,
                )
            self.assertEqual(
                err.exception.code, "retained_harness.command_evidence_invalid"
            )

            # Symlink evidence or symlink cwd refuses.
            if hasattr(os, "symlink"):
                sym = impl / "link.mk"
                sym.symlink_to(outside)
                with self.assertRaises(RetainedCommandRenewalError) as err:
                    validate_renewal_commands(
                        {
                            "schema": COMMAND_SELECTION_SCHEMA,
                            "owner": "components/legacy-project-wrapper",
                            "commands": [
                                {
                                    "id": "build",
                                    "command": "make -f Makefile build-all",
                                    "cwd": ".",
                                    "evidence": "link.mk",
                                }
                            ],
                        },
                        implementation=impl,
                        captured_paths=captured | {"link.mk"},
                    )
                self.assertEqual(err.exception.code, "retained_harness.unsafe_path")

    def test_apply_command_renewal_retains_unselected_admitted_phases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            impl = Path(tmp).resolve() / "impl"
            _write_make_tree(impl)
            detected = inspect_harness(impl)
            old_inventory = {
                **detected,
                "stages": [
                    {
                        "id": "test",
                        "command": "make -f Makefile test",
                        "cwd": ".",
                        "evidence": "Makefile",
                        "cost": "local-cheap",
                    },
                    {
                        "id": "run",
                        "command": "make -f Makefile run",
                        "cwd": ".",
                        "evidence": "Makefile",
                        "cost": "local-cheap",
                    },
                ],
                "commands": {
                    "test": {
                        "id": "test",
                        "command": "make -f Makefile test",
                        "cwd": ".",
                        "evidence": "Makefile",
                        "cost": "local-cheap",
                    },
                    "run": {
                        "id": "run",
                        "command": "make -f Makefile run",
                        "cwd": ".",
                        "evidence": "Makefile",
                        "cost": "local-cheap",
                    },
                },
            }
            selection = {
                "schema": COMMAND_SELECTION_SCHEMA,
                "owner": "components/legacy-project-wrapper",
                "commands": [
                    {
                        "id": "build",
                        "command": "make -f Makefile build-all",
                        "cwd": ".",
                        "evidence": "Makefile",
                    }
                ],
            }
            (
                new_inv,
                old_map,
                proposed_map,
                replaced,
                retained,
                _extra,
            ) = apply_command_renewal_to_inventory(
                old_inventory,
                detected,
                selection=selection,
                selection_identity=canonical_identity(selection).uri,
                retained_stage_ids=(),
                implementation=impl,
            )
            self.assertEqual(set(old_map), {"test", "run"})
            self.assertEqual(set(proposed_map), {"build", "test", "run"})
            self.assertEqual([item["id"] for item in replaced], ["build"])
            self.assertEqual([item["id"] for item in retained], ["run", "test"])
            self.assertEqual(
                new_inv["commands"]["build"]["command"], "make -f Makefile build-all"
            )
            self.assertEqual(
                new_inv["commands"]["test"]["command"], "make -f Makefile test"
            )
            self.assertEqual(
                new_inv["commands"]["run"]["command"], "make -f Makefile run"
            )

            # Conflict with --retain-stage naming the same renewed phase must refuse.
            with self.assertRaises(RetainedCommandRenewalError) as err:
                apply_command_renewal_to_inventory(
                    old_inventory,
                    detected,
                    selection={
                        "schema": COMMAND_SELECTION_SCHEMA,
                        "owner": "components/legacy-project-wrapper",
                        "commands": [
                            {
                                "id": "test",
                                "command": "make -f Makefile test-alt",
                                "cwd": ".",
                                "evidence": "Makefile",
                            }
                        ],
                    },
                    selection_identity="sha256:" + "0" * 64,
                    retained_stage_ids=("test",),
                    implementation=impl,
                )
            self.assertEqual(err.exception.code, "retained_harness.selection_conflict")

    def test_v1_and_v2_readback_without_v1_reinterpretation(self) -> None:
        v1_body = {
            "schema": PLAN_SCHEMA_V1,
            "project_id": "demo",
            "wrapper_component": "components/legacy-project-wrapper",
            "implementation": "components/legacy-project-wrapper/implementation",
            "conversion_authority": {},
            "old_documents": {},
            "old_inventory_identity": "sha256:" + "1" * 64,
            "new_inventory": {},
            "new_inventory_identity": "sha256:" + "2" * 64,
            "retained_stage_ids": [],
            "source_tree": {},
            "new_wrapper_identity": "sha256:" + "3" * 64,
            "new_shim_identities": {},
            "shim_authority_changes": [],
            "preserved_authority_inputs": {},
            "old_authority_identity": "sha256:" + "4" * 64,
            "new_policy": {},
            "new_default_flavor_selectors": [],
            "qualification": {},
            "commands_changed": True,
            "changes_required": True,
            "authority_review": "docs/README.md",
        }
        v1_plan = {**v1_body, "plan_identity": canonical_identity(v1_body).uri}
        self.assertEqual(
            validate_retained_harness_readmission_plan(v1_plan)["schema"],
            PLAN_SCHEMA_V1,
        )

        # V1 with v2 command_renewal must refuse rather than reinterpret.
        mixed_body = {**v1_body, "command_renewal": {}}
        mixed = {**mixed_body, "plan_identity": canonical_identity(mixed_body).uri}
        with self.assertRaises(RetainedCommandRenewalError) as err:
            validate_retained_harness_readmission_plan(mixed)
        self.assertEqual(err.exception.code, "retained_harness.plan_invalid")

        # Tampered plan_identity must refuse.
        tampered = {**v1_plan, "commands_changed": False}
        with self.assertRaises(RetainedCommandRenewalError) as err:
            validate_retained_harness_readmission_plan(tampered)
        self.assertEqual(err.exception.code, "retained_harness.plan_invalid")

        # Valid v2 round-trip through disk.
        selection = {
            "schema": COMMAND_SELECTION_SCHEMA,
            "owner": "components/legacy-project-wrapper",
            "commands": [
                {
                    "id": "build",
                    "command": "make -f Makefile build-all",
                    "cwd": ".",
                    "evidence": "Makefile",
                }
            ],
        }
        v2_body = {
            **v1_body,
            "schema": PLAN_SCHEMA_V2,
            "layout": {"owner": "components/legacy-project-wrapper"},
            "source_members": [],
            "writes": False,
            "execution_performed": False,
            "command_renewal": {
                "selection_schema": COMMAND_SELECTION_SCHEMA,
                "selection": selection,
                "selection_identity": canonical_identity(selection).uri,
                "selection_source": "file",
                "selection_file_identity": "sha256:" + "9" * 64,
                "owner": "components/legacy-project-wrapper",
                "detected_commands": [],
                "detected_findings": [],
                "old_commands": {},
                "proposed_commands": {},
                "replaced_phases": [],
                "retained_phases": [],
                "supporting_files": [],
                "working_directories": [],
                "prior_evidence_invalidated": {},
            },
        }
        v2_plan = {**v2_body, "plan_identity": canonical_identity(v2_body).uri}
        with tempfile.TemporaryDirectory() as tmp:
            rec_path = Path(tmp) / "record.json"
            rec_path.write_bytes(canonical_json_bytes(v2_plan) + b"\n")
            loaded = load_retained_harness_readmission_record(rec_path)
            self.assertEqual(loaded, v2_plan)


if __name__ == "__main__":
    unittest.main()
