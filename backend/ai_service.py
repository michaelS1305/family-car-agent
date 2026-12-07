"""Bounded provider interpretation. Never executes or repairs model output."""
import hashlib
import json
from agent_inputs import INSTRUCTION, declarations, MODELS
from environment import resolve_environment
from agent_diagnostics import event
from agent_result import AgentResponse
from ai_request_encoding import MAX_REQUEST_BYTES, request_bytes

AI_MODEL = 'gpt-6.1-sol'
THINKING_LEVEL = 'low'

class AgentInputLimit(ValueError):
    chat_stage = 'generation'
    chat_failure_reason = 'AGENT_INPUT_LIMIT'

    def __init__(self, size):
        self.request_bytes = size
        super().__init__('AGENT_INPUT_LIMIT')

class ProviderResponseInvalid(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__('AI_RESPONSE_INVALID')

def build_request(text, context, history, environment):
    context = dict(context)
    context['recent_conversation'] = [{'role': role, 'text': content} for role, content in history[-8:] if role in ('user', 'assistant')]
    tools = [{'type': 'function', 'name': item['name'], 'description': item['description'],
              'parameters': item['parameters_json_schema'], 'strict': False} for item in declarations()]
    # Hash only static contract identity; no user text, history or account data.
    cache_key = hashlib.sha256(json.dumps(['fca-cache-v1', environment, AI_MODEL, INSTRUCTION, tools], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    request = dict(model=AI_MODEL, reasoning={'effort': THINKING_LEVEL}, service_tier='default',
        max_output_tokens=2048, store=False, tool_choice='required', parallel_tool_calls=False, tools=tools,
        prompt_cache_key=cache_key, prompt_cache_options={'mode': 'explicit', 'ttl': '30m'},
        input=[{'role': 'developer', 'content': [{'type': 'input_text', 'text': INSTRUCTION,
                'prompt_cache_breakpoint': {'mode': 'explicit'}}]}, {'role': 'user', 'content': []}])
    while True:
        request['input'][1]['content'] = [{'type': 'input_text', 'text': json.dumps(context, ensure_ascii=False, default=str) + '\n' + text}]
        size = len(request_bytes(request))
        if size <= MAX_REQUEST_BYTES:
            return request
        if not context['recent_conversation']:
            raise AgentInputLimit(size)
        context['recent_conversation'].pop(0)

def parse_call(response):
    if response.status != 'completed':
        raise ProviderResponseInvalid('INCOMPLETE')
    calls = []
    for item in response.output:
        if item.type == 'function_call':
            calls.append(item)
        elif item.type == 'message' and any(part.type == 'refusal' for part in item.content):
            raise ProviderResponseInvalid('REFUSAL')
    if len(calls) != 1 or calls[0].name not in MODELS:
        raise ProviderResponseInvalid('FUNCTION_COUNT_OR_NAME')
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('DUPLICATE_KEY')
            result[key] = value
        return result
    try:
        args = json.loads(calls[0].arguments, object_pairs_hook=unique_pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if not isinstance(args, dict):
            raise ValueError()
    except (ValueError, TypeError):
        raise ProviderResponseInvalid('INVALID_ARGUMENT_JSON') from None
    return calls[0].name, args

def generate_agent_response(text, current_user, history, mutation_dispatcher=None,
        usage_accumulator=None, provider_call=None, check_attempt=None, agent_tools=None):
    if current_user.family_id is None:
        raise ValueError('FAMILY_REQUIRED')
    if agent_tools is None:
        return 'פעולות הסוכן דורשות אפליקציה תומכת וכרטיס אישור. לא בוצעה פעולה.'
    environment = resolve_environment()
    try:
        request = build_request(text, agent_tools.prompt_context(), history, environment)
    except AgentInputLimit as error:
        event('generation', 'failed', request_id=getattr(agent_tools, 'request_id', None),
              reason='AGENT_INPUT_LIMIT', count=error.request_bytes)
        raise
    if check_attempt:
        check_attempt()
    if provider_call is None:
        raise RuntimeError('AI_ADMISSION_REQUIRED')
    def generate(**kwargs):
        from openai import OpenAI
        with OpenAI(max_retries=0, timeout=30.0) as client:
            return client.responses.create(**kwargs)
    try:
        response = provider_call(generate, **request)
    except Exception as error:
        error.chat_stage = 'ai_initial_call'
        raise
    if usage_accumulator:
        usage_accumulator.add_response(response)
    if check_attempt:
        check_attempt()
    try:
        name, arguments = parse_call(response)
    except ProviderResponseInvalid as error:
        event('schema','failed',request_id=getattr(agent_tools,'request_id',None),reason=error.reason)
        raise
    event('schema','validated',count=1,tool=name,request_id=getattr(agent_tools,'request_id',None))
    return AgentResponse(agent_tools.dispatch(name, arguments))
