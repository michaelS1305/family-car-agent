"""Internal interpretation result; the public chat response remains plain text."""
from copy import deepcopy
from types import MappingProxyType


class AgentResponse(str):
    """Keep text compatibility while retaining the structured dispatch outcome.

    Business refusals and requests for clarification are completed answers, not
    model failures. Exceptions still use the existing failure/recovery path.
    """
    def __new__(cls, result):
        value = super().__new__(cls, result['text'])
        value.result = MappingProxyType(deepcopy(result))
        value.code = result.get('code')
        value.error_category = {
            'INVALID_ACTION': 'model_validation',
            'INVALID_MODEL_ARGUMENTS': 'model_validation',
            'INVALID_CALENDAR_INPUT': 'model_validation',
            # A caught plain ValueError is not a successful interpretation.
            # TemporalClarification retains its own distinct clarification code.
            'INVALID_INPUT': 'input_validation',
        }.get(value.code)
        return value

    @property
    def ad_eligible(self):
        return bool(self.code) and self.error_category is None
