import logging
import unittest
from ai_usage import AIUsageTotals, usage, cost_nano, log_ai_usage


def response(i=100,o=20,c=0,w=0,r=0):
    return {'usage':{'input_tokens':i,'output_tokens':o,'total_tokens':i+o,
        'input_tokens_details':{'cached_tokens':c,'cache_write_tokens':w,
            'cache_write_tokens_details':{'ttl_30m_tokens':w,'ttl_12h_tokens':0}},
        'output_tokens_details':{'reasoning_tokens':r}}}


class UsageTests(unittest.TestCase):
    def test_simple(self):
        totals=AIUsageTotals();self.assertTrue(totals.add_response(response()))
        self.assertEqual(totals.estimated_cost_nano,400000)
    def test_reasoning_is_subset_not_additional_charge(self):
        self.assertEqual(cost_nano(usage(response(r=20))),cost_nano(usage(response(r=0))))
    def test_cache_reads_and_writes_are_disjoint(self):
        self.assertEqual(cost_nano(usage(response(c=50,w=50))),50*100+50*2500+20*10000)
    def test_missing_unknown_invalid_usage(self):
        for item in ({},{'usage':{}},response(i=-1),response(c=101),response(r=21),response(w=101)):
            self.assertIsNone(usage(item))
    def test_unsupported_write_ttl_is_unknown(self):
        item=response(w=10);item['usage']['input_tokens_details']['cache_write_tokens_details']['ttl_12h_tokens']=1
        self.assertIsNone(usage(item))
    def test_accumulated_metadata_and_logging(self):
        totals=AIUsageTotals();totals.add_response(response());totals.add_response(response())
        self.assertEqual(totals.provider_calls,2);self.assertEqual(totals.input_tokens,200)
        log=logging.getLogger('test.ai.usage')
        with self.assertLogs(log,level='INFO') as captured:
            log_ai_usage(log,'synthetic-id','gpt-6.1-sol',totals,True)
        self.assertIn('operation=ai_usage',captured.output[0])
        self.assertIn('estimate_is_provider_invoice=false',captured.output[0])
        totals.add_response({})
        with self.assertLogs(log,level='INFO') as captured:
            log_ai_usage(log,'synthetic-id','gpt-6.1-sol',totals,False)
        self.assertIn('calculated_cost_nano=None',captured.output[0])
