import unittest
from unittest.mock import Mock
from datetime import datetime, timezone
class PaidEvaluationGuardTests(unittest.TestCase):
    def test_no_paid_call_without_separate_approval(self):
        from agent_evaluation import BudgetedGenerate,run_case
        with self.assertRaises(ValueError):BudgetedGenerate(Mock(),Mock())
        with self.assertRaises(ValueError):run_case(None,'synthetic',None,None,reviewed_prior_spend_micro_ils=0)

    def test_every_call_reserved_even_on_transport_failure(self):
        from agent_evaluation import BudgetedGenerate
        budget=Mock();provider=Mock(side_effect=[TimeoutError(),{}])
        guarded=BudgetedGenerate(provider,budget,paid_execution_approved=True)
        kwargs={'model':'gemini-3.1-flash-lite','contents':[{'role':'user','parts':[{'text':'synthetic'}]}],'config':{}}
        with self.assertRaises(TimeoutError):guarded(**kwargs)
        guarded(**kwargs)
        self.assertEqual(budget.reserve.call_count,2);self.assertEqual(provider.call_count,2)
        self.assertEqual(provider.call_args.kwargs['config']['max_output_tokens'],2048)
        self.assertEqual(provider.call_args.kwargs['config']['http_options']['retry_options'],{'attempts':1})

    def test_exhaustion_input_bound_and_wrong_model_prevent_call(self):
        from agent_evaluation import BudgetedGenerate
        provider=Mock();budget=Mock();budget.reserve.side_effect=ValueError('EVALUATION_BUDGET_EXHAUSTED')
        guard=BudgetedGenerate(provider,budget,paid_execution_approved=True,max_input_bytes=1000)
        for kwargs in ({'model':'other'},{'model':'gemini-3.1-flash-lite','contents':'x'*1001},{'model':'gemini-3.1-flash-lite','contents':'synthetic'}):
            with self.assertRaises(ValueError):guard(**kwargs)
        provider.assert_not_called()

    def test_prior_spend_is_durable_and_never_reduced(self):
        from agent_evaluation_budget import EvaluationBudget
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'budget.sqlite'
            args=dict(environment='development',input_usd_per_million=1,output_usd_per_million=1,usd_ils=4,quoted_at=datetime.now(timezone.utc))
            budget=EvaluationBudget(path,**args)
            budget.reconcile_prior_spend(1_999_999)
            budget.reconcile_prior_spend(0);budget.close()
            budget=EvaluationBudget(path,**args)
            try:
                self.assertEqual(budget.conn.execute('SELECT sum(micro_ils) FROM reserved').fetchone()[0],1_999_999)
                with self.assertRaises(ValueError):budget.reserve('new',100,100)
            finally:budget.close()

