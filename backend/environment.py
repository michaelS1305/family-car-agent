"""Explicit Backend identity. This module never reads credentials or infers identity."""
import logging
import os


logger = logging.getLogger("fca.environment")
_LEGACY_NAMES = {"development": "dev", "production": "prod"}
_COMPONENT_KEYS = ("NATIVE_PUSH_ENVIRONMENT", "APPLE_CREDENTIAL_ENVIRONMENT")


class EnvironmentUnavailable(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__("AI_ENVIRONMENT_UNAVAILABLE")


def resolve_environment(environ=None):
    """Validate central identity and every explicitly configured legacy identity.

    Unconfigured optional components are permitted. Empty configured values are
    invalid. This check does not replace either component's security validation.
    Call at inference admission, never at app startup or proposal approval.
    """
    values = os.environ if environ is None else environ
    name = values.get("FCA_ENVIRONMENT")
    reason = None
    component = "backend"
    if name is None:
        reason = "ENVIRONMENT_MISSING"
    elif name not in _LEGACY_NAMES:
        reason = "ENVIRONMENT_UNKNOWN"
    else:
        for key in _COMPONENT_KEYS:
            if key in values and values[key] != _LEGACY_NAMES[name]:
                reason = "ENVIRONMENT_CONFLICT"
                component = "native_push" if key == _COMPONENT_KEYS[0] else "apple"
                break
    if reason:
        logger.warning("operation=ai_environment outcome=blocked reason=%s component=%s", reason, component)
        raise EnvironmentUnavailable(reason)
    return name
