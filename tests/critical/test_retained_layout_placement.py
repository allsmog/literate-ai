"""Native composition, fresh-process finish and restoration of runtime custody."""

import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters import retained_layout_placement as driver
from literate_ai.adapters import retained_layout_placement_plan as plans
from literate_ai.adapters import retained_layout_placement_review as reviews
from literate_ai.adapters.lifecycle_lock import (
    _project_lifecycle_custody,
    project_lifecycle_lock_path,
)
from literate_ai.adapters.retained_layout import (
    ResolvedRetainedLayout,
    RetainedLayoutDeclaration,
)
from literate_ai.adapters.retained_layout_inventory import (
    observe_original_namespace_under_lifecycle_lock,
    observe_original_retained_namespace,
    observe_retained_layout_namespace,
)
from literate_ai.adapters.retained_layout_metadata import render_initial_layout_metadata
from literate_ai.adapters.retained_layout_placement_result import (
    observe_initial_layout_placement,
)
from literate_ai.adapters.retained_layout_post_source_metadata import (
    plan_post_source_metadata,
)
from literate_ai.adapters.retained_layout_post_source_metadata_execution import (
    acquire_post_source_metadata_handoff,
)
from literate_ai.adapters.retained_layout_recovery import RetainedLayoutMetadataIntent
from literate_ai.adapters.retained_layout_runtime_handoff import (
    read_initial_runtime_origin,
)
from literate_ai.adapters.retained_layout_runtime_origin import refresh_runtime_origin
from literate_ai.adapters.retained_layout_runtime_recovery import (
    acquire_initial_runtime_recovery,
)
from literate_ai.adapters.retained_layout_runtime_recovery_plan import (
    plan_initial_runtime_recovery,
)
from literate_ai.adapters.retained_layout_source_recovery_execution import (
    acquire_initial_source_recovery_execution,
)
from literate_ai.adapters.retained_layout_source_recovery_journal import (
    read_source_recovery_journal,
)
from literate_ai.adapters.retained_layout_source_recovery_plan import (
    plan_initial_source_recovery,
)
from literate_ai.adapters.retained_layout_source_reservation import (
    read_source_placement_reservation,
)
from literate_ai.contracts.identity import canonical_identity, canonical_json_bytes
from literate_ai.contracts.retained_project import RetainedProjectLimits
from tests.critical import test_retained_layout_source_reservation as fixtures
from tests.critical.test_retained_layout_metadata import inputs


@unittest.skipIf(os.name == "nt", "Initial placement requires native POSIX custody")
class InitialPlacementTests(unittest.TestCase):
    def fixture(self, implementation="new/retained"):
        case = fixtures.SourcePlacementReservationTests("runTest")
        case.setUp()
        self.addCleanup(case.doCleanups)
        original = observe_original_retained_namespace(
            case.root, RetainedProjectLimits(100, 4096, 32768)
        )
        metadata = render_initial_layout_metadata(
            **inputs(implementation, "components/custom")
        )
        plan = plans.plan_initial_layout_placement(
            case.root, original, metadata=metadata, recovery_root=case.store
        )
        return case, original, metadata, plan

    def execute(self, case, metadata, plan, **overrides):
        args = dict(
            plan=plan,
            metadata=metadata,
            expected_plan_identity=plan.identity,
            acknowledge=True,
        )
        args.update(overrides)
        return driver.execute_initial_layout_placement(case.root, **args)

    def observation_args(self, result):
        result = result.to_dict()
        return {
            "reservation_path": Path(result["reservation_path"]),
            "expected_reservation_identity": result["reservation_identity"],
            "runtime_publication_path": Path(result["runtime_publication_path"]),
            "expected_runtime_publication_identity": result[
                "runtime_publication_identity"
            ],
            "expected_runtime_observation_identity": result[
                "runtime_observation_identity"
            ],
        }

    def reservation(self, case, result):
        row = result.to_dict()
        return read_source_placement_reservation(
            case.root,
            Path(row["reservation_path"]),
            expected_identity=row["reservation_identity"],
        )

    def test_root_plain_nested_and_wrapper_local_placements_remain_unqualified(self):
        for implementation in (
            ".",
            "retained",
            "new/retained",
            "components/custom/implementation",
        ):
            with self.subTest(implementation=implementation):
                case, original, metadata, plan = self.fixture(implementation)
                before = case.project_snapshot()
                self.assertEqual(
                    plans.plan_initial_layout_placement(
                        case.root, original, metadata=metadata, recovery_root=case.store
                    ),
                    plan,
                )
                self.assertEqual(case.project_snapshot(), before)
                self.assertEqual(list(case.store.iterdir()), [])
                result = self.execute(case, metadata, plan)
                self.assertEqual(
                    reviews.read_initial_layout_placement_plan(
                        case.store, expected_identity=plan.identity
                    ),
                    plan,
                )
                row = result.to_dict()
                self.assertFalse(row["qualified"])
                self.assertFalse(row["mutation_authorized"])
                self.assertEqual(row["stage"], "placed-awaiting-evidence-renewal")
                self.assertEqual(
                    observe_initial_layout_placement(
                        case.root, plan=plan, **self.observation_args(result)
                    ),
                    result,
                )
                primary = project_lifecycle_lock_path(case.root)
                hint = primary.with_name(primary.name + ".owner.json")
                self.assertEqual(primary.read_bytes(), b"\0")
                self.assertFalse(hint.exists())
                origin = read_initial_runtime_origin(
                    Path(row["runtime_publication_path"]),
                    project_root=case.root,
                    expected_publication_identity=row["runtime_publication_identity"],
                    expected_observation_identity=row["runtime_observation_identity"],
                )
                declaration = RetainedLayoutDeclaration.from_dict(
                    json.loads(
                        (case.root / ".literate/retained-layout.json").read_bytes()
                    )
                )
                implementation_root = (
                    case.root if implementation == "." else case.root / implementation
                )
                self.assertEqual(
                    (implementation_root / "src/data").read_bytes(), b"original bytes\0"
                )
                self.assertEqual(
                    (implementation_root / "src/data").stat().st_ino,
                    (implementation_root / "src/peer").stat().st_ino,
                )
                self.assertEqual(os.readlink(implementation_root / "alias"), "src")
                self.assertEqual(
                    (implementation_root / "src/empty").stat().st_mode & 0o777, 0o711
                )
                layout = ResolvedRetainedLayout(
                    declaration.wrapper_component,
                    case.root / declaration.wrapper_component,
                    implementation,
                    implementation_root,
                    frozenset(declaration.framework_owned_paths),
                    declaration.identity,
                )
                with _project_lifecycle_custody(
                    case.root, operation="placement-observe"
                ) as custody:
                    current_origin = refresh_runtime_origin(origin, custody)
                    (implementation_root / "future").write_bytes(b"future input")
                    namespace = observe_retained_layout_namespace(
                        case.root,
                        layout,
                        RetainedProjectLimits(2048, 2 * 1024**2, 16 * 1024**2),
                        runtime_origin=current_origin
                        if implementation == "."
                        else None,
                    )
                    roles = {member.path: member.role for member in namespace.members}
                    self.assertEqual(roles["future"], "retained")
                    self.assertEqual(roles["src/data"], "retained")
                    if implementation == ".":
                        self.assertEqual(
                            roles[primary.relative_to(case.root).as_posix()],
                            "framework",
                        )
                self.assertFalse(hint.exists())
                with self.assertRaises(ValueError):
                    self.execute(case, metadata, plan)

    def test_acknowledgement_source_metadata_and_recovery_changes_refuse_before_effects(
        self,
    ):
        for change in ("ack", "identity", "rehashed", "metadata", "source", "store"):
            with self.subTest(change=change):
                case, _, metadata, plan = self.fixture()
                options = {}
                if change == "ack":
                    options["acknowledge"] = False
                elif change == "identity":
                    options["expected_plan_identity"] = "sha256:" + "f" * 64
                elif change == "rehashed":
                    document = plan.to_dict()
                    document["geometry"]["moves"] = []
                    plan = replace(
                        plan,
                        identity=canonical_identity(document).uri,
                        canonical_bytes=canonical_json_bytes(document),
                    )
                elif change == "metadata":
                    metadata = (
                        replace(metadata[0], content=metadata[0].content + b"changed"),
                        *metadata[1:],
                    )
                elif change == "source":
                    physical = case.source.stat()
                    case.source.write_bytes(b"x" * len(case.source.read_bytes()))
                    os.utime(
                        case.source, ns=(physical.st_atime_ns, physical.st_mtime_ns)
                    )
                else:
                    (case.store / "foreign").write_bytes(b"preserve")
                before = case.project_snapshot()
                names = set(case.store.iterdir())
                with patch.object(
                    driver, "acquire_initial_runtime_publication"
                ) as acquire:
                    with self.assertRaises(ValueError):
                        self.execute(case, metadata, plan, **options)
                    acquire.assert_not_called()
                self.assertEqual(case.project_snapshot(), before)
                self.assertEqual(set(case.store.iterdir()), names)

    def test_initial_planning_refuses_collisions_aliases_and_occupied_destination(self):
        for change in (
            "runtime",
            "metadata",
            "destination",
            "root-alias",
            "independent",
            "git-metadata",
        ):
            with self.subTest(change=change):
                case, _, metadata, _ = self.fixture(
                    "." if change == "root-alias" else "retained"
                )
                if change == "runtime":
                    primary = project_lifecycle_lock_path(case.root)
                    primary.parent.mkdir(parents=True)
                    primary.write_bytes(b"foreign")
                elif change == "metadata":
                    (case.root / "literate.project.json").write_bytes(b"original")
                elif change == "destination":
                    (case.root / "retained").mkdir()
                elif change == "root-alias":
                    (case.root / "docs-alias").symlink_to("docs")
                elif change == "independent":
                    (case.root / "src/literate.project.json").write_bytes(
                        b"independent"
                    )
                else:
                    metadata = (
                        *metadata,
                        RetainedLayoutMetadataIntent(".Git/config", b"foreign"),
                    )
                original = observe_original_retained_namespace(
                    case.root, RetainedProjectLimits(100, 4096, 32768)
                )
                before = case.project_snapshot()
                with self.assertRaises(ValueError):
                    plans.plan_initial_layout_placement(
                        case.root, original, metadata=metadata, recovery_root=case.store
                    )
                self.assertEqual(case.project_snapshot(), before)
                self.assertEqual(list(case.store.iterdir()), [])

    def test_metadata_failure_reports_durable_records_and_does_not_enter_source_phase(
        self,
    ):
        case, _, metadata, plan = self.fixture()
        with (
            patch.object(
                driver,
                "acquire_initial_metadata_action",
                side_effect=OSError("metadata unavailable"),
            ),
            patch.object(driver, "acquire_source_placement_reservation") as source,
            self.assertRaises(driver.InitialLayoutPlacementError) as raised,
        ):
            self.execute(case, metadata, plan)
        self.assertEqual(raised.exception.phase, "metadata-publication")
        self.assertIsInstance(raised.exception.__cause__, OSError)
        source.assert_not_called()
        records = raised.exception.recovery
        self.assertTrue((Path(records["intent_path"]) / "intent.json").is_file())
        self.assertTrue(
            (Path(records["runtime_publication_path"]) / "runtime.json").is_file()
        )
        self.assertEqual(case.source.read_bytes(), b"original bytes\0")
        self.assertFalse((case.root / "literate.project.json").exists())
        primary = project_lifecycle_lock_path(case.root)
        self.assertTrue(primary.exists())
        self.assertFalse(primary.with_name(primary.name + ".owner.json").exists())

    def test_review_write_failure_preserves_prefix_before_any_runtime_effect(self):
        case, _, metadata, plan = self.fixture()
        before = case.project_snapshot()

        def partial(descriptor, parent, name, content, mode):
            os.write(descriptor, content[:13])
            os.fsync(descriptor)
            raise OSError("review write interrupted")

        with (
            patch.object(reviews, "_fill_file", partial),
            patch.object(driver, "acquire_initial_runtime_publication") as runtime,
            self.assertRaises(driver.InitialLayoutPlacementError) as raised,
        ):
            self.execute(case, metadata, plan)
        self.assertEqual(raised.exception.phase, "review-publication")
        runtime.assert_not_called()
        self.assertEqual(case.project_snapshot(), before)
        self.assertEqual(
            (case.store / "placement-review.json").read_bytes(),
            plan.canonical_bytes[:13],
        )
        with self.assertRaises(ValueError):
            reviews.read_initial_layout_placement_plan(
                case.store, expected_identity=plan.identity
            )
        with self.assertRaises(ValueError):
            self.execute(case, metadata, plan)
        self.assertEqual(
            (case.store / "placement-review.json").read_bytes(),
            plan.canonical_bytes[:13],
        )

    def test_native_primary_contention_reports_the_source_recovery_phase(self):
        case, _, metadata, plan = self.fixture()
        native = driver.plan_initial_source_placement
        held = []

        def contend(*args, **kwargs):
            result = native(*args, **kwargs)
            primary = project_lifecycle_lock_path(case.root)
            descriptor = os.open(primary, os.O_RDONLY)
            held.append(descriptor)
            _acquire(descriptor, primary, timeout_seconds=0)
            return result

        try:
            with (
                patch.object(driver, "plan_initial_source_placement", contend),
                self.assertRaises(driver.InitialLayoutPlacementError) as raised,
            ):
                self.execute(case, metadata, plan)
            self.assertEqual(raised.exception.phase, "source-placement")
            self.assertIsInstance(raised.exception.__cause__, CacheLockError)
            self.assertIn("intent_path", raised.exception.recovery)
            self.assertIn("runtime_publication_path", raised.exception.recovery)
            self.assertEqual(case.source.read_bytes(), b"original bytes\0")
            self.assertFalse((case.root / "new").exists())
        finally:
            for descriptor in held:
                _release(descriptor)
                os.close(descriptor)

    def test_late_review_or_original_edit_refuses_before_source_effects(self):
        from literate_ai.adapters import exclusive_source_entry as moves

        for change in ("review", "source"):
            with self.subTest(change=change):
                case, _, metadata, plan = self.fixture()
                native = driver.plan_initial_source_placement

                def change_after_plan(
                    *args, native=native, case=case, change=change, **kwargs
                ):
                    result = native(*args, **kwargs)
                    path = (
                        case.store / "placement-review.json"
                        if change == "review"
                        else case.source
                    )
                    before = path.stat()
                    path.write_bytes(b"x" * len(path.read_bytes()))
                    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                    return result

                with (
                    patch.object(
                        driver, "plan_initial_source_placement", change_after_plan
                    ),
                    patch.object(moves, "_native_rename") as move,
                    self.assertRaises(driver.InitialLayoutPlacementError) as raised,
                ):
                    self.execute(case, metadata, plan)
                self.assertEqual(raised.exception.phase, "source-placement")
                move.assert_not_called()
                self.assertTrue((case.root / "literate.project.json").is_file())
                if change == "source":
                    self.assertEqual(
                        case.source.read_bytes(), b"x" * len(b"original bytes\0")
                    )
                else:
                    self.assertEqual(case.source.read_bytes(), b"original bytes\0")

    def test_completed_rollback_restores_existing_runtime_recovery_without_rebasing(
        self,
    ):
        for implementation in (".", "new/retained"):
            with self.subTest(implementation=implementation):
                case, original, metadata, plan = self.fixture(implementation)
                result = self.execute(case, metadata, plan)
                args = self.observation_args(result)
                primary = project_lifecycle_lock_path(case.root)
                inode = primary.stat().st_ino
                reservation = self.reservation(case, result)
                rollback = plan_initial_source_recovery(
                    case.root, reservation, direction="rollback"
                )
                with acquire_initial_source_recovery_execution(
                    case.root,
                    plan=rollback,
                    expected_plan_identity=rollback.identity,
                    acknowledge=True,
                ) as source:
                    source.execute_all()
                    metadata_plan = plan_post_source_metadata(case.root, source.journal)
                    with acquire_post_source_metadata_handoff(
                        source,
                        plan=metadata_plan,
                        expected_plan_identity=metadata_plan.identity,
                        acknowledge=True,
                    ) as returned:
                        self.assertTrue(returned.execute_all()["complete"])
                with self.assertRaises(ValueError):
                    observe_initial_layout_placement(case.root, plan=plan, **args)
                runtime_plan = plan_initial_runtime_recovery(
                    case.root,
                    args["runtime_publication_path"],
                    expected_publication_identity=args[
                        "expected_runtime_publication_identity"
                    ],
                    expected_observation_identity=args[
                        "expected_runtime_observation_identity"
                    ],
                )
                self.assertEqual(runtime_plan.to_dict()["blocked_reasons"], [])
                with acquire_initial_runtime_recovery(
                    case.root,
                    args["runtime_publication_path"],
                    plan=runtime_plan,
                    expected_plan_identity=runtime_plan.identity,
                    acknowledge=True,
                ) as runtime:
                    runtime.recover_all()
                    custody = runtime.handoff()
                    self.assertEqual(
                        observe_original_namespace_under_lifecycle_lock(
                            case.root, original, custody
                        ).source_content_identity,
                        original.namespace.content_identity,
                    )
                    with self.assertRaises(ValueError):
                        custody.require_primary_creation(case.root)
                self.assertEqual(primary.stat().st_ino, inode)
                self.assertFalse(
                    primary.with_name(primary.name + ".owner.json").exists()
                )

    def test_real_source_crash_and_fresh_process_finish_preserve_recoverability(self):
        case, _, metadata, plan = self.fixture()
        review = case.base / "placement-review.json"
        review.write_bytes(plan.canonical_bytes)
        script = """
import json,os,sys
from pathlib import Path
from unittest.mock import patch
from literate_ai.adapters import retained_layout_placement as d
from literate_ai.adapters import exclusive_source_entry as moves
from literate_ai.adapters import retained_layout_placement_plan as pp
from literate_ai.adapters import retained_layout_placement_review as review_records
from literate_ai.adapters import retained_layout_placement_result as results
from literate_ai.adapters.retained_layout_metadata import render_initial_layout_metadata
from literate_ai.adapters import retained_layout_source_reservation as sr
from literate_ai.adapters import retained_layout_source_recovery_plan as sp
from literate_ai.adapters import retained_layout_source_recovery_execution as se
from literate_ai.contracts.identity import canonical_identity
from tests.critical.test_retained_layout_metadata import inputs
root,store,review,identity,mode=sys.argv[1:]
root,store=Path(root),Path(store)
if mode=='crash':
 plan=pp.InitialLayoutPlacementPlan(identity,Path(review).read_bytes())
 native=moves._native_rename
 def crash(*args):
  native(*args)
  os._exit(23)
 with patch.object(moves,'_native_rename',crash):
  d.execute_initial_layout_placement(root,plan=plan,metadata=render_initial_layout_metadata(**inputs('new/retained','components/custom')),expected_plan_identity=identity,acknowledge=True)
 os._exit(99)
plan=review_records.read_initial_layout_placement_plan(store,expected_identity=identity)
def identity_of(path): return canonical_identity(json.loads(path.read_bytes())).uri
reservation_path=next(store.glob('source-place-*'))
reservation=sr.read_source_placement_reservation(root,reservation_path,expected_identity=identity_of(reservation_path/'source.json'))
publication_path=next(p for p in store.glob('runtime-*') if p.is_dir())
observation_path=next(store.glob('runtime-observed-*.json'))
finish=sp.plan_initial_source_recovery(root,reservation,direction='finish')
with se.acquire_initial_source_recovery_execution(
 root,plan=finish,expected_plan_identity=finish.identity,acknowledge=True
) as source:
 source.execute_all()
 result=results.observe_initial_layout_placement(root,plan=plan,reservation_path=reservation.path,expected_reservation_identity=reservation.identity,runtime_publication_path=publication_path,expected_runtime_publication_identity=identity_of(publication_path/'runtime.json'),expected_runtime_observation_identity=identity_of(observation_path),source_journal=source.journal)
 print(result.canonical_bytes.decode(),flush=True)
"""
        command = [
            sys.executable,
            "-c",
            script,
            str(case.root),
            str(case.store),
            str(review),
            plan.identity,
        ]
        crash = subprocess.run(
            [*command, "crash"], capture_output=True, text=True, timeout=90
        )
        self.assertEqual(crash.returncode, 23, crash.stderr)
        review.unlink()  # The fresh finisher must use the durable internal review.
        self.assertTrue((case.root / "literate.project.json").is_file())
        self.assertFalse(
            case.source.exists() and (case.root / "new/retained/src/data").exists()
        )
        finished = subprocess.run(
            [*command, "finish"], capture_output=True, text=True, timeout=120
        )
        self.assertEqual(finished.returncode, 0, finished.stderr)
        result = json.loads(finished.stdout)
        self.assertFalse(result["qualified"])
        journal = read_source_recovery_journal(
            Path(result["source_journal"]["path"]),
            project_root=case.root,
            reservation_path=Path(result["reservation_path"]),
            expected_reservation_identity=result["reservation_identity"],
            expected_identity=result["source_journal"]["identity"],
        )
        from literate_ai.adapters.retained_layout_placement_result import (
            InitialLayoutPlacementResult,
        )

        saved = InitialLayoutPlacementResult(
            canonical_identity(result).uri, canonical_json_bytes(result)
        )
        self.assertEqual(
            observe_initial_layout_placement(
                case.root,
                plan=plan,
                **self.observation_args(saved),
                source_journal=journal,
            ),
            saved,
        )
        with self.assertRaisesRegex(ValueError, "explicit current source journal"):
            observe_initial_layout_placement(
                case.root, plan=plan, **self.observation_args(saved)
            )
        self.assertEqual(
            (case.root / "new/retained/src/data").read_bytes(), b"original bytes\0"
        )

    def test_prerequisites_refuse_before_native_fstat_inspection(self):
        case, _original, metadata, plan = self.fixture()
        with patch.object(
            os, "fstat", side_effect=AssertionError("native fstat before prerequisite")
        ):
            with self.assertRaisesRegex(ValueError, "acknowledgement"):
                driver.execute_initial_layout_placement(
                    case.root,
                    plan=plan,
                    metadata=metadata,
                    expected_plan_identity=plan.identity,
                    acknowledge=False,
                )
            with self.assertRaisesRegex(TypeError, "Typed initial placement plan"):
                driver.execute_initial_layout_placement(
                    case.root,
                    plan={"fake": "plan"},
                    metadata=metadata,
                    expected_plan_identity=plan.identity,
                    acknowledge=True,
                )
            with self.assertRaisesRegex(ValueError, "acknowledgement differs"):
                driver.execute_initial_layout_placement(
                    case.root,
                    plan=plan,
                    metadata=metadata,
                    expected_plan_identity="sha256:" + "0" * 64,
                    acknowledge=True,
                )
