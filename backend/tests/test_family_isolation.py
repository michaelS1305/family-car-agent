from uuid import uuid4
from vehicle_admission import AdmissionResult
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from ai_usage import AIUsageTotals
from identity import CurrentUser
from tests.test_database_atomic_creation import database


class Cursor:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class Transaction:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class IsolationState:
    def __init__(self):
        self.users = {
            1: {"name": "A1", "family_id": 10},
            2: {"name": "A2", "family_id": 10},
            3: {"name": "B1", "family_id": 20},
        }
        self.reservations = {
            101: {
                "user_id": 1,
                "start": "2026-09-03T10:00:00",
                "end": "2026-09-03T11:00:00",
                "status": "active",
            },
            202: {
                "user_id": 3,
                "start": "2026-09-03T10:00:00",
                "end": "2026-09-03T11:00:00",
                "status": "active",
            },
        }
        self.events = [
            ("A1", "connected", "2026-09-03T08:00:00", 1, 10),
            ("B1", "connected", "2026-09-03T09:00:00", 3, 20),
        ]
        self.messages = {
            1: [("user", "A private")],
            3: [("user", "B private")],
        }


class IsolationConnection:
    def __init__(self, state):
        self.state = state

    def transaction(self):
        return Transaction()

    def execute(self, sql, parameters=()):
        compact = " ".join(sql.split())
        if 'pg_advisory_xact_lock' in compact or 'SELECT id FROM families' in compact:
            return Cursor()

        if "SET status = 'cancelled'" in compact:
            reservation_id, user_id, family_id = parameters
            reservation = self.state.reservations.get(reservation_id)
            if (
                reservation
                and reservation["user_id"] == user_id
                and self.state.users[user_id]["family_id"] == family_id
                and reservation["status"] == "active"
            ):
                reservation["status"] = "cancelled"
                return Cursor([(reservation_id,)])
            return Cursor()

        if "SELECT r.id, r.start_time, r.end_time, r.vehicle_id FROM reservations AS r" in compact:
            reservation_id, user_id, family_id = parameters
            reservation = self.state.reservations.get(reservation_id)
            allowed = (
                reservation
                and reservation["user_id"] == user_id
                and self.state.users[user_id]["family_id"] == family_id
                and reservation["status"] == "active"
            )
            return Cursor([(reservation_id, reservation["start"], reservation["end"], None)] if allowed else [])

        if "SET start_time = %s" in compact:
            start, end, vehicle_id, reservation_id, user_id, family_id = parameters
            reservation = self.state.reservations.get(reservation_id)
            if (
                reservation
                and reservation["user_id"] == user_id
                and self.state.users[user_id]["family_id"] == family_id
                and reservation["status"] == "active"
            ):
                reservation["start"] = start
                reservation["end"] = end
                return Cursor([(reservation_id,)])
            return Cursor()

        if "SELECT r.id, r.user_id, r.start_time, r.end_time" in compact:
            family_id, end, start, vehicle_id, _, *excluded = parameters
            rows = []
            for reservation_id, reservation in self.state.reservations.items():
                owner = self.state.users[reservation["user_id"]]
                if (
                    owner["family_id"] == family_id
                    and reservation["status"] == "active"
                    and reservation["start"] < end
                    and reservation["end"] > start
                    and (not excluded or reservation_id != excluded[0])
                ):
                    rows.append(
                        (
                            reservation_id,
                            reservation["user_id"],
                            reservation["start"],
                            reservation["end"],
                        )
                    )
            return Cursor(rows[:1])

        if "SELECT r.id, r.user_id, u.name" in compact:
            family_id = parameters[0]
            rows = []
            for reservation_id, reservation in self.state.reservations.items():
                owner = self.state.users[reservation["user_id"]]
                if owner["family_id"] == family_id:
                    rows.append(
                        (
                            reservation_id,
                            reservation["user_id"],
                            owner["name"],
                            reservation["start"],
                            reservation["end"],
                            reservation["status"],
                        )
                    )
            return Cursor(rows)

        if "SELECT r.id, r.start_time, r.end_time, r.status" in compact:
            user_id, family_id = parameters
            rows = []
            for reservation_id, reservation in self.state.reservations.items():
                owner = self.state.users[reservation["user_id"]]
                if reservation["user_id"] == user_id and owner["family_id"] == family_id:
                    rows.append(
                        (
                            reservation_id,
                            reservation["start"],
                            reservation["end"],
                            reservation["status"],
                        )
                    )
            return Cursor(rows)

        if "FROM vehicle_events" in compact or "FROM vehicle_driver_sessions" in compact:
            family_id = parameters[0]
            family_events = [event for event in self.state.events if event[4] == family_id]
            if "u.name,s.user_id" in compact:
                return Cursor([(event[0], event[3]) for event in reversed(family_events)])
            return Cursor([(event[0], 'take' if event[1] == 'connected' else 'return', datetime.fromisoformat(event[2]), 'Car', 'ref') for event in reversed(family_events)])

        if "FROM conversation_messages" in compact:
            user_id = parameters[0]
            return Cursor(list(reversed(self.state.messages.get(user_id, []))))

        raise AssertionError(f"Unexpected SQL: {compact}")


class IsolationPool:
    def __init__(self, state):
        self.connection_value = IsolationConnection(state)

    def connection(self):
        connection = self.connection_value

        class Context:
            def __enter__(self):
                return connection

            def __exit__(self, exc_type, exc_value, traceback):
                return False

        return Context()


class DatabaseFamilyIsolationTests(unittest.TestCase):
    def setUp(self):
        self.clock_patch = patch.object(database, "reservation_now", return_value=datetime(2026, 9, 3))
        self.clock_patch.start()
        self.addCleanup(self.clock_patch.stop)
        self.state = IsolationState()
        self.pool_patch = patch.object(database, "pool", IsolationPool(self.state))
        self.pool_patch.start()

    def tearDown(self):
        self.pool_patch.stop()

    def test_family_reservation_reads_are_isolated_both_directions(self):
        self.assertEqual(
            [row[0] for row in database.get_family_reservations(10)],
            [101],
        )
        self.assertEqual(
            [row[0] for row in database.get_family_reservations(20)],
            [202],
        )
        self.assertEqual(
            [row[0] for row in database.get_user_reservations(1, 10)],
            [101],
        )
        self.assertEqual(database.get_user_reservations(1, 20), [])
        self.assertEqual(
            [row[0] for row in database.get_user_reservations(3, 20)],
            [202],
        )
        self.assertEqual(database.get_user_reservations(3, 10), [])

    def test_cross_family_cancel_and_missing_id_are_indistinguishable(self):
        cases = ((1, 10, 202), (3, 20, 101))
        for user_id, family_id, foreign_id in cases:
            with self.subTest(user_id=user_id):
                before = dict(self.state.reservations[foreign_id])
                foreign = database.cancel_reservation(
                    foreign_id,
                    user_id,
                    family_id,
                )
                missing = database.cancel_reservation(
                    999999,
                    user_id,
                    family_id,
                )
                self.assertEqual(foreign, missing)
                self.assertEqual(self.state.reservations[foreign_id], before)

    def test_cross_family_update_and_missing_id_are_indistinguishable(self):
        cases = ((1, 10, 202), (3, 20, 101))
        for user_id, family_id, foreign_id in cases:
            with self.subTest(user_id=user_id):
                before = dict(self.state.reservations[foreign_id])
                foreign = database.update_reservation(
                    foreign_id,
                    user_id,
                    family_id,
                    "2026-09-04T10:00:00",
                    "2026-09-04T11:00:00",
                )
                missing = database.update_reservation(
                    999999,
                    user_id,
                    family_id,
                    "2026-09-04T10:00:00",
                    "2026-09-04T11:00:00",
                )
                self.assertEqual(foreign, missing)
                self.assertEqual(self.state.reservations[foreign_id], before)

    def test_conflicts_do_not_cross_family_boundaries(self):
        self.assertEqual(
            database.get_conflicting_reservation(
                10,
                "2026-09-03T10:15:00",
                "2026-09-03T10:45:00",
            )[0],
            101,
        )
        self.state.reservations[101]["status"] = "cancelled"
        self.assertIsNone(
            database.get_conflicting_reservation(
                10,
                "2026-09-03T10:15:00",
                "2026-09-03T10:45:00",
            )
        )
        self.state.reservations[101]["status"] = "active"
        self.assertEqual(
            database.get_conflicting_reservation(
                20,
                "2026-09-03T10:15:00",
                "2026-09-03T10:45:00",
            )[0],
            202,
        )
        self.state.reservations[202]["status"] = "cancelled"
        self.assertIsNone(
            database.get_conflicting_reservation(
                20,
                "2026-09-03T10:15:00",
                "2026-09-03T10:45:00",
            )
        )

    def test_authorized_mutations_still_work(self):
        updated = database.update_reservation(
            101,
            1,
            10,
            "2026-09-04T10:00:00",
            "2026-09-04T11:00:00",
        )
        cancelled = database.cancel_reservation(202, 3, 20)

        self.assertTrue(updated["success"])
        self.assertEqual(
            self.state.reservations[101]["start"],
            "2026-09-04T10:00:00",
        )
        self.assertTrue(cancelled["success"])
        self.assertEqual(self.state.reservations[202]["status"], "cancelled")

    def test_car_status_and_history_are_family_scoped(self):
        self.assertEqual(database.get_active_driver(10), ("A1", 1))
        self.assertEqual(database.get_active_driver(20), ("B1", 3))
        self.assertEqual(database.get_recent_events(10), [("A1", "take", "2026-09-03T08:00:00", 'Car', 'ref')])
        self.assertEqual(database.get_recent_events(20), [("B1", "take", "2026-09-03T09:00:00", 'Car', 'ref')])

    def test_conversation_history_is_user_specific(self):
        self.assertEqual(database.get_recent_conversation(1), [("user", "A private")])
        self.assertEqual(database.get_recent_conversation(3), [("user", "B private")])


def load_car_service(database_stub, push_service_stub):
    path = Path(__file__).resolve().parents[1] / "car_service.py"
    spec = importlib.util.spec_from_file_location("isolated_car_service", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(
        sys.modules,
        {"database": database_stub, "push_service": push_service_stub},
    ):
        spec.loader.exec_module(module)
    return module


class CarAndNotificationIsolationTests(unittest.TestCase):
    def setUp(self):
        self.database_stub = types.ModuleType("database")
        self.database_stub.get_active_driver = Mock(return_value=None)
        self.database_stub.admit_car_transition_request = Mock(
            return_value={"admitted": True}
        )
        self.database_stub.CarTransitionBusyError = type(
            "CarTransitionBusyError", (Exception,), {}
        )
        self.database_stub.apply_carplay_transition = Mock(
            return_value=(AdmissionResult('accepted', 'accepted', 'opened'), 101, '2026-09-06T10:00:00'))
        self.acquisition = uuid4()
        self.database_stub.get_user_by_token = Mock()
        self.database_stub.get_family_by_id = Mock()
        self.push_service_stub = types.ModuleType("push_service")
        self.push_service_stub.dispatch_car_transition_notification = Mock()
        self.service = load_car_service(self.database_stub, self.push_service_stub)

    def test_connect_derives_family_from_token_user_both_directions(self):
        for token, user in (
            ("token-a", (1, "A1", 10)),
            ("token-b", (3, "B1", 20)),
        ):
            with self.subTest(token=token):
                self.database_stub.get_user_by_token.return_value = user
                self.database_stub.apply_carplay_transition.reset_mock()
                self.push_service_stub.dispatch_car_transition_notification.reset_mock()
                self.service.connect_user(token, self.acquisition)
                self.database_stub.apply_carplay_transition.assert_called_once_with(
                    token, self.acquisition, disconnect=False
                )
                self.database_stub.admit_car_transition_request.assert_called_with(
                    user[0], user[2]
                )
                self.push_service_stub.dispatch_car_transition_notification.assert_called_once_with(
                    family_id=user[2],
                    actor_user_id=user[0],
                    actor_name=user[1],
                    event_id=101,
                    transition="connected",
                )

    def test_notification_dispatch_uses_canonical_family_and_actor(self):
        self.database_stub.get_user_by_token.return_value = (1, "A1", 10)

        self.service.connect_user("token-a", self.acquisition)

        self.push_service_stub.dispatch_car_transition_notification.assert_called_once_with(
            family_id=10,
            actor_user_id=1,
            actor_name="A1",
            event_id=101,
            transition="connected",
        )

    def test_duplicate_connect_produces_no_notification(self):
        self.database_stub.get_user_by_token.return_value = (1, "A1", 10)
        self.database_stub.apply_carplay_transition.return_value = (AdmissionResult('retry', 'accepted'), 101, 'time')

        result = self.service.connect_user("token-a", self.acquisition)

        self.assertEqual(result["message"], "הפעולה כבר טופלה")
        self.database_stub.admit_car_transition_request.assert_called_once_with(1, 10)
        self.push_service_stub.dispatch_car_transition_notification.assert_not_called()

    def test_valid_final_disconnect_notifies_only_after_atomic_transition(self):
        self.database_stub.get_user_by_token.return_value = (1, "A1", 10)
        self.database_stub.get_active_driver.return_value = ("A1", 1)
        self.database_stub.get_family_by_id.return_value = (
            10, "Family", "code", 31.0, 35.0
        )
        self.database_stub.apply_carplay_transition.return_value = (AdmissionResult('accepted', 'accepted', 'returned'), 102, 'time')

        result = self.service.disconnect_user("token-a", 31.0, 35.0, acquisition_id=self.acquisition)

        self.assertEqual(result["message"], "הרכב שוחרר בהצלחה")
        self.database_stub.apply_carplay_transition.assert_called_once_with('token-a', self.acquisition, disconnect=True)
        self.database_stub.admit_car_transition_request.assert_called_once_with(1, 10)
        self.push_service_stub.dispatch_car_transition_notification.assert_called_once_with(
            family_id=10,
            actor_user_id=1,
            actor_name="A1",
            event_id=102,
            transition="disconnected",
        )

    def test_disconnect_race_that_is_already_available_produces_no_notification(self):
        self.database_stub.get_user_by_token.return_value = (1, "A1", 10)
        self.database_stub.get_active_driver.return_value = ("A1", 1)
        self.database_stub.get_family_by_id.return_value = (
            10, "Family", "code", 31.0, 35.0
        )
        self.database_stub.apply_carplay_transition.return_value = (AdmissionResult('accepted', 'accepted', 'already_ended'), 102, 'time')

        result = self.service.disconnect_user("token-a", 31.0, 35.0, acquisition_id=self.acquisition)

        self.assertEqual(result, {"message": "הפעולה כבר טופלה"})
        self.push_service_stub.dispatch_car_transition_notification.assert_not_called()


def load_ai_service(database_stub, model):
    path = Path(__file__).resolve().parents[1] / "ai_service.py"
    spec = importlib.util.spec_from_file_location("isolated_ai_service", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules,{"database":database_stub}):
        spec.loader.exec_module(module)
    return module








class AIToolBoundaryTests(unittest.TestCase):
    def test_legacy_dispatcher_has_no_execution_capability(self):
        service=load_ai_service(types.ModuleType('database'),Mock())
        dispatcher=Mock()
        reply=service.generate_agent_response('yes',CurrentUser(user_id=1,name='synthetic',family_id=10),[],dispatcher)
        dispatcher.assert_not_called()
        self.assertIn('לא בוצעה פעולה',reply)

    def test_no_family_fails_closed(self):
        service=load_ai_service(types.ModuleType('database'),Mock())
        with self.assertRaises(ValueError):service.generate_agent_response('test',CurrentUser(user_id=1,name='synthetic',family_id=None),[])
