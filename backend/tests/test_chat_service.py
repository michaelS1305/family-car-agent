import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from identity import CurrentUser


def load_chat_service():
    # Load the driver outside patch.dict: restoring sys.modules must not unload
    # newly imported psycopg modules while its C extension retains error types.
    import psycopg_pool
    database_stub = types.ModuleType("database")
    database_stub.pool = Mock()
    database_stub._create_reservation_on_connection = Mock()
    database_stub._lock_reservation_family = Mock()
    database_stub._update_reservation_on_connection = Mock()
    database_stub._cancel_reservation_on_connection = Mock()
    ai_stub = types.ModuleType("ai_service")
    ai_stub.generate_agent_response = Mock(return_value="תשובה")
    ai_stub.AI_MODEL = "gpt-6.1-sol"
    path = Path(__file__).resolve().parents[1] / "chat_service.py"
    spec = importlib.util.spec_from_file_location("chat_service_under_test", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database_stub, "ai_service": ai_stub}):
        spec.loader.exec_module(module)
    module.require_user = Mock()
    module.require_request = Mock()
    return module


chat = load_chat_service()


class DriverImportIsolationTests(unittest.TestCase):
    def test_helper_preserves_driver_modules_in_a_fresh_interpreter(self):
        import subprocess
        code = """import sys
sys.path.insert(0, 'tests')
import test_chat_service
assert 'psycopg' in sys.modules, 'mock scope unloaded the C-backed driver'
assert 'psycopg_pool' in sys.modules
original = sys.modules['psycopg']
import psycopg
assert psycopg is original
"""
        result = subprocess.run([sys.executable, '-c', code],
                                cwd=Path(__file__).parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class ChatOrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.user = CurrentUser(user_id=7, name="מיכאל", family_id=42)
        self.request_id = UUID("0da80a79-74f1-496f-9bd0-dd4ef43d38a7")
        self.cached = {
            "request_id": str(self.request_id),
            "status": "completed",
            "assistant_message": {
                "role": "assistant",
                "content": "cached",
                "created_at": "2026-09-02T12:00:00+00:00",
            },
        }

    def test_completed_request_returns_exact_cached_response(self):
        with patch.object(chat, "_claim_request", return_value={
            "outcome": "completed",
            "response": self.cached,
        }), patch.object(chat, "generate_agent_response") as generate:
            result = chat.process_chat_message(self.request_id, "מי עם הרכב?", self.user)

        self.assertIs(result, self.cached)
        generate.assert_not_called()

    def test_active_processing_request_returns_chat_in_progress(self):
        with patch.object(chat, "_claim_request", return_value={"outcome": "processing"}):
            with self.assertRaises(chat.ChatError) as raised:
                chat.process_chat_message(self.request_id, "מי עם הרכב?", self.user)
        self.assertEqual(raised.exception.code, "CHAT_IN_PROGRESS")
        self.assertEqual(raised.exception.status_code, 409)

    def test_reused_id_with_different_message_is_rejected(self):
        with patch.object(chat, "_claim_request", return_value={"outcome": "message_mismatch"}):
            with self.assertRaises(chat.ChatError) as raised:
                chat.process_chat_message(self.request_id, "הודעה אחרת", self.user)
        self.assertEqual(raised.exception.code, "IDEMPOTENCY_KEY_REUSED")

    def test_reused_id_in_different_family_is_rejected(self):
        with patch.object(chat, "_claim_request", return_value={"outcome": "family_mismatch"}):
            with self.assertRaises(chat.ChatError) as raised:
                chat.process_chat_message(self.request_id, "מי עם הרכב?", self.user)
        self.assertEqual(raised.exception.code, "REQUEST_CONTEXT_CHANGED")

    def test_failed_request_replays_the_stored_failure(self):
        with patch.object(chat, "_claim_request", return_value={
            "outcome": "failed",
            "status_code": 502,
            "error": {"detail": {"code": "AI_UNAVAILABLE", "message": "stored"}},
        }):
            with self.assertRaises(chat.ChatError) as raised:
                chat.process_chat_message(self.request_id, "מי עם הרכב?", self.user)
        self.assertEqual(raised.exception.code, "AI_UNAVAILABLE")
        self.assertEqual(raised.exception.message, "stored")

    def test_expired_lease_takeover_completes_normally(self):
        with patch.object(chat, "_claim_request", return_value={"outcome": "recovered", "id": 11}), \
             patch.object(chat, "_get_completed_action", return_value=None), \
             patch.object(chat, "_load_model_history", return_value=[]), \
             patch.object(chat, "_renew_lease"), \
             patch.object(chat, "generate_agent_response", return_value="מוכן"), \
             patch.object(chat, "_finalize_request", side_effect=lambda _id, _lease, _user, response: response):
            result = chat.process_chat_message(self.request_id, "מי עם הרכב?", self.user)
        self.assertEqual(result["assistant_message"]["content"], "מוכן")

    def test_gemini_failure_before_mutation_is_terminal_and_safe(self):
        with patch.object(chat, "_claim_request", return_value={"outcome": "claimed", "id": 11}), \
             patch.object(chat, "_get_completed_action", return_value=None), \
             patch.object(chat, "_load_model_history", return_value=[]), \
             patch.object(chat, "_renew_lease"), \
             patch.object(chat, "generate_agent_response", side_effect=RuntimeError("provider")), \
             patch.object(chat, "_mark_failed", return_value=True) as mark_failed:
            with self.assertRaises(chat.ChatError) as raised:
                chat.process_chat_message(self.request_id, "מי עם הרכב?", self.user)
        self.assertEqual(raised.exception.code, "AI_UNAVAILABLE")
        mark_failed.assert_called_once()

    def test_chat_request_logs_accumulated_usage_without_message_content(self):
        def generate(
            _message,
            _user,
            _history,
            _dispatcher,
            usage_accumulator=None,
            **_controls,
        ):
            usage_accumulator.add_response(types.SimpleNamespace(
                usage=types.SimpleNamespace(
                    input_tokens=12,
                    output_tokens=4,
                    total_tokens=16, input_tokens_details=types.SimpleNamespace(cached_tokens=0,cache_write_tokens=0), output_tokens_details=types.SimpleNamespace(reasoning_tokens=0),
                )
            ))
            return "מוכן"

        with patch.object(chat, "_claim_request", return_value={
            "outcome": "claimed",
            "id": 11,
        }), patch.object(chat, "_get_completed_action", return_value=None), \
             patch.object(chat, "_load_model_history", return_value=[]), \
             patch.object(chat, "_renew_lease"), \
             patch.object(chat, "generate_agent_response", side_effect=generate), \
             patch.object(
                 chat,
                 "_finalize_request",
                 side_effect=lambda _id, _lease, _user, response: response,
             ), self.assertLogs(chat.usage_logger, level="INFO") as captured:
            chat.process_chat_message(
                self.request_id,
                "private family message",
                self.user,
            )

        usage_log = next(
            line for line in captured.output if "operation=ai_usage" in line
        )
        self.assertIn("input_tokens=12", usage_log)
        self.assertIn("output_tokens=4", usage_log)
        self.assertIn("total_tokens=16", usage_log)
        self.assertNotIn("private family message", usage_log)

    def test_failure_after_committed_mutation_uses_deterministic_fallback(self):
        action = {
            "action_type": "create_reservation",
            "result": {"success": True, "code": "RESERVATION_CREATED"},
        }
        with patch.object(chat, "_claim_request", return_value={"outcome": "claimed", "id": 11}), \
             patch.object(chat, "_get_completed_action", side_effect=[None, action]), \
             patch.object(chat, "_load_model_history", return_value=[]), \
             patch.object(chat, "_renew_lease"), \
             patch.object(chat, "generate_agent_response", side_effect=RuntimeError("after tool")), \
             patch.object(chat, "_finalize_request", side_effect=lambda _id, _lease, _user, response: response), \
             patch.object(chat, "_mark_failed") as mark_failed:
            result = chat.process_chat_message(self.request_id, "תזמין", self.user)
        self.assertEqual(result["assistant_message"]["content"], "ההזמנה נוצרה בהצלחה.")
        mark_failed.assert_not_called()


    def test_user_without_family_fails_closed_before_claim(self):
        with patch.object(chat, "_claim_request") as claim:
            with self.assertRaises(chat.ChatError) as raised:
                chat.process_chat_message(
                    self.request_id,
                    "מי עם הרכב?",
                    CurrentUser(user_id=7, name="מיכאל", family_id=None),
                )
        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.code, "FAMILY_REQUIRED")
        claim.assert_not_called()

    def test_finalization_failure_after_mutation_is_recoverable(self):
        action = {
            "action_type": "update_reservation",
            "result": {"success": True, "code": "RESERVATION_UPDATED"},
        }
        with patch.object(chat, "_claim_request", return_value={"outcome": "recovered", "id": 11}), \
             patch.object(chat, "_get_completed_action", return_value=action), \
             patch.object(chat, "_finalize_request", side_effect=RuntimeError("database unavailable")):
            with self.assertRaises(chat.ChatError) as raised:
                chat.process_chat_message(self.request_id, "עדכן", self.user)
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.code, "CHAT_RECOVERY_REQUIRED")

    def test_safe_failure_logging_includes_stage_without_credentials(self):
        error = RuntimeError("Authorization: Bearer private-access-token")
        error.chat_stage = "ai_initial_call"
        error.ai_model = "gpt-6.1-sol"
        error.ai_api_key_configured = True

        with self.assertLogs(chat.logger, level="WARNING") as captured:
            chat._log_chat_processing_failure(
                error,
                "finalization",
                self.request_id,
                11,
            )

        log_line = captured.output[0]
        self.assertIn("operation=process_chat_message", log_line)
        self.assertIn("stage=ai_initial_call", log_line)
        self.assertIn("exception_class=RuntimeError", log_line)
        self.assertIn("request_id=0da80a79-74f1-496f-9bd0-dd4ef43d38a7", log_line)
        self.assertIn("chat_request_id=11", log_line)
        self.assertIn("safe_message=[redacted]", log_line)
        self.assertNotIn("private-access-token", log_line)

    def test_provider_text_is_never_logged(self):
        provider_error_type = type(
            "ClientError",
            (RuntimeError,),
            {"__module__": "openai"},
        )
        error = provider_error_type(
            "רחוב הרצל 12 מיכאל prompt fragment unlabeled123456 RESOURCE_EXHAUSTED"
        )
        error.code = 429

        with self.assertLogs(chat.logger, level="WARNING") as captured:
            chat._log_chat_processing_failure(
                error,
                "ai_initial_call",
                self.request_id,
                11,
            )

        self.assertIn("provider_status=429", captured.output[0])
        for private in ('הרצל', 'מיכאל', 'prompt fragment', 'unlabeled123456', 'RESOURCE_EXHAUSTED'):
            self.assertNotIn(private, captured.output[0])




class Cursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return list(self.row or [])




class ConnectionContext:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, _type, _value, _traceback):
        return False


class HistoryConnection:
    def __init__(self, rows):
        self.rows = rows
        self.sql = None
        self.parameters = None

    def execute(self, sql, parameters=()):
        self.sql = " ".join(sql.split())
        self.parameters = parameters
        return Cursor(self.rows)


class MutationBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.user = CurrentUser(user_id=7, name="Synthetic", family_id=42)








    def test_history_is_scoped_ordered_and_excludes_processing_requests(self):
        rows = [
            ("request-2", "failed", "user", "שאלה שנכשלה", "two"),
            ("request-1", "completed", "assistant", "תשובה", "one"),
        ]
        connection = HistoryConnection(rows)
        chat.pool.connection.return_value = ConnectionContext(connection)

        history = chat.get_chat_history(self.user, 500)

        self.assertEqual(connection.parameters, (7, 7, 42, 50))
        self.assertIn("cr.status IN ('completed', 'failed')", connection.sql)
        self.assertIn("ORDER BY cm.id DESC", connection.sql)
        self.assertEqual(history[0]["request_id"], "request-1")
        self.assertEqual(history[1]["request_status"], "failed")


if __name__ == "__main__":
    unittest.main()
