"""Durable source polling, inside the existing bounded push worker only.

No business transaction depends on this module. PostgreSQL unique keys arbitrate
concurrent passes. All content remains behind the installation-bound inbox.
"""
import os
from uuid import uuid4


def enabled():
    # Rollout gate: deploy the manual migration before enabling on Dev.
    return (os.getenv('NATIVE_PUSH_ENABLED', '').lower() == 'true' and
            os.getenv('NATIVE_PUSH_REMINDERS_ENABLED', '').lower() == 'true')


# The aliases e (event) and d (delivery) are shared by worker and inbox queries.
# Re-read the authoritative source; an outbox snapshot is never authorization.
ELIGIBLE = """(
 (e.event_type IN ('vehicle_taken','vehicle_returned') AND d.recipient_user_id<>e.actor_user_id)
 OR (e.event_type='reservation_reminder' AND d.recipient_user_id=e.actor_user_id
     AND EXISTS (SELECT 1 FROM reservations r WHERE r.reservation_ref=e.reservation_ref
       AND r.user_id=d.recipient_user_id AND r.vehicle_id=e.vehicle_id AND r.status='active'
       AND (r.start_time::timestamp AT TIME ZONE 'Asia/Jerusalem')=e.scheduled_for
       AND e.scheduled_for>clock_timestamp())
     AND EXISTS (SELECT 1 FROM vehicles rv WHERE rv.id=e.vehicle_id AND rv.retired_at IS NULL))
 OR (e.event_type='maintenance_reminder' AND d.recipient_user_id=e.actor_user_id
     AND EXISTS (SELECT 1 FROM vehicle_maintenance m JOIN vehicles mv ON mv.id=m.vehicle_id
       JOIN families f ON f.id=mv.family_id WHERE m.maintenance_ref=e.maintenance_ref
       AND m.vehicle_id=e.vehicle_id AND mv.family_id=e.family_id AND mv.retired_at IS NULL
       AND f.created_by_user_id=d.recipient_user_id AND NOT m.completed
       AND (m.scheduled_date::timestamp AT TIME ZONE 'Asia/Jerusalem')=e.scheduled_for
       AND e.scheduled_for>clock_timestamp()))
)"""


def eligibility():
    return ELIGIBLE if enabled() else "d.recipient_user_id<>e.actor_user_id"


# Each occurrence key has its own unique index. Exactly one source UUID
# is non-null per reminder. Keep the indexed columns bare for both probes.
# Poll and schedule share this candidate set. Only schedule locks and writes.
_CANDIDATES = " ".join("""
    FROM (
        SELECT 'reservation_reminder' kind,r.reservation_ref rr,NULL::uuid mr,r.user_id u,r.vehicle_id v,x.family_id fam,
            r.start_time::timestamp AT TIME ZONE 'Asia/Jerusalem' t
        FROM reservations r JOIN vehicles x ON x.id=r.vehicle_id WHERE r.status='active' AND x.retired_at IS NULL
        UNION ALL
        SELECT 'maintenance_reminder',NULL,m.maintenance_ref,f.created_by_user_id,m.vehicle_id,x.family_id,
            m.scheduled_date::timestamp AT TIME ZONE 'Asia/Jerusalem'
        FROM vehicle_maintenance m JOIN vehicles x ON x.id=m.vehicle_id
        JOIN families f ON f.id=x.family_id
        WHERE x.retired_at IS NULL AND NOT m.completed AND (m.scheduled_date-1+time '09:00') AT TIME ZONE 'Asia/Jerusalem'<=statement_timestamp()
    ) s JOIN users a ON a.id=s.u AND a.family_id=s.fam
    JOIN auth.users h ON h.id=a.auth_user_id
    WHERE s.t>statement_timestamp()
    AND (s.kind='maintenance_reminder' OR s.t<=statement_timestamp()+interval '1 hour')
    AND NOT EXISTS(SELECT FROM account_deletion_jobs WHERE auth_user_id=a.auth_user_id)
    AND EXISTS(SELECT FROM native_push_installations WHERE user_id=s.u AND status='active' AND provider_project=%s)
    AND NOT EXISTS(SELECT FROM native_push_events WHERE reservation_ref=s.rr
        AND scheduled_for=s.t AND actor_user_id=s.u AND vehicle_id=s.v
        UNION ALL SELECT FROM native_push_events WHERE maintenance_ref=s.mr
        AND scheduled_for=s.t AND actor_user_id=s.u AND vehicle_id=s.v)
""".split())

_QUEUE = ("SELECT EXISTS(SELECT FROM native_push_registration_challenges WHERE status='pending')"
          " OR EXISTS(SELECT FROM native_push_events WHERE status='pending')"
          " OR EXISTS(SELECT FROM native_push_deliveries WHERE status IN ('pending','leased','retry_wait'))")


def work_possible(conn, project):
    if not enabled():
        return conn.execute(_QUEUE).fetchone()[0]
    return conn.execute(_QUEUE + " OR EXISTS(SELECT " + _CANDIDATES + ")", (project,)).fetchone()[0]


def schedule(pool, project):
    if not enabled():
        return
    with pool.connection() as conn:
        conn.execute("SET LOCAL statement_timeout='3s'")
        conn.execute("SET LOCAL lock_timeout='1s'")
        # Bounded, nonblocking single producer pass. Delivery workers remain concurrent.
        if not conn.execute('SELECT pg_try_advisory_xact_lock(1178686280)').fetchone()[0]:
            return
        sources = conn.execute(
            "SELECT s.kind,coalesce(s.rr,s.mr),s.u,s.v,s.fam,s.t " + _CANDIDATES +
            " ORDER BY s.t,coalesce(s.rr,s.mr) LIMIT 50", (project,)).fetchall()
        for kind, ref, recipient, vehicle, family, scheduled in sources:
            event = uuid4()
            key = ('native_push_events_reservation_occurrence_key' if kind=='reservation_reminder'
                   else 'native_push_events_maintenance_occurrence_key')
            row = conn.execute("""INSERT INTO native_push_events
                (event_ref,family_id,actor_user_id,vehicle_id,event_type,occurred_at,expires_at,status,
                 reservation_ref,maintenance_ref,scheduled_for)
                SELECT %s,%s,%s,%s,%s,statement_timestamp(),
                  LEAST(statement_timestamp()+interval '5 minutes',%s),'pending',%s,%s,%s
                WHERE %s>statement_timestamp()
                ON CONFLICT ON CONSTRAINT """ + key + " DO NOTHING RETURNING event_ref",
                (event,family,recipient,vehicle,kind,scheduled,
                 ref if kind=='reservation_reminder' else None,
                 ref if kind=='maintenance_reminder' else None,scheduled,scheduled)).fetchone()
            if row:
                conn.execute("""INSERT INTO native_push_deliveries
                    (delivery_ref,event_ref,installation_ref,recipient_user_id,installation_generation,
                     status,next_attempt_at,created_at,updated_at)
                    SELECT gen_random_uuid(),%s,installation_ref,user_id,generation,'pending',
                      statement_timestamp(),statement_timestamp(),statement_timestamp()
                    FROM native_push_installations WHERE user_id=%s AND status='active'
                    """, (event,recipient))
