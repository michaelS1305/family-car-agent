"""Offline guard, signing and cleanup checks. No Apple commands or real credentials."""
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch
import uuid

import build_probe as job


class DiagnosticTests(unittest.TestCase):
    def test_unknown_swift_error_exposes_only_safe_context(self):
        output = (b"/Users/private/Probe.swift:87: fatal error: unexpected async closure "
                  b"'privateName' uses MainActor example@example.invalid\n")
        self.assertEqual(job.build_diagnostics(output), [
            "Probe.swift:87 unclassified error fatal unexpected closure async MainActor"])

    def test_unknown_signing_error_redacts_values(self):
        output = (b"xcodebuild: error: invalid identity 'example@example.invalid' "
                  b"keychain /Users/private/secret TEAM123456 PROBE_PROFILE=private\n")
        self.assertEqual(job.build_diagnostics(output), [
            "Xcode unclassified error xcodebuild identity keychain invalid"])

    def test_failed_command_summary_without_error_line(self):
        output = (b"ld: warning: unrelated\nThe following build commands failed:\n"
                  b"    SwiftDriver SandboxProbe normal arm64 /private/path\n"
                  b"    CodeSign /private/path\n")
        self.assertEqual(job.build_diagnostics(output), [
            "Failed command: SwiftDriver", "Failed command: CodeSign",
            "Last observed build phase: CodeSign"])

    def test_compiler_location_without_source_or_path(self):
        output = (b"/Users/private/Probe.swift:117:19: \x1b[31merror:\x1b[0m "
                  b"value of type 'Purchases' has no member 'privateValue'\n"
                  b"    private source line\n")
        self.assertEqual(job.build_diagnostics(output),
                         ["Probe.swift:117:19 member unavailable Purchases"])

    def test_signing_details_are_not_echoed(self):
        output = (b"CodeSign /private/path\n"
                  b"error: Provisioning profile 'private' doesn't include signing certificate "
                  b"'Apple Development: example@example.invalid (TEAM123456)'\n"
                  b"error: PROBE_IDENTITY=private PROBE_PROFILE=private\n"
                  b"-----BEGIN PRIVATE KEY-----\n\xffsecret\n")
        self.assertEqual(job.build_diagnostics(output), [
            "Xcode profile excludes signing certificate", "Xcode unclassified error",
            "Last observed build phase: CodeSign"])

    def test_duplicates_and_limit(self):
        lines = [f"Catalog.swift:{i}:1: error: cannot find private" for i in range(1, 21)]
        self.assertEqual(len(job.build_diagnostics("\n".join(lines * 2).encode())), 12)
        self.assertEqual(len(job.build_diagnostics((lines[0] + "\n").encode() * 4)), 1)

    def test_unknown_does_not_dump_raw_output(self):
        self.assertEqual(job.build_diagnostics(b"private build log\n** BUILD FAILED **"),
                         ["No recognized Xcode diagnostic"])

    @patch.object(job.subprocess, "run")
    def test_failure_still_blocks_packaging(self, run):
        run.return_value.returncode = 65
        run.return_value.stdout = b"error: no such module 'RevenueCat' private"
        with redirect_stderr(io.StringIO()) as log:
            with self.assertRaisesRegex(job.signing.SignError, "exit 65"):
                job.compile_probe("xcodebuild", "PROBE_TEAM=private")
        self.assertEqual(log.getvalue(), "Probe diagnostic: Xcode module not found RevenueCat\n")
        run.assert_called_once_with(("xcodebuild", "PROBE_TEAM=private"),
                                    stdout=job.subprocess.PIPE, stderr=job.subprocess.STDOUT)

    @patch.object(job.subprocess, "run")
    def test_success_is_silent(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = b"private output"
        with redirect_stderr(io.StringIO()) as log:
            job.compile_probe("xcodebuild")
        self.assertEqual(log.getvalue(), "")


class ProbeBuildTests(unittest.TestCase):
    def setUp(self):
        self.env = dict(CM_BRANCH="develop", CM_TRIGGER_SOURCE="api",
                        CM_PULL_REQUEST="false", CM_BUILD_STARTED_BY="fixture")
        self.info = dict(CFBundleIdentifier=job.BUNDLE, CFBundleExecutable="SandboxProbe",
                         CFBundleSupportedPlatforms=["iPhoneOS"])
        self.ent = {"application-identifier": job.signing.TEAM + "." + job.BUNDLE,
                    "com.apple.developer.team-identifier": job.signing.TEAM,
                    "get-task-allow": True}

    def test_manual(self):
        job.guard(self.env)

    def test_reject_other_builds(self):
        for field, value in [("CM_BRANCH", "main"), ("CM_TAG", "test"),
                             ("CM_PULL_REQUEST", "true"), ("CM_TRIGGER_SOURCE", "webhook"),
                             ("CM_TRIGGER_SOURCE", "schedule"), ("CM_BUILD_STARTED_BY", "")]:
            with self.subTest(field=field, value=value), self.assertRaises(job.signing.SignError):
                job.guard({**self.env, field: value})

    def test_debug(self):
        job.validate(self.info, self.ent)

    def test_other_targets(self):
        for name in self.info:
            with self.assertRaises(job.signing.SignError):
                job.validate({**self.info, name: "other"}, self.ent)

    def test_other_permissions(self):
        for name in [*self.ent, "aps-environment", "keychain-access-groups"]:
            with self.assertRaises(job.signing.SignError):
                job.validate(self.info, {**self.ent, name: ["other"]})

    def test_reject_corrupt_inputs(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {job.CERT: "!!"}):
            with self.assertRaises(job.signing.SignError):
                with job.credentials(Path(tmp)):
                    self.fail("bad input accepted")

    def test_cleanup_after_failure(self):
        profile = plistlib.dumps(dict(UUID=str(uuid.uuid4()), DeveloperCertificates=[b"stub"]))
        def fake(label, *args):
            if label == "Create":
                Path(args[-1]).touch()
            if label == "Profile":
                return profile

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                job.CERT: "YQ==", job.PROFILE: "Yg==", job.PASSWORD: "fixture"}), \
                patch.object(Path, "home", return_value=Path(tmp)), \
                patch.object(job, "call", side_effect=fake) as calls, \
                patch.object(job.signing, "get_user_keychains", return_value=["old"]), \
                patch.object(job.signing, "set_user_keychains") as keys, \
                patch.object(job.signing, "verify_profile"), \
                patch.object(job.signing, "signing_identity", return_value="identity"):
            with self.assertRaisesRegex(RuntimeError, "synthetic"):
                with job.credentials(Path(tmp)):
                    self.assertNotIn(job.PASSWORD, os.environ)
                    self.assertFalse((Path(tmp) / "dev.p12").exists())
                    self.assertEqual(len(list(Path(tmp).rglob("*.mobileprovision"))), 2)
                    raise RuntimeError("synthetic")
            keys.assert_called_with(["old"])
            self.assertEqual(calls.call_args.args[0], "Delete")
            self.assertEqual(len(list(Path(tmp).rglob("*.mobileprovision"))), 1)
