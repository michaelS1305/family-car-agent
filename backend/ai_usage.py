"""Strict usage accounting. Amounts are calculated estimates, not invoices."""
from dataclasses import dataclass

# USD per million, represented as nano-USD per token. Standard, 2026-12-03.
# https://developers.openai.com/api/docs/models/gpt-6.1-sol
PRICING_VERSION = 'openai-standard-2026-12-03'
INPUT_RATE, READ_RATE, WRITE_RATE, OUTPUT_RATE = 2000, 100, 2500, 10000


def field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def usage(response):
    u = field(response, 'usage')
    details = field(u, 'input_tokens_details')
    output_details = field(u, 'output_tokens_details')
    values = {name: field(obj, key) for name, obj, key in (
        ('input', u, 'input_tokens'), ('output', u, 'output_tokens'),
        ('total', u, 'total_tokens'), ('cached', details, 'cached_tokens'),
        ('written', details, 'cache_write_tokens'), ('reasoning', output_details, 'reasoning_tokens'))}
    if any(type(v) is not int or v < 0 for v in values.values()):
        return None
    if (values['cached'] + values['written'] > values['input']
            or values['reasoning'] > values['output']
            or values['total'] != values['input'] + values['output']):
        return None
    writes = field(details, 'cache_write_tokens_details')
    if values['written'] and (field(writes, 'ttl_30m_tokens') != values['written']
                              or field(writes, 'ttl_12h_tokens') != 0):
        return None
    return values


def cost_nano(values):
    return ((values['input'] - values['cached'] - values['written']) * INPUT_RATE
            + values['cached'] * READ_RATE + values['written'] * WRITE_RATE
            + values['output'] * OUTPUT_RATE)


@dataclass
class AIUsageTotals:
    provider_calls: int = 0
    calls_with_metadata: int = 0
    estimated_cost_nano: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0

    def add_response(self, response):
        self.provider_calls += 1
        values = usage(response)
        if values is None:
            return False
        self.calls_with_metadata += 1
        self.estimated_cost_nano += cost_nano(values)
        for target, source in (('input_tokens','input'),('output_tokens','output'),('total_tokens','total'),
                               ('reasoning_tokens','reasoning'),('cached_tokens','cached'),('cache_write_tokens','written')):
            setattr(self,target,getattr(self,target)+values[source])
        return True


def log_ai_usage(logger, request_id, model, totals, succeeded):
    logger.info('operation=ai_usage request_id=%s model=%s succeeded=%s provider_calls=%s '
                'calls_with_metadata=%s calculated_cost_nano=%s input_tokens=%s output_tokens=%s total_tokens=%s '
                'reasoning_tokens=%s cached_tokens=%s cache_write_tokens=%s estimate_is_provider_invoice=false',
                request_id, model, bool(succeeded), totals.provider_calls, totals.calls_with_metadata,
                totals.estimated_cost_nano if totals.provider_calls == totals.calls_with_metadata else None,
                totals.input_tokens,totals.output_tokens,totals.total_tokens,totals.reasoning_tokens,
                totals.cached_tokens,totals.cache_write_tokens)
