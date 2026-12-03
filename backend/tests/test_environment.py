import unittest
from unittest.mock import patch

from environment import EnvironmentUnavailable, resolve_environment


class EnvironmentTests(unittest.TestCase):
    def test_canonical_and_matching_components(self):
        for canonical, legacy in (("development", "dev"), ("production", "prod")):
            with self.subTest(environment=canonical):
                values = {"FCA_ENVIRONMENT": canonical}
                self.assertEqual(resolve_environment(values), canonical)
                for key in ("NATIVE_PUSH_ENVIRONMENT", "APPLE_CREDENTIAL_ENVIRONMENT"):
                    values[key] = legacy
                    self.assertEqual(resolve_environment(values), canonical)

    def test_missing_unknown_and_no_inference_from_other_values(self):
        for value in (None, "", "dev", "prod", "Development", " production", "secret-value"):
            values = {"NATIVE_PUSH_ENVIRONMENT": "dev", "SUPABASE_URL": "https://development.invalid"}
            if value is not None:
                values["FCA_ENVIRONMENT"] = value
            with self.subTest(value=value), self.assertLogs("fca.environment") as logs:
                with self.assertRaises(EnvironmentUnavailable) as error:
                    resolve_environment(values)
                self.assertEqual(error.exception.reason, "ENVIRONMENT_MISSING" if value is None else "ENVIRONMENT_UNKNOWN")
                self.assertNotIn("secret-value", str(logs.output))
                self.assertNotIn("https://", str(logs.output))

    def test_each_conflicting_component_fails_closed(self):
        for canonical, wrong in (("development", "prod"), ("production", "dev")):
            for key in ("NATIVE_PUSH_ENVIRONMENT", "APPLE_CREDENTIAL_ENVIRONMENT"):
                for value in (wrong, "", "unknown"):
                    with self.subTest(key=key, value=value), self.assertLogs("fca.environment"):
                        with self.assertRaises(EnvironmentUnavailable) as error:
                            resolve_environment({"FCA_ENVIRONMENT": canonical, key: value})
                        self.assertEqual(error.exception.reason, "ENVIRONMENT_CONFLICT")

    def test_reads_current_configuration_without_cached_fallback(self):
        with patch.dict("os.environ", {"FCA_ENVIRONMENT": "development"}, clear=True):
            self.assertEqual(resolve_environment(), "development")
        with patch.dict("os.environ", {}, clear=True), self.assertLogs("fca.environment"):
            with self.assertRaises(EnvironmentUnavailable):
                resolve_environment()
