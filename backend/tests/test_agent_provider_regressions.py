"""Frozen product requirements from independent synthetic provider captures.

Local PostgreSQL opt-in only; no provider calls. The loopback fixture loader
verifies its destination before importing application services.
"""
import json
import os
from pathlib import Path
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

ROOT = Path(__file__).parents[2]
CASES = json.loads(Path(__file__).with_name('agent_provider_regressions.json').read_text(encoding='utf-8'))
ENABLED = os.environ.get('FCA_AGENT_LOCAL_POSTGRES') == '1'


def fixture():
    import psycopg
    url = 'postgresql://micha@127.0.0.1:55479/fca_agent_disposable'
    with psycopg.connect(url) as conn:
        row = conn.execute("SELECT current_database(),current_setting('server_version_num'),current_setting('port')").fetchone()
        assert row[0] == 'fca_agent_disposable' and 170000 <= int(row[1]) < 180000
        assert row[2] == '5432' and conn.info.host == '127.0.0.1' and conn.info.port == 55479
    os.environ['DATABASE_URL'] = url
    os.environ['GEMINI_API_KEY'] = 'synthetic-not-used'
    os.environ['SMART_AGENT_ENABLED'] = 'false'
    path = Path(__file__).with_name('test_agent_postgres.py')
    source = path.read_text(encoding='utf-8')
    source = source.replace("DSN='dbname=fca_agent_disposable host=/tmp/fca-agent-pg-cluster/socket port=55479 user=micha'", 'DSN=' + repr(url))
    source = source.replace("verified!=('fca_agent_disposable',None,'55479') or cls.conn.info.host!='/tmp/fca-agent-pg-cluster/socket'", "verified[0]!='fca_agent_disposable' or verified[2]!='5432' or cls.conn.info.host!='127.0.0.1' or cls.conn.info.port!=55479")
    namespace = {'__name__': 'verified_local_fixture', '__file__': str(path)}
    exec(compile(source, str(path), 'exec'), namespace)
    return namespace['AgentPostgresTests']


@unittest.skipUnless(ENABLED, 'Explicit disposable PostgreSQL opt-in required')
class CapturedProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = fixture()
        cls.fixture.setUpClass()

    @classmethod
    def tearDownClass(cls):
        cls.fixture.tearDownClass()

    def setUp(self):
        self.t = self.fixture()
        self.t.setUp()
        self.t.conn.execute("UPDATE vehicles SET display_name='יונדאי' WHERE vehicle_ref=%s", (self.t.vehicle,))
        self.vid = self.t.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s', (self.t.vehicle,)).fetchone()[0]
        self.maintenance = self.t.conn.execute("INSERT INTO vehicle_maintenance(vehicle_id,description,scheduled_date,created_by_user_id) VALUES(%s,'החלפת שמן','2026-12-02',%s) RETURNING maintenance_ref", (self.vid, self.t.uid)).fetchone()[0]

    def reservation(self):
        return self.t.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2026-12-02T17:00:00','2026-12-02T19:00:00','active') RETURNING reservation_ref", (self.t.uid, self.vid)).fetchone()[0]

    def tools(self, message, reference='2026-12-01T12:00:00+00:00'):
        from agent_runtime import AgentTools
        rid, token = self.t.request()
        tools = AgentTools(self.t.database.pool, self.t.user, rid, token, message)
        tools.reference = datetime.fromisoformat(reference)
        return tools

    def dispatch(self, tools, name, args):
        # Freeze only the business reference clock; real DB transactions remain real.
        with patch('agent_proposals.local_now', return_value=tools.reference.replace(tzinfo=None), create=True):
            return tools.dispatch(name, args)

    def product(self):
        return (self.t.conn.execute('SELECT reservation_ref,start_time,end_time,status FROM reservations WHERE user_id=%s ORDER BY id', (self.t.uid,)).fetchall(),
                self.t.conn.execute('SELECT maintenance_ref,description,scheduled_date,completed FROM vehicle_maintenance WHERE vehicle_id=%s ORDER BY id', (self.vid,)).fetchall())

    def captured(self, case):
        capture = next(c for c in CASES if c['case'] == case)
        target = self.reservation() if case in ('C', 'G') else None
        before = self.product()
        tools = self.tools(capture['message'], capture['reference'])
        call = capture['payloads'][0]
        result = self.dispatch(tools, call['name'], call['args'])
        self.assertEqual(result.get('code'), 'PROPOSAL_PERSISTED', result)
        self.assertEqual(result['state'], 'pending')
        details = result['presentation']['details']
        self.assertEqual(self.product(), before, 'Preparation must never mutate product records')
        self.assertEqual(self.t.conn.execute('SELECT count(*) FROM chat_tool_actions WHERE chat_request_id=%s', (tools.chat_id,)).fetchone()[0], 0)
        self.assertEqual(self.t.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE origin_request_id=%s', (tools.chat_id,)).fetchone()[0], 1)
        if case in ('A', 'E', 'F'):
            self.assertEqual(details['maintenance_ref'], str(self.maintenance))
        if case in ('B', 'D', 'G'):
            hour = '20' if case == 'G' else '17'
            end = '22' if case == 'G' else '19'
            self.assertEqual(details['start_time'], '2026-12-02T' + hour + ':00:00')
            self.assertEqual(details['end_time'], '2026-12-02T' + end + ':00:00')
        if case in ('C', 'G'):
            self.assertEqual(details['reservation_ref'], str(target))
        if case in ('E', 'H'):
            self.assertEqual(details['description'], 'החלפת שמן')
            self.assertEqual(details['scheduled_date'], '2026-12-07' if case == 'E' else '2026-12-06')

    def test_A(self): self.captured('A')
    def test_B(self): self.captured('B')
    def test_C(self): self.captured('C')
    def test_D(self): self.captured('D')
    def test_E(self): self.captured('E')
    def test_F(self): self.captured('F')
    def test_G(self): self.captured('G')
    def test_H(self): self.captured('H')

    def test_generic_cancellation_temporal_target(self):
        self.reservation()
        tools = self.tools('תבטל את ההזמנה שלי למחר')
        r = self.dispatch(tools, 'prepare_cancel_reservation', {'target': 'ההזמנה שלי למחר', 'target_date_expression': 'מחר'})
        self.assertEqual(r.get('code'), 'PROPOSAL_PERSISTED', r)

    def test_generic_noun_not_mangled(self):
        self.reservation()
        tools = self.tools('תבטל הזמנה')
        self.assertEqual(self.dispatch(tools, 'prepare_cancel_reservation', {'target': 'הזמנה'}).get('code'), 'PROPOSAL_PERSISTED')

    def test_maqaf(self):
        tools = self.tools('תזמין למחר בין 17:00 ל־19:00')
        r = self.dispatch(tools, 'prepare_create_reservation', {'date_expression': 'מחר', 'time_expression': 'בין 17:00 ל־19:00'})
        self.assertEqual(r.get('code'), 'PROPOSAL_PERSISTED', r)

    def test_partial_verified_context_survives_invalid_field(self):
        tools = self.tools('תזמין את הרכב מחר')
        r = self.dispatch(tools, 'prepare_create_reservation', {'date_expression': 'מחר', 'time_expression': '18:00-20:00'})
        self.assertNotEqual(r.get('code'), 'PROPOSAL_PERSISTED')
        tools = self.tools('משש עד שמונה בערב')
        r = self.dispatch(tools, 'prepare_create_reservation', {'continue_pending': True, 'time_expression': 'משש עד שמונה בערב'})
        self.assertEqual(r.get('code'), 'PROPOSAL_PERSISTED', r)
        self.assertEqual(r['presentation']['details']['start_time'], '2026-12-02T18:00:00')

    def test_stale_context_is_not_missing_hours(self):
        one = self.tools('תזמין את הרכב מחר')
        two = self.tools('תזמין את הרכב מחר')
        self.dispatch(one, 'prepare_create_reservation', {'date_expression': 'מחר'})
        result = self.dispatch(two, 'prepare_create_reservation', {'date_expression': 'מחר'})
        self.assertEqual(result['code'], 'CONVERSATION_CONTEXT_CHANGED')
        self.assertNotIn('שעות', result['clarification'])

    def test_secondary_natural_read_selector(self):
        tools = self.tools(CASES[0]['message'])
        r = self.dispatch(tools, 'list_maintenance', {'vehicle_ref': 'יונדאי'})
        self.assertNotEqual(r.get('code'), 'INVALID_TOOL_ARGUMENTS', r)
        self.assertEqual(len(r['items']), 1)

    def test_adversarial_preparations_never_persist(self):
        for args in ({'date_expression': '2031-01-01'}, {'vehicle': 'מזראטי'},
                     {'vehicle_ref': str(self.t.vehicle)}, {'continue_pending': None},
                     {'vehicle': ''}, {'vehicle': 42}, {'vehicle': 'x' * 501},
                     {'time_expression': '18:00-20:00', 'date_expression': 'מחר'}):
            with self.subTest(args=args):
                tools = self.tools('תזמין את הרכב מחר בין חמש לשבע בערב')
                before = self.product()
                r = self.dispatch(tools, 'prepare_create_reservation', args)
                self.assertNotEqual(r.get('code'), 'PROPOSAL_PERSISTED')
                self.assertEqual(self.product(), before)
                self.assertEqual(self.t.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE origin_request_id=%s', (tools.chat_id,)).fetchone()[0], 0)


class ApprovalPresentationTests(unittest.TestCase):
    def test_malformed_provider_cannot_ask_unrelated_vehicle_question(self):
        from types import SimpleNamespace
        from agent_response import grounded
        tools = SimpleNamespace(proposals=[], message='תזמין את הרכב מחר', outcomes=[
            ('prepare_create_reservation', {'code': 'INVALID_MODEL_ARGUMENTS'})])
        self.assertNotEqual(grounded(tools, 'לאיזה רכב התכוונת?'), 'לאיזה רכב התכוונת?')

    def test_approval_label_uses_on_action_foreground(self):
        source = (ROOT / 'ios/Sources/FamilyCarAgent/Chat/ChatScreen.swift').read_text(encoding='utf-8')
        start = source.index('.buttonStyle(.borderedProminent)')
        self.assertIn('onPrimaryAction', source[max(0, start-700):start+300])
