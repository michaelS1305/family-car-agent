import unittest
from pathlib import Path
import subprocess,sys
from agent_runtime import declarations
from agent_support import lookup
from agent_time import calendar_range
from datetime import datetime,timezone

class AgentCatalogTests(unittest.TestCase):
    def test_sdk_accepts_full_strict_schema(self):
        from google.genai.types import GenerateContentConfig
        GenerateContentConfig(tools=[{'function_declarations':declarations()}])
    def test_no_model_execution_tool(self):
        names={tool['name'] for tool in declarations()}
        from agent_contracts import ACTIONS
        self.assertTrue({'prepare_'+action for action in ACTIONS} <= names)
        self.assertNotIn('prepare_action_proposal',names)
        self.assertNotIn('revise_action_proposal',names)
        self.assertFalse(names & {'approve','execute','decision','create_reservation','delete_maintenance'})
    def test_catalog_matches_reviewed_sources(self):
        subprocess.run([sys.executable,str(Path(__file__).parents[1]/'tools/build_agent_support.py'),'--check'],check=True)
    def test_equivalent_line_endings_produce_identical_complete_catalogs(self):
        from tools import build_agent_support as builder
        from unittest.mock import patch
        original=Path.read_bytes
        def source(path, ending):
            raw=original(path)
            return raw.replace(b'\r\n',b'\n').replace(b'\n',ending)
        with patch.object(Path,'read_bytes',lambda path:source(path,b'\n')):
            lf=builder.build()
        with patch.object(Path,'read_bytes',lambda path:source(path,b'\r\n')):
            crlf=builder.build()
        self.assertEqual(lf,crlf)
        import json
        self.assertEqual(lf,json.loads(builder.DEST.read_text(encoding='utf-8')))

    def test_meaningful_content_drift_is_still_detected(self):
        from tools import build_agent_support as builder
        from unittest.mock import patch
        baseline=builder.build()
        original=Path.read_bytes
        def changed(path):
            raw=original(path)
            return raw+b'\n// changed support instructions\n' if path.name=='VehicleGuides.tsx' else raw
        with patch.object(Path,'read_bytes',changed):
            altered=builder.build()
        self.assertNotEqual(baseline['sources']['VehicleGuides.tsx'],altered['sources']['VehicleGuides.tsx'])
        self.assertNotEqual(baseline,altered)
        self.assertEqual(baseline['items'],altered['items'])

    def test_support_is_bounded_and_only_owned_urls(self):
        for platform in (None,'ios','android'):
            result=lookup('אייפון חיבור רכב הזמנה',platform)
            self.assertLessEqual(len(result['items']),3)
            for row in result['items']:
                if row.get('url'): self.assertTrue(row['url'].startswith('https://familycaragent.com/'))
                if row.get('requires_support'): self.assertIsNone(row['answer'])
    def test_month_and_year_ranges(self):
        reference=datetime(2026,12,29,tzinfo=timezone.utc)
        self.assertEqual(calendar_range('next month',reference)[0].astimezone(__import__('agent_time').ZONE).date().isoformat(),'2027-01-01')
        self.assertEqual(calendar_range('השנה',reference)[1].astimezone(__import__('agent_time').ZONE).date().isoformat(),'2027-01-01')

    def test_evaluation_budget_is_durable_and_fail_closed(self):
        import tempfile
        from agent_evaluation_budget import EvaluationBudget
        with tempfile.TemporaryDirectory() as directory:
            args=dict(environment='development',input_usd_per_million=1,output_usd_per_million=1,usd_ils=4,quoted_at=datetime.now(timezone.utc))
            budget=EvaluationBudget(str(Path(directory)/'budget.sqlite'),**args)
            budget.reserve('one',100,100)
            with self.assertRaises(ValueError):budget.reserve('one',100,100)
            with self.assertRaises(ValueError):budget.reserve('huge',1_000_000,1_000_000)
            budget.close()
            budget=EvaluationBudget(str(Path(directory)/'budget.sqlite'),**args)
            with self.assertRaises(ValueError):budget.reserve('one',100,100)
            budget.close()
            with self.assertRaises(ValueError):EvaluationBudget(str(Path(directory)/'wrong.sqlite'),**{**args,'environment':'production'})
    def test_synthetic_evaluation_manifest(self):
        import json
        manifest=json.loads((Path(__file__).parents[1]/'tools/agent_evaluation_cases.json').read_text())
        self.assertEqual(len(manifest['cases']),60)
        self.assertFalse(manifest['paid_execution_authorized'])
        self.assertEqual(manifest['maximum_budget_ils'],2)

    def test_cancel_card_contains_authoritative_vehicle_date_weekday_and_times(self):
        from agent_proposals import presentation_text
        card=presentation_text('cancel_reservation',{}, {'reservation':['synthetic','2031-01-06T17:00:00','2031-01-06T19:00:00','active','synthetic','Synthetic car']},None)
        self.assertIn('Synthetic car',' '.join(card['lines']))
        self.assertIn('יום שני',' '.join(card['lines']))
        self.assertIn('06/01/2031',' '.join(card['lines']))
        self.assertIn('17:00',' '.join(card['lines']))
        self.assertNotIn('Asia/Jerusalem',' '.join(card['lines']))
        self.assertIn('19:00',' '.join(card['lines']))

    def test_hebrew_half_hour_with_attached_prefix(self):
        from agent_time import resolve_clock
        self.assertEqual(resolve_clock('בחמש וחצי בערב').isoformat(),'17:30:00')
