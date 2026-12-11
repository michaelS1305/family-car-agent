# TestFlight upload paths

This document describes implementation, not authorization to upload or publish. A TestFlight upload is not an App Store public release.

## Manual upload of an existing Production IPA

The operator procedure is maintained once in [RELEASE — TestFlight](../docs/RELEASE.md#testflight-existing-ipa-no-rebuild). `.github/workflows/ios-testflight-manual.yml` pins the source run/artifact and expected version/build in YAML; there are no source-selection dispatch inputs. Review those fields before an authorized run. Updating them requires a separately approved, narrow workflow change through the normal promotion process.

The workflow downloads the existing signed artifact/report, checks its integrity and expected app metadata, then uploads those exact IPA bytes. It neither builds nor signs. Verify App Store Connect before retrying an uncertain upload and verify processing after upload acceptance. Never substitute a Development or expired/unrelated artifact.

## Optional automatic route

`ios.yml` contains a separate main-only opt-in route guarded by `FCA_TESTFLIGHT_UPLOAD_ENABLED`, the event/run attempt and successful signing/gates. Unaffected changes may produce no new iOS artifact. A main push is not, by itself, proof of an upload. Repository variables and store state require operator verification.

The existing main build-number allocator maps the workflow run number into a monotonic three-part namespace and fails on exhaustion; reruns do not receive a fresh namespace. Do not reset counters, renumber an existing IPA, or build again merely to recover an upload. See the workflow's allocator and signing report for the actual version/build. Upload success, processing success and tester availability are distinct outcomes.
