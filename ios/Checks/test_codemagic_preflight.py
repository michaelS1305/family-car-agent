"""Synthetic preflight regression; no Apple credentials or keychain required."""
import base64
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import plistlib
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("preflight", Path(__file__).with_name("codemagic-preflight.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PreflightTests(unittest.TestCase):
    def run_case(self, bad=None):
        encoded = base64.b64encode(b"synthetic").decode()
        config = {"BUNDLE_ID": "com.familycaragent.app.dev", "PROJECT_ID": "family-car-agent-dev",
                  "GCM_SENDER_ID": "452367109329", "GOOGLE_APP_ID": "1:452367109329:ios:abcdef"}
        values = {"FCA_IOS_DEV_CERT_P12_BASE64": encoded, "FCA_DEV_PROFILE_BASE64": encoded,
                  "FCA_IOS_DEV_CERT_P12_PASSWORD": "PRIVATE_SENTINEL",
                  "FCA_IOS_DEV_GOOGLE_SERVICE_INFO_BASE64": base64.b64encode(plistlib.dumps(config)).decode()}
        if bad in values:
            values[bad] = "!PRIVATE_SENTINEL!" if "BASE64" in bad else ""
        calls = []
        def call(label, *args):
            calls.append(label)
            if label == bad:
                raise RuntimeError("PRIVATE_SENTINEL")
            if label == "Provisioning profile decoding":
                return plistlib.dumps({"DeveloperCertificates": [b"synthetic"]})
            if label == "Temporary Keychain creation":
                Path(args[-1]).touch()
            return b""
        output = io.StringIO()
        with patch.dict(os.environ, values, clear=True), patch.object(module.signing, "call", side_effect=call), \
             patch.object(module.signing, "get_user_keychains", return_value=["original"]), \
             patch.object(module.signing, "set_user_keychains") as restore, \
             patch.object(module.signing, "verify_profile", side_effect=ValueError("PRIVATE_SENTINEL") if bad == "profile" else None), \
             patch.object(module.signing, "signing_identity", side_effect=ValueError("PRIVATE_SENTINEL") if bad == "identity" else None), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = module.preflight()
        self.assertNotIn("PRIVATE_SENTINEL", output.getvalue())
        self.assertEqual(result, 1 if bad else 0)
        if "Temporary Keychain creation" in calls:
            self.assertIn("Temporary Keychain deletion", calls)
            restore.assert_called_once_with(["original"])
        if bad in values or bad == "profile":
            self.assertNotIn("Certificate import", calls)

    def test_success(self):
        self.run_case()

    def test_failures_stop_and_do_not_leak(self):
        for failure in ("FCA_IOS_DEV_CERT_P12_BASE64", "FCA_DEV_PROFILE_BASE64",
                        "FCA_IOS_DEV_CERT_P12_PASSWORD", "FCA_IOS_DEV_GOOGLE_SERVICE_INFO_BASE64",
                        "profile", "Certificate import", "identity"):
            with self.subTest(failure=failure):
                self.run_case(failure)


if __name__ == "__main__":
    unittest.main()
