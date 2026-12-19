"""Personal, installation-bound notices. No purchase or action capability."""
import os

from deletion_gate import require_auth
from environment import resolve_environment
from native_push_refresh import RefreshError
from native_push_security import token_context

MESSAGES = {
    'billing_issue': 'יש לבדוק את מצב המינוי שלך',
    'billing_recovered': 'המינוי שלך חזר לפעילות תקינה',
    'billing_ended': 'המינוי שלך הסתיים',
    'billing_revoked': 'חל שינוי בתוקף המינוי שלך',
    'billing_family_end': 'המינוי המשפחתי הסתיים',
    'billing_lost': 'זכאות ה־Plus שלך הסתיימה',
    'billing_plan': 'מתוכנן שינוי במסלול המשפחתי',
    'billing_plan_due': 'תזכורת לשינוי הקרוב במסלול המשפחתי',
    'billing_request': 'בקשה לשינוי מסלול ממתינה לאישורך',
    'billing_approved': 'בקשת שינוי המסלול אושרה',
    'billing_declined': 'בקשת שינוי המסלול נדחתה',
    'billing_cancelled': 'בקשת שינוי המסלול בוטלה',
    'billing_expired': 'תוקף בקשת שינוי המסלול פג',
    'billing_downgrade': 'הזכאות המשפחתית שלך צפויה להסתיים בשינוי המסלול',
    'billing_reminder': 'תזכורת לשינוי הקרוב בזכאות המשפחתית שלך',
}


def enabled():
    return os.getenv('FCA_BILLING_NOTIFICATIONS_ENABLED') == '1'


def _environment(config):
    env = resolve_environment()
    if config.environment != {'development':'dev', 'production':'prod'}[env]:
        raise RefreshError('NATIVE_PUSH_ACCESS_DENIED')
    return env


_SCOPE = """
 FROM native_push_deliveries d JOIN native_push_events e USING(event_ref)
 JOIN native_push_installations i USING(installation_ref)
 JOIN billing_subscriptions s ON s.id=e.billing_source
 WHERE s.environment=%s AND i.provider_project=%s AND i.status='active'
 AND i.generation=d.installation_generation AND i.user_id=d.recipient_user_id
 AND d.recipient_user_id=e.billing_recipient AND billing_push_allowed(e)
"""


def payload(conn, config, claim):
    # Obtain a fresh snapshot after any already-running family mutation.
    # Never hold this gate over FCM. The worker sets a bounded lock timeout.
    from account_deletion import FAMILY_LOCK
    conn.execute('SELECT pg_advisory_xact_lock_shared(%s)', (FAMILY_LOCK,))
    row = conn.execute("""SELECT i.token_ciphertext,i.encryption_key_id,i.user_id,i.installation_ref,
           i.platform,e.event_type,e.expires_at""" + _SCOPE + """
           AND d.delivery_ref=%s AND d.lease_token=%s AND d.status='leased'
           AND d.lease_until>clock_timestamp() AND e.status='pending'""",
           (_environment(config),config.project,*claim)).fetchone()
    if not row:
        return None
    cipher,key,owner,ref,platform,kind,end = row
    token = config.open(cipher,key,token_context(owner,ref))
    data = {'kind':'account_refresh','version':'1'}
    if platform == 'ios':
        data = {'kind':'event','version':'1','installation_ref':str(ref),
                'alert':{'title':'FCA Plus','body':MESSAGES[kind]}}
    return token,data,end,platform


def inbox(conn, identity, config, ref, generation):
    if not enabled():
        raise RefreshError('NATIVE_PUSH_ACCESS_DENIED')
    require_auth(conn,identity.auth_user_id)
    owner = conn.execute("""SELECT u.id FROM users u JOIN native_push_installations i ON i.user_id=u.id
        WHERE u.auth_user_id=%s AND i.installation_ref=%s AND i.generation=%s AND i.status='active'
        AND i.provider_project=%s FOR SHARE OF u,i""",
        (identity.auth_user_id,ref,generation,config.project)).fetchone()
    if not owner:
        raise RefreshError('NATIVE_PUSH_ACCESS_DENIED')
    rows = conn.execute("""SELECT e.event_ref,e.event_type,e.occurred_at,e.expires_at""" + _SCOPE + """
        AND d.installation_ref=%s AND d.recipient_user_id=%s AND d.installation_generation=%s
        AND d.status IN ('leased','accepted') ORDER BY e.occurred_at DESC,e.event_ref LIMIT 20""",
        (_environment(config),config.project,ref,owner[0],generation)).fetchall()
    return {'items':[dict(event_ref=str(event),type=kind,occurred_at=start.isoformat(),
                          expires_at=end.isoformat()) for event,kind,start,end in rows]}
