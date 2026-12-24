import operational_checks
from ai_consent import ConsentRequired
import json
import os
import logging
import time
from datetime import datetime, timezone
from uuid import UUID, uuid4

from ai_service import AI_MODEL, generate_agent_response
from agent_result import AgentResponse
from database import (
    pool,
)
from ai_capacity import ProviderCalls, CapacityUnavailable, AttemptExpired
from environment import EnvironmentUnavailable
from ai_budget import BudgetUnavailable
from ai_usage import AIUsageTotals, log_ai_usage
from agent_diagnostics import usage_logger, event
from identity import CurrentUser
from deletion_gate import require_user, require_request, IdentityUnavailable


logger = logging.getLogger(__name__)

CHAT_LEASE_SECONDS = 120
CHAT_HISTORY_LIMIT = 30
MODEL_HISTORY_LIMIT = 10
RESERVATION_LOCK_NAMESPACE = 1178686274


class ChatError(Exception):
    def __init__(self, status_code, code, message, retry_after_seconds=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retry_after_seconds = retry_after_seconds

    def detail(self):
        detail = {"code": self.code, "message": self.message}
        if getattr(self,'safe_retry_offer',None) is not None:
            detail['safe_retry']=self.safe_retry_offer
        if self.retry_after_seconds is not None:
            detail["retry_after_seconds"] = self.retry_after_seconds
        return detail


class ChatLeaseLostError(ChatError):
    def __init__(self):
        super().__init__(
            409,
            "CHAT_LEASE_LOST",
            "הבקשה ממשיכה בעיבוד במקום אחר. נסו שוב בעוד רגע.",
            2,
        )


def _log_chat_processing_failure(
    error,
    stage,
    request_id,
    chat_request_id=None,
):
    # Provider metadata is untrusted too. Never stringify an exception/body.
    try:
        proposed_stage = getattr(error, "chat_stage", stage)
        safe_stage = proposed_stage if type(proposed_stage) is str and proposed_stage in {
            "ai_initial_call", "ai_followup_call", "ai_final_response", "finalization", "generation",
            "claim", "claim_recovery", "history", "read_tool", "mutation_tool",
            "temporal_resolution", "proposal_preparation", "confirmation", "response_parsing",
        } else "unknown"
        code = getattr(error, "status_code", getattr(error, "code", None))
        safe_code = code if type(code) is int and 100 <= code <= 599 else None
        name = type(error).__name__
        safe_class = name if name in {"RuntimeError", "TimeoutError", "ClientError", "ServerError", "APIError", "APIConnectionError", "APITimeoutError", "RateLimitError", "AuthenticationError", "PermissionDeniedError", "InternalServerError", "BadRequestError", "NotFoundError", "UnprocessableEntityError", "ValueError", "AgentInputLimit", "ValidationError", "OperationalError", "InterfaceError", "ProposalError", "TemporalClarification"} else "OtherError"
        from agent_diagnostics import TOOLS,REASONS,provider_error_metadata
        provider_metadata = provider_error_metadata(error)
        tool=getattr(error,'chat_tool',None)
        tool=tool if type(tool) is str and tool in TOOLS else 'unknown'
        category=getattr(error,'chat_failure_category',None)
        category=category if category in ('database_timeout','database_failure','validation_failure','application_failure') else 'unknown'
        reason=getattr(error,'chat_failure_reason',None)
        reason=reason if type(reason) is str and reason in REASONS else 'UNCLASSIFIED'
        logger.warning(
        "Chat processing failed operation=process_chat_message stage=%s "
        "exception_class=%s tool=%s failure_category=%s failure_reason=%s "
        "provider_status=%s request_id=%s chat_request_id=%s "
        "ai_model=%s ai_api_key_configured=%s safe_message=%s "
        "provider_error_code=%s provider_error_type=%s provider_error_param=%s provider_request_id=%s",
        safe_stage,
        safe_class,
        tool, category, reason,
        safe_code,
        request_id,
        chat_request_id,
        AI_MODEL,
        bool(os.environ.get("OPENAI_API_KEY", "").strip()),
        "[redacted]",
        provider_metadata["provider_error_code"],
        provider_metadata["provider_error_type"],
        provider_metadata["provider_error_param"],
        provider_metadata["provider_request_id"],
        )
    except Exception:
        pass  # Observability must not mask the original processing failure.


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _active_attempts(conn, user_id):
    return conn.execute(
        """SELECT count(*) FROM (
            SELECT id, lease_token FROM chat_requests
            WHERE user_id = %s AND status = 'processing'
              AND lease_expires_at > clock_timestamp()
            UNION
            SELECT cr.id, p.attempt_token FROM ai_call_permits p
            JOIN chat_requests cr ON cr.id = p.chat_request_id
            WHERE cr.user_id = %s AND p.expires_at > clock_timestamp()
        ) occupied""", (user_id, user_id),
    ).fetchone()[0]


def _valid_completed_action(row):
    return (
        row is not None
        and row[0] in {"create_reservation", "update_reservation", "cancel_reservation",
                      "create_maintenance", "update_maintenance", "complete_maintenance", "delete_maintenance"}
        and isinstance(row[1], dict)
        and type(row[1].get("success")) is bool
        and isinstance(row[1].get("code"), str)
    )


def _consent_required(conn, user_id):
    from ai_consent import require
    try: require(conn,user_id)
    except ConsentRequired:
        raise ChatError(409,'AI_CONSENT_REQUIRED','נדרשת הסכמה להעברת מידע ל־OpenAI לצורך שימוש בסוכן.') from None


def _claim_request(current_user, request_id, message, lease_token, *, display_message=None, started_at=None, recovery_protocol=None, retry_failed_attempt=None, requires_ai=False):
    with pool.connection() as conn:
        with conn.transaction():
            require_user(conn, current_user.user_id)
            conn.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                         (1178686275, current_user.user_id))
            from chat_recovery import enabled as recovery_enabled, admission
            if retry_failed_attempt is not None:
                if not recovery_enabled():
                    raise ChatError(409,'SAFE_RETRY_UNAVAILABLE','יש לרענן את השיחה.')
                from chat_safe_retry import claim as retry_claim
                accepted=retry_claim(conn,current_user,request_id,message,retry_failed_attempt,lease_token,recovery_protocol)
                if accepted is not None: return accepted
            if recovery_enabled():
                settled = admission(conn, current_user, request_id, message, started_at, recovery_protocol)
                if settled is not None:
                    return {"outcome": "completed", "response": settled}
            existing = conn.execute(
                """SELECT id, family_id, original_message, status, final_response,
                          error_http_status, error_payload,
                          lease_expires_at <= clock_timestamp(), processing_attempts
                   FROM chat_requests WHERE user_id = %s AND request_id = %s FOR UPDATE""",
                (current_user.user_id, request_id),
            ).fetchone()
            if existing:
                database_id, family_id, stored_message, status, response, http_status, error, expired, attempts = existing
                if family_id != current_user.family_id:
                    return {"outcome": "family_mismatch"}
                if stored_message != message:
                    return {"outcome": "message_mismatch"}
                if status == "completed":
                    return {"outcome": "completed", "response": response}
                if status == "failed":
                    return {"outcome": "failed", "status_code": http_status, "error": error}
                if not expired:
                    return {"outcome": "processing"}
                action = conn.execute(
                    """SELECT action_type, result FROM chat_tool_actions
                       WHERE chat_request_id = %s AND status = 'completed' FOR UPDATE""",
                    (database_id,),
                ).fetchone()
                if _valid_completed_action(action):
                    # Finalization ONLY under the request lock: no new attempt,
                    # lease, model, permit, dispatcher or mutation replay.
                    response = _response(request_id, _fallback_for_action(
                        {"action_type": action[0], "result": action[1]}))
                    assistant = response["assistant_message"]
                    conn.execute(
                        """INSERT INTO conversation_messages
                           (user_id, role, content, created_at, chat_request_id)
                           VALUES (%s, 'assistant', %s, %s, %s)""",
                        (current_user.user_id, assistant["content"], assistant["created_at"], database_id),
                    )
                    conn.execute(
                        """UPDATE chat_requests SET status = 'completed', final_response = %s::jsonb,
                           completed_at = clock_timestamp(), updated_at = clock_timestamp()
                           WHERE id = %s""", (_json(response), database_id),
                    )
                    return {"outcome": "completed", "response": response}
                if attempts >= 3:
                    detail = {"detail": {"code": "CHAT_ATTEMPTS_EXHAUSTED",
                              "message": "לא ניתן להמשיך את הבקשה הזו. אפשר לשלוח הודעה חדשה."}}
                    conn.execute(
                        """UPDATE chat_requests SET status = 'failed', error_http_status = 409,
                           error_payload = %s::jsonb, completed_at = clock_timestamp(),
                           updated_at = clock_timestamp() WHERE id = %s""",
                        (_json(detail), database_id),
                    )
                    return {"outcome": "failed", "status_code": 409, "error": detail}
                retained = conn.execute(
                    """SELECT 1 FROM ai_call_permits WHERE chat_request_id = %s
                       AND expires_at > clock_timestamp()""", (database_id,),
                ).fetchone()
                if retained:
                    raise ChatError(503, "AI_CAPACITY_UNAVAILABLE", "הבקשה עדיין מתאוששת. נסו שוב בעוד רגע.", 5)
                if _active_attempts(conn, current_user.user_id) >= 2:
                    raise ChatError(429, "CHAT_CONCURRENCY_LIMITED", "יש הודעות שעדיין בעיבוד. נסו שוב בעוד רגע.", 5)
                if requires_ai and not conn.execute('SELECT 1 FROM chat_action_proposals WHERE origin_request_id=%s',(database_id,)).fetchone():
                    _consent_required(conn,current_user.user_id)
                conn.execute(
                    """UPDATE chat_requests SET lease_token = %s,
                       lease_expires_at = clock_timestamp() + INTERVAL '120 seconds',
                       processing_attempts = processing_attempts + 1, updated_at = clock_timestamp()
                       WHERE id = %s""", (lease_token, database_id),
                )
                return {"outcome": "recovered", "id": database_id}
            if requires_ai:
                _consent_required(conn,current_user.user_id)
            count = conn.execute(
                """SELECT count(*) FROM chat_requests WHERE user_id = %s
                   AND created_at > clock_timestamp() - INTERVAL '60 seconds'""",
                (current_user.user_id,),
            ).fetchone()[0]
            if count >= 10:
                raise ChatError(429, "CHAT_RATE_LIMITED", "נשלחו הרבה הודעות. נסו שוב בעוד דקה.", 60)
            if _active_attempts(conn, current_user.user_id) >= 2:
                raise ChatError(429, "CHAT_CONCURRENCY_LIMITED", "יש הודעות שעדיין בעיבוד. נסו שוב בעוד רגע.", 5)
            if recovery_enabled():
                conn.execute("SELECT set_config('fca.chat_started_at',%s,true)", (started_at or '',))
            created = conn.execute(
                """INSERT INTO chat_requests
                   (request_id, user_id, family_id, status, original_message, lease_token,
                    lease_expires_at, processing_attempts, created_at)
                   VALUES (%s, %s, %s, 'processing', %s, %s,
                           clock_timestamp() + INTERVAL '120 seconds', 1, clock_timestamp())
                   RETURNING id""",
                (request_id, current_user.user_id, current_user.family_id, message, lease_token),
            ).fetchone()
            conn.execute(
                """INSERT INTO conversation_messages (user_id, role, content, created_at, chat_request_id)
                   VALUES (%s, 'user', %s, %s, %s)""",
                (current_user.user_id, message if display_message is None else display_message, datetime.now(timezone.utc).isoformat(), created[0]),
            )
            return {"outcome": "claimed", "id": created[0]}


def _renew_lease(chat_request_id, lease_token):
    """Compatibility name: checks ownership/deadline; never extends the lease."""
    with pool.connection() as conn:
        require_request(conn, chat_request_id)
        renewed = conn.execute(
            """
            SELECT id FROM chat_requests
            WHERE id = %s
              AND status = 'processing'
              AND lease_token = %s
              AND lease_expires_at - INTERVAL '45 seconds' > clock_timestamp()
            """,
            (chat_request_id, lease_token),
        ).fetchone()
    if not renewed:
        raise ChatLeaseLostError()


def _check_attempt_on_connection(conn, chat_request_id, lease_token):
    if not conn.execute(
        """SELECT id FROM chat_requests WHERE id = %s AND lease_token = %s
           AND status = 'processing'
           AND lease_expires_at - INTERVAL '45 seconds' > clock_timestamp() FOR SHARE""",
        (chat_request_id, lease_token),
    ).fetchone():
        raise ChatLeaseLostError()


def _check_finalization_deadline(conn, chat_request_id):
    if not conn.execute(
        """SELECT id FROM chat_requests WHERE id = %s
           AND lease_expires_at - INTERVAL '45 seconds' > clock_timestamp() FOR SHARE""",
        (chat_request_id,),
    ).fetchone():
        raise ChatLeaseLostError()


def _get_completed_action(chat_request_id):
    with pool.connection() as conn:
        require_request(conn, chat_request_id)
        row = conn.execute(
            """
            SELECT action_type, result
            FROM chat_tool_actions
            WHERE chat_request_id = %s
              AND status = 'completed'
            """,
            (chat_request_id,),
        ).fetchone()
        if not row:
            return None
        return {"action_type": row[0], "result": row[1]}


def _load_model_history(current_user, limit=MODEL_HISTORY_LIMIT):
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT cm.role, cm.content
            FROM conversation_messages AS cm
            JOIN chat_requests AS cr ON cr.id = cm.chat_request_id
            WHERE cm.user_id = %s
              AND cr.user_id = %s
              AND cr.family_id = %s
              AND cr.status = 'completed'
              AND NOT (COALESCE(cr.final_response,'{}'::jsonb) ? 'action_result')
            ORDER BY cm.id DESC
            LIMIT %s
            """,
            (
                current_user.user_id,
                current_user.user_id,
                current_user.family_id,
                limit,
            ),
        ).fetchall()
    return list(reversed(rows))


def get_chat_history(current_user, limit=CHAT_HISTORY_LIMIT):
    from chat_recovery import enabled, history
    if enabled():
        return history(pool,current_user,limit=limit)["messages"]
    safe_limit = min(max(int(limit), 1), 50)
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT
                cr.request_id::text,
                cr.status,
                cm.role,
                cm.content,
                cm.created_at
            FROM conversation_messages AS cm
            JOIN chat_requests AS cr ON cr.id = cm.chat_request_id
            WHERE cm.user_id = %s
              AND cr.user_id = %s
              AND cr.family_id = %s
              AND cr.status IN ('completed', 'failed')
              AND NOT (COALESCE(cr.final_response,'{}'::jsonb) ? 'action_result')
            ORDER BY cm.id DESC
            LIMIT %s
            """,
            (
                current_user.user_id,
                current_user.user_id,
                current_user.family_id,
                safe_limit,
            ),
        ).fetchall()
    return [
        {
            "request_id": row[0],
            "request_status": row[1],
            "role": row[2],
            "content": row[3],
            "created_at": row[4],
        }
        for row in reversed(rows)
    ]


def _finalize_request(chat_request_id, lease_token, current_user, response, *, ad_eligible=False):
    assistant = response["assistant_message"]
    with pool.connection() as conn:
        with conn.transaction():
            ad_auth = require_user(conn, current_user.user_id)
            owned = conn.execute(
                """
                SELECT id
                FROM chat_requests
                WHERE id = %s
                  AND user_id = %s
                  AND family_id = %s
                  AND status = 'processing'
                  AND lease_token = %s
                  AND lease_expires_at - INTERVAL '45 seconds' > clock_timestamp()
                FOR UPDATE
                """,
                (
                    chat_request_id,
                    current_user.user_id,
                    current_user.family_id,
                    lease_token,
                ),
            ).fetchone()
            if not owned:
                raise ChatLeaseLostError()

            conn.execute(
                """
                INSERT INTO conversation_messages (
                    user_id, role, content, created_at, chat_request_id
                )
                VALUES (%s, 'assistant', %s, %s, %s)
                """,
                (
                    current_user.user_id,
                    assistant["content"],
                    assistant["created_at"],
                    chat_request_id,
                ),
            )
            completed = conn.execute(
                """
                UPDATE chat_requests
                SET status = 'completed',
                    final_response = %s::jsonb,
                    completed_at = NOW(),
                    updated_at = NOW()
                WHERE id = %s
                  AND status = 'processing'
                  AND lease_token = %s
                RETURNING id
                """,
                (_json(response), chat_request_id, lease_token),
            ).fetchone()
            if not completed:
                raise ChatLeaseLostError()
            if ad_eligible:
                from chat_ads import stamp_completed
                stamp_completed(conn, current_user, chat_request_id, auth_id=ad_auth)
            _check_finalization_deadline(conn, chat_request_id)
    operational_checks.observed('chat')
    if ad_eligible:
        from chat_ads import synchronize
        synchronize(pool, current_user)
    event('finalization','completed',request_id=response.get('request_id'))
    return response


def _mark_failed(chat_request_id, lease_token, error):
    error_payload = {"detail": error.detail()}
    with pool.connection() as conn:
        require_request(conn, chat_request_id)
        failed = conn.execute(
            """
            UPDATE chat_requests AS cr
            SET status = 'failed',
                error_http_status = %s,
                error_payload = %s::jsonb,
                completed_at = NOW(),
                updated_at = NOW()
            WHERE cr.id = %s
              AND cr.status = 'processing'
              AND cr.lease_token = %s
              AND cr.lease_expires_at - INTERVAL '45 seconds' > clock_timestamp()
              AND NOT EXISTS (
                  SELECT 1
                  FROM chat_tool_actions AS action
                  WHERE action.chat_request_id = cr.id
                    AND action.status = 'completed'
              )
            RETURNING id
            """,
            (
                error.status_code,
                _json(error_payload),
                chat_request_id,
                lease_token,
            ),
        ).fetchone()
        revision=getattr(error,'safe_retry_revision',None)
        if failed and type(revision) is int:
            from chat_safe_retry import record, offer
            record(conn,chat_request_id,revision)
            error.safe_retry_offer=offer(conn,error.safe_retry_user,chat_request_id)
    return bool(failed)


def _fallback_for_action(action):
    result = action["result"]
    if result.get("success"):
        messages = {
            "create_reservation": "ההזמנה נוצרה בהצלחה.",
            "update_reservation": "ההזמנה עודכנה בהצלחה.",
            "cancel_reservation": "ההזמנה בוטלה בהצלחה.",
            "create_maintenance": "הטיפול נוסף בהצלחה.",
            "update_maintenance": "הטיפול עודכן בהצלחה.",
            "complete_maintenance": "הטיפול סומן כהושלם.",
            "delete_maintenance": "הטיפול נמחק בהצלחה.",
        }
    else:
        messages = {
            "RESERVATION_CONFLICT": "הרכב כבר מוזמן בזמן הזה. ההזמנה לא נוצרה.",
            "RESERVATION_NOT_FOUND_OR_UNAVAILABLE": "לא מצאתי הזמנה זמינה שאפשר לשנות או לבטל.",
            "USER_FAMILY_NOT_FOUND": "לא ניתן לבצע את הפעולה בלי שיוך למשפחה.",
            "INVALID_RESERVATION_TIME": "התאריך או השעה אינם תקינים. שעת הסיום חייבת להיות אחרי ההתחלה.",
            "RESERVATION_TIME_IN_PAST": "לא ניתן לקבוע או לשנות את ההזמנה לזמן שכבר עבר.",
        }
    return messages.get(
        action["action_type"] if result.get("success") else result.get("code"),
        "הפעולה לא הושלמה. אפשר לנסות שוב בהודעה חדשה.",
    )


def _response(request_id, content):
    return {
        "request_id": str(request_id),
        "status": "completed",
        "assistant_message": {
            "role": "assistant",
            "content": content,
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    }


def _finalize_completed_action(
    chat_request_id,
    lease_token,
    current_user,
    request_id,
    completed_action,
):
    try:
        return _finalize_request(
            chat_request_id,
            lease_token,
            current_user,
            _response(request_id, _fallback_for_action(completed_action)),
        )
    except ChatError:
        raise
    except Exception as error:
        logger.warning(
            "Chat action recovery finalization failed",
            extra={
                "operation": "finalize_completed_chat_action",
                "exception_type": type(error).__name__,
            },
        )
        raise ChatError(
            503,
            "CHAT_RECOVERY_REQUIRED",
            "הפעולה נשמרה, אך התשובה עדיין מתעדכנת. אפשר לנסות שוב בעוד רגע מתוך ההודעה הקיימת.",
            2,
        ) from error


def process_chat_message(request_id, message, current_user: CurrentUser, *, agent_protocol=None, started_at=None, recovery_protocol=None, retry_failed_attempt=None):
    event('request','started',request_id=request_id)
    if retry_failed_attempt is not None and agent_protocol != 'agent-proposals-v1':
        raise ChatError(409,'SAFE_RETRY_UNAVAILABLE','יש לרענן את השיחה.')
    if current_user.family_id is None:
        raise ChatError(403, "FAMILY_REQUIRED", "המשתמש אינו משויך למשפחה.")

    if agent_protocol == "agent-proposals-v1" and os.getenv("SMART_AGENT_ENABLED", "false").lower() != "true":
        from agent_proposals import scope
        with pool.connection() as conn:
            scope(conn,current_user)
            cached=conn.execute("SELECT original_message,final_response FROM chat_requests WHERE user_id=%s AND family_id=%s AND request_id=%s AND status='completed'",
                (current_user.user_id,current_user.family_id,request_id)).fetchone()
            if cached and cached[0]==message: return cached[1]
        raise ChatError(503, "AGENT_PROTOCOL_UNAVAILABLE", "השירות המשודרג עדיין אינו זמין.")
    started = time.monotonic()
    lease_token = str(uuid4())
    try:
        claim = _claim_request(current_user, request_id, message, lease_token, requires_ai=True, started_at=started_at, recovery_protocol=recovery_protocol,
                               **({'retry_failed_attempt':retry_failed_attempt} if retry_failed_attempt is not None else {}))
    except Exception as error:
        _log_chat_processing_failure(error, "claim", request_id)
        raise
    outcome = claim["outcome"]
    if outcome == "completed":
        return claim["response"]
    if outcome == "failed":
        payload = claim["error"] or {"detail": {}}
        detail = payload.get("detail", {})
        raise ChatError(
            claim["status_code"] or 502,
            detail.get("code", "AI_UNAVAILABLE"),
            detail.get("message", "לא הצלחנו לקבל תשובה כרגע."),
        )
    if outcome == "processing":
        raise ChatError(409, "CHAT_IN_PROGRESS", "ההודעה עדיין בעיבוד.", 2)
    if outcome == "message_mismatch":
        raise ChatError(
            409,
            "IDEMPOTENCY_KEY_REUSED",
            "מזהה הבקשה כבר שייך להודעה אחרת.",
        )
    if outcome == "family_mismatch":
        raise ChatError(
            409,
            "REQUEST_CONTEXT_CHANGED",
            "לא ניתן להשתמש בבקשה הזו בהקשר המשפחתי הנוכחי.",
        )

    chat_request_id = claim["id"]
    try:
        completed_action = _get_completed_action(chat_request_id)
    except Exception as error:
        _log_chat_processing_failure(
            error,
            "claim_recovery",
            request_id,
            chat_request_id,
        )
        raise
    if completed_action:
        return _finalize_completed_action(
            chat_request_id,
            lease_token,
            current_user,
            request_id,
            completed_action,
        )

    def recover_proposal():
        if agent_protocol != "agent-proposals-v1": return None
        from agent_proposals import scope, get
        with pool.connection() as conn:
            scope(conn,current_user)
            row=conn.execute('SELECT proposal_id FROM chat_action_proposals WHERE origin_request_id=%s AND user_id=%s AND family_id=%s',
                (chat_request_id,current_user.user_id,current_user.family_id)).fetchone()
            info=get(conn,current_user,row[0]) if row else None
        if info:
            response={**_response(request_id,"ההצעה נשמרה. בדקו את הפרטים בכרטיס לפני אישור."),'proposals':[info]}
            return _finalize_request(chat_request_id,lease_token,current_user,response,ad_eligible=True)
        return None
    recovered=recover_proposal()
    if recovered is not None: return recovered

    try:
        history = _load_model_history(current_user)
    except Exception as error:
        _log_chat_processing_failure(
            error,
            "history",
            request_id,
            chat_request_id,
        )
        raise
    agent_tools = None
    if agent_protocol == "agent-proposals-v1":
        if os.getenv("SMART_AGENT_ENABLED", "false").lower() != "true":
            raise ChatError(503, "AGENT_PROTOCOL_UNAVAILABLE", "השירות המשודרג עדיין אינו זמין.")
        from agent_runtime import AgentTools
        agent_tools = AgentTools(pool, current_user, chat_request_id, lease_token, message)
    ai_usage = AIUsageTotals()

    ai_succeeded = False
    try:
        _renew_lease(chat_request_id, lease_token)
        if agent_tools:
            from chat_safe_retry import check_context
            check_context(pool,current_user,chat_request_id,agent_tools.revision)
        reply = generate_agent_response(
            message,
            current_user,
            history,
            None,
            usage_accumulator=ai_usage,
            provider_call=ProviderCalls(pool, chat_request_id, lease_token, request_id, started),
            check_attempt=lambda: _renew_lease(chat_request_id, lease_token),
            **({"agent_tools": agent_tools} if agent_tools else {}),
        )
        ai_succeeded = True
        _renew_lease(chat_request_id, lease_token)
        response = _response(request_id, str(reply))
        if agent_tools:
            response["proposals"] = agent_tools.proposals
        if agent_tools is not None:
            return _finalize_request(chat_request_id, lease_token, current_user, response,
                                     ad_eligible=isinstance(reply, AgentResponse) and reply.ad_eligible)
        return _finalize_request(chat_request_id, lease_token, current_user, response)
    except ConsentRequired:
        with pool.connection() as conn:
            conn.execute("UPDATE chat_requests SET lease_expires_at=clock_timestamp() WHERE id=%s AND lease_token=%s AND status='processing'",(chat_request_id,lease_token))
        raise ChatError(409,'AI_CONSENT_REQUIRED','נדרשת הסכמה להעברת מידע ל־OpenAI לצורך שימוש בסוכן.') from None
    except IdentityUnavailable:
        raise
    except (CapacityUnavailable, AttemptExpired, EnvironmentUnavailable, BudgetUnavailable) as error:
        if agent_tools and agent_tools.proposals:
            # Keep an uncertain request retryable; a later lease recovers the durable proposal.
            pass
        completed_action = _get_completed_action(chat_request_id)
        if completed_action:
            try:
                return _finalize_completed_action(chat_request_id, lease_token, current_user,
                                                 request_id, completed_action)
            except ChatLeaseLostError:
                pass
        # Relinquish processing ownership without deleting any uncertain permit.
        with pool.connection() as conn:
            require_user(conn, current_user.user_id)
            conn.execute(
                """UPDATE chat_requests SET lease_expires_at = clock_timestamp()
                   WHERE id = %s AND lease_token = %s AND status = 'processing'""",
                (chat_request_id, lease_token),
            )
        code = (error.code if isinstance(error, BudgetUnavailable) else
                "AI_ENVIRONMENT_UNAVAILABLE" if isinstance(error, EnvironmentUnavailable) else "AI_CAPACITY_UNAVAILABLE")
        event('admission','blocked',request_id=request_id,reason=code,level=logging.WARNING)
        raise ChatError(429 if code == 'AI_USER_QUOTA_EXCEEDED' else 503, code,
                        "הבקשה ממתינה לעיבוד. נסו שוב בעוד רגע.", 5) from error
    except ChatError as error:
        if error.code=='SAFE_RETRY_UNAVAILABLE':
            _mark_failed(chat_request_id,lease_token,error)
        raise
    except Exception as error:
        _log_chat_processing_failure(
            error,
            "finalization",
            request_id,
            chat_request_id,
        )
        completed_action = _get_completed_action(chat_request_id)
        if completed_action:
            return _finalize_completed_action(
                chat_request_id,
                lease_token,
                current_user,
                request_id,
                completed_action,
            )
        if agent_protocol == "agent-proposals-v1":
            recovered=recover_proposal()
            if recovered is not None: return recovered
        tool_failure = getattr(error,'chat_failure_category',None) in ('database_timeout','database_failure','validation_failure','application_failure')
        safe_error = ChatError(502, 'AGENT_TOOL_UNAVAILABLE' if tool_failure else 'AI_UNAVAILABLE',
                              'לא ניתן להשלים את הבדיקה כרגע. אפשר לנסות שוב.' if tool_failure else 'לא הצלחנו לקבל תשובה כרגע. אפשר לנסות שוב.')
        from ai_service import AgentInputLimit
        if isinstance(error,AgentInputLimit) and agent_tools is not None:
            safe_error.safe_retry_revision=agent_tools.revision
            safe_error.safe_retry_user=current_user
        if not _mark_failed(chat_request_id, lease_token, safe_error):
            raise ChatError(
                503,
                "CHAT_RECOVERY_REQUIRED",
                "עדיין נבדקת תוצאת הבקשה. אפשר לנסות שוב בעוד רגע מתוך ההודעה הקיימת.",
                2,
            ) from error
        raise safe_error from error
    finally:
        log_ai_usage(
            usage_logger,
            request_id,
            AI_MODEL,
            ai_usage,
            ai_succeeded,
        )
