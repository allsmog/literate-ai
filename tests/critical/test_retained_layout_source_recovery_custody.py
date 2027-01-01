"""Fresh recovery leases remain live after actual source relocation."""

import os
import pickle
import unittest

from literate_ai._cache_lock import CacheLockError
from literate_ai._portable_lock import acquire_file_lock as _acquire
from literate_ai._portable_lock import release_file_lock as _release
from literate_ai.adapters.retained_layout_source_recovery_custody import (
    acquire_initial_source_recovery_custody,
)
from literate_ai.adapters.retained_layout_source_recovery_plan import (
    plan_initial_source_recovery,
)
from tests.critical import test_retained_layout_source_observation as fixtures


@unittest.skipIf(os.name == "nt", "Source recovery requires POSIX leases")
class InitialSourceRecoveryCustodyTests(unittest.TestCase):
    def fixture(self):
        helper = fixtures.SourcePlacementObservationTests()
        self.addCleanup(helper.doCleanups)
        case, intent, source_plan = helper.fixture("new/retained")
        with case.acquire(intent, source_plan) as owner:
            owner.place_all()
            stored = owner.stored
        plan = plan_initial_source_recovery(case.root, stored, direction="rollback")
        return case, plan

    def acquire(self, case, plan, **overrides):
        options = {
            "plan": plan,
            "expected_plan_identity": plan.identity,
            "acknowledge": True,
        }
        options.update(overrides)
        return acquire_initial_source_recovery_custody(case.root, **options)

    def test_real_moved_source_recovery_holds_all_five_leases_without_writes(self):
        case, plan = self.fixture()
        before = case.project_snapshot()
        with self.acquire(case, plan) as owner:
            owner.revalidate()
            self.assertEqual(len(owner._pins), 5)
            paths = [access.root / name for access, _, name, _, _ in owner._pins]
            for path in paths:
                case.lease(path, busy=True)
            self.assertEqual(case.project_snapshot(), before)
            self.assertFalse(hasattr(owner, "place_all"))
            self.assertFalse(hasattr(owner, "execute"))
        for path in paths:
            case.lease(path, busy=False)
        self.assertEqual(case.project_snapshot(), before)

    def test_acknowledgement_and_exact_identity_are_required_before_any_owner(self):
        case, plan = self.fixture()
        before = case.project_snapshot()
        for options in (
            {"acknowledge": False},
            {"expected_plan_identity": "sha256:" + "f" * 64},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                with self.acquire(case, plan, **options):
                    self.fail("Unacknowledged recovery owner yielded")
        self.assertEqual(case.project_snapshot(), before)

    def test_each_contended_existing_lease_refuses_and_releases_earlier_pins(self):
        case, plan = self.fixture()
        with self.acquire(case, plan) as owner:
            paths = [access.root / name for access, _, name, _, _ in owner._pins]
        before = case.project_snapshot()
        for path in paths:
            with self.subTest(path=path.name):
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    _acquire(descriptor, path, timeout_seconds=0)
                    with self.assertRaises(CacheLockError):
                        with self.acquire(case, plan):
                            self.fail("Contended recovery owner yielded")
                finally:
                    _release(descriptor)
                    os.close(descriptor)
                for released in paths:
                    case.lease(released, busy=False)
        self.assertEqual(case.project_snapshot(), before)

    def test_scope_fork_serialization_and_binding_mutation_cannot_restore_owner(self):
        case, plan = self.fixture()
        with self.acquire(case, plan) as owner:
            with self.assertRaises(TypeError):
                pickle.dumps(owner)
            with self.assertRaises(AttributeError):
                owner.root = case.store
            child = os.fork()
            if child == 0:
                try:
                    owner.revalidate()
                except ValueError:
                    os._exit(23)
                os._exit(99)
            _, status = os.waitpid(child, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 23)
            owner.revalidate()
        with self.assertRaises(ValueError):
            owner.revalidate()

    def test_changed_moved_source_refuses_within_live_leases_and_preserves_edit(self):
        case, plan = self.fixture()
        with self.acquire(case, plan) as owner:
            moved = case.root / "new/retained/src/data"
            moved.write_bytes(b"foreign recovery input")
            with self.assertRaises(ValueError):
                owner.revalidate()
            self.assertEqual(moved.read_bytes(), b"foreign recovery input")

    def test_same_byte_source_record_replacement_invalidates_live_owner(self):
        case, plan = self.fixture()
        with self.acquire(case, plan) as owner:
            path = owner.reservation.path / "source.json"
            replacement = case.base / "replacement"
            raw = path.read_bytes()
            replacement.write_bytes(raw)
            replacement.chmod(0o600)
            os.replace(replacement, path)
            with self.assertRaises(ValueError):
                owner.revalidate()
            self.assertEqual(path.read_bytes(), raw)
