#!/usr/bin/env bash
# Real UIKit/SwiftUI execution. Synthetic assets only; never initialize/request ads.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${RUNNER_TEMP:?Set RUNNER_TEMP to a scratch directory outside the repository}"
result="$RUNNER_TEMP/fca-native-ad-ui.xcresult"
if [[ -e "$result" ]]; then
  echo 'Refusing to overwrite an existing UIKit test result.' >&2
  exit 1
fi
xcrun simctl list devices available --json > "$RUNNER_TEMP/fca-native-ad-simulators.json"
destination=$(python3 - "$RUNNER_TEMP/fca-native-ad-simulators.json" <<'PY'
import json
import sys
with open(sys.argv[1]) as stream:
    runtimes = json.load(stream)["devices"]
devices = [device for runtime, values in runtimes.items() if ".iOS-" in runtime
           for device in values if device.get("isAvailable") and device["name"].startswith("iPhone")]
if not devices:
    raise SystemExit("No installed iPhone Simulator is available; UIKit tests must not be skipped.")
print(sorted(devices, key=lambda device: (device.get("state") != "Booted", device["name"]))[0]["udid"])
PY
)
xcodebuild -scheme FamilyCarAgent \
  -destination "platform=iOS Simulator,id=$destination" \
  -configuration Debug \
  -derivedDataPath "$RUNNER_TEMP/fca-native-ad-ui-derived" \
  -resultBundlePath "$result" \
  -only-testing:ChatNativeAdCardTests \
  -parallel-testing-enabled NO \
  -test-timeouts-enabled YES \
  -default-test-execution-time-allowance 30 \
  -maximum-test-execution-time-allowance 60 \
  CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO test
xcrun xcresulttool get test-results summary --path "$result" > "$RUNNER_TEMP/fca-native-ad-ui-summary.json"
python3 - "$RUNNER_TEMP/fca-native-ad-ui-summary.json" <<'PY'
import json
import re
import sys
from pathlib import Path
expected = len(re.findall(r"func test\w+\(", Path("Tests/ChatNativeAdCardTests/ChatNativeAdCardTests.swift").read_text()))
with open(sys.argv[1]) as stream:
    summary = json.load(stream)
if not (expected > 0 and summary.get("totalTestCount") == expected
        and summary.get("passedTests") == expected and summary.get("failedTests") == 0
        and summary.get("skippedTests") == 0):
    raise SystemExit("UIKit suite did not execute and pass every expected test; inspect the xcresult bundle.")
print(f"PASS: {expected} UIKit tests executed on iPhone Simulator; none skipped.")
PY
