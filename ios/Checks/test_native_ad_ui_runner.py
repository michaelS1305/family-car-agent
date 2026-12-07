"""Exercise the runner's fail-closed behavior using fake CLI tools, not UIKit.

Run on Linux/macOS. Real UIKit execution is exclusively the simulator script.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NativeAdRunnerTests(unittest.TestCase):
    def run_case(self, *, simulator=True, build_code=0, passed=8, skipped=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Checks").mkdir()
            (root / "Tests/ChatNativeAdCardTests").mkdir(parents=True)
            script = root / "Checks/run-native-ad-ui-checks.sh"
            script.write_text((ROOT / "Checks/run-native-ad-ui-checks.sh").read_text())
            shutil.copyfile(ROOT / "Tests/ChatNativeAdCardTests/ChatNativeAdCardTests.swift",
                            root / "Tests/ChatNativeAdCardTests/ChatNativeAdCardTests.swift")
            binaries = root / "bin"
            binaries.mkdir()
            scratch = root / "scratch"
            scratch.mkdir()
            devices = {"devices": {"com.apple.CoreSimulator.SimRuntime.iOS-26-6": [
                {"name": "iPhone Test", "udid": "SYNTHETIC", "isAvailable": True, "state": "Shutdown"}
            ] if simulator else []}}
            summary = {"totalTestCount": 8, "passedTests": passed, "failedTests": 0, "skippedTests": skipped}
            xcrun = binaries / "xcrun"
            xcrun.write_text("#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps(" +
                              repr(devices) + " if sys.argv[1] == 'simctl' else " + repr(summary) + "))\n")
            xcodebuild = binaries / "xcodebuild"
            xcodebuild.write_text("#!/usr/bin/env python3\nimport json,os,sys\nfrom pathlib import Path\n"
                                 "Path(os.environ['RUNNER_TEMP'],'invocation.json').write_text(json.dumps(sys.argv[1:]))\n"
                                 f"sys.exit({build_code})\n")
            xcrun.chmod(0o755); xcodebuild.chmod(0o755)
            result = subprocess.run(["bash", str(script)], env={**os.environ, "RUNNER_TEMP": str(scratch),
                                    "PATH": str(binaries) + os.pathsep + os.environ["PATH"]}, capture_output=True, text=True)
            invoked = scratch / "invocation.json"
            return result.returncode, json.loads(invoked.read_text()) if invoked.exists() else None

    def test_executes_tests_not_only_build(self):
        code, args = self.run_case()
        self.assertEqual(code, 0)
        self.assertEqual(args[-1], "test")
        self.assertIn("-only-testing:ChatNativeAdCardTests", args)
        self.assertIn("platform=iOS Simulator,id=SYNTHETIC", args)
        self.assertIn("-test-timeouts-enabled", args)

    def test_missing_simulator_fails_without_building(self):
        code, args = self.run_case(simulator=False)
        self.assertNotEqual(code, 0)
        self.assertIsNone(args)

    def test_xcode_failure_propagates(self):
        code, _ = self.run_case(build_code=65)
        self.assertEqual(code, 65)

    def test_empty_or_skipped_suite_cannot_pass(self):
        for passed, skipped in [(0, 0), (7, 1)]:
            code, _ = self.run_case(passed=passed, skipped=skipped)
            self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
