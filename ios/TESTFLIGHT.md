# TestFlight upload paths

This document describes implementation, not authorization to upload or publish. A TestFlight upload is not an App Store public release.

## Primary route and manual fallback

See [delivery procedure](../docs/RELEASE.md#testflight-existing-ipa-no-rebuild). A release-relevant main push may upload the verified Production IPA automatically when enabled. Manual dispatch uses dynamic source inputs only after a skipped automatic route. Never retry uncertain delivery or reuse a Development package.

The existing main build-number allocator maps the workflow run number into a monotonic three-part namespace and fails on exhaustion; reruns do not receive a fresh namespace. Do not reset counters, renumber an existing IPA, or build again merely to recover an upload. See the workflow's allocator and signing report for the actual version/build. Upload success, processing success and tester availability are distinct outcomes.

Both upload jobs use testflight-source-<producer run ID> with active cancellation disabled. A manual job also requires a completed successful producer with a skipped automatic job. Never use a second dispatch to resolve an uncertain result. Retain the seven-day window and escalate before expiry. A build number is unique within the unchanged iOS workflow namespace, but simultaneous runs may finish out of order.
