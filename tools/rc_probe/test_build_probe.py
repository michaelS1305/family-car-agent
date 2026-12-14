"""Offline guard, signing and cleanup checks. No Apple commands or real credentials."""
import os
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch
import uuid

import build_probe as job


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
