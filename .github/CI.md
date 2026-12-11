# CI implementation details

Current repository behavior; live branch protections, environment approvals and secret availability are not established by this document. See [release operations](../docs/RELEASE.md) and [configuration names](../docs/ENVIRONMENTS.md). Only trusted, reviewed revisions may receive signing credentials.

## Component-aware validation and release

All four existing workflows report on PRs targeting develop/main and pushes to
both branches. Required check names remain `Android required`, `iOS required`,
`backend`, and `web`. Workflow compatibility does not require renaming checks;
actual enforcement is a separate owner configuration.

`.github/component_scope.py` emits independent validation/release decisions.
Checkout fetches full history. PRs compare merge-base(base SHA, head SHA) to head;
pushes compare before/after. Git's NUL-delimited diff includes both rename names,
deletions and every file (no API truncation limit). Missing history, malformed
input, manual dispatch and unknown paths conservatively require all components.
Manual dispatch still respects the existing mobile input/branch/opt-in gates.

| Changes | Validation | New release inputs |
|---|---|---|
| android/** | Android | Android |
| ios/** | iOS | iOS |
| website/** | Web | Web |
| Backend tests/docs only | Backend | Backend (no deploy job) |
| Contact implementation/tests | Backend + Web | Backend |
| device_api.py or take_session_metadata.py | Backend + Android + iOS | Backend |
| Other Backend implementation | Backend + all clients (conservative) | Backend |
| supabase/** | Backend + Android + iOS | Backend/database (no deployment) |
| assets/** | Android + iOS + Web | All asset consumers |
| A component's workflow | That component | That component |
| Android retry helper/tests | Android | None |
| Dedicated manual TestFlight workflow only | Scope/policy/YAML checks | None |
| Unknown/shared scope tooling/incomplete diff | All | All (conservative) |

All scope jobs run classifier and workflow-policy checks, including upload-only
YAML/shell syntax. File rules are deliberately conservative, not an inferred
semantic API compatibility guarantee. Extend exemptions only with reviewed
consumer evidence. Website does not consume vehicle/session database tables.

For a proven unaffected component, the always-running required job reports an
explicit successful no-op and scope reasons. Affected validation must succeed;
unexpected failure, cancellation or skipped validation fails. Production release
requires successful signing; disabled opt-in or an untrusted source cannot count
as successful signing. Validation-only shared Backend/database changes do not
require unchanged mobile binaries to be rebuilt/signed.

Development pushes and PRs use Development validation; main PRs/pushes use
Production validation. Production signing remains limited to trusted internal
**develop -> main** PRs, explicit develop manual inputs, and trusted main pushes.
Android now also validates main pushes and signs there only when Android release
inputs changed, using the same repository restriction as iOS and the existing
`android-production` environment. Fork/feature PRs never gain signing secrets;
if a main PR requires signing and is not trusted, the required gate fails.
iOS Dev signing remains develop-only and only for changed release inputs.

Automatic TestFlight upload retains its existing main-only opt-in, environment,
artifact verification and successful-signing dependencies. Unaffected iOS has no
signed artifact, so it cannot trigger automatic upload. The dedicated manual
upload workflow, pinned artifact and all upload validations remain unchanged.
No artifact is reused across different commits by this change. An affected app
may still be built for both the PR merge candidate and the actual main commit.

## Android dependency reliability

Gradle dependency/wrapper caching and bounded Gradle HTTP 429 retries remain
unchanged, including signing-job caching. Only the dedicated integrity-verified Robolectric runtime cache is restored.
Before unit tests, prepare_robolectric_runtime.py downloads the SDK 35/36 jars
pinned in robolectric_runtime.json into a runner-temporary directory. SHA-512
sidecars were read from official Maven Central on 2026-11-25 and independently
checked against complete downloaded jars. These exact official sources are:

- https://repo.maven.apache.org/maven2/org/robolectric/android-all-instrumented/15-robolectric-13954326-i7/android-all-instrumented-15-robolectric-13954326-i7.jar.sha512
- https://repo.maven.apache.org/maven2/org/robolectric/android-all-instrumented/16-robolectric-13921718-i7/android-all-instrumented-16-robolectric-13921718-i7.jar.sha512

Only the official HTTPS endpoint is used; redirects are rejected. Downloads use
unique partial files, fsync, SHA-512 validation and atomic replacement. Existing
jars are rehashed before reuse; mismatches fail closed. The CI-only Gradle init
script rechecks the pinned hashes immediately before each Test task and supplies
robolectric.dependency.dir and robolectric.offline=true to the forked test JVM.
Missing jars fail explicitly. --info records the actual test-worker JVM arguments;
it does not enable credentials or change the application's behavior.

Preparation retries only HTTP 429/502/503/504, at most three attempts with 60/120s
delays. Checksum, TLS, permanent HTTP, partial and unclassified failures do not
retry. Logs contain artifact coordinates, attempt, HTTP status and fixed reason;
no raw exception messages or response bodies. A failed preparation does not start
the suite. Application test failures are never retried by this preparation step.
Gradle dependency resolution retains its separate existing strict 429 retry logic.

All available JUnit XML and HTML test reports are uploaded with always(), seven-day
retention, without continue-on-error on validation. No test filters or version
changes. Runtime and Gradle checks still depend on Maven Central availability;
persistent HTTP failures fail the required check rather than bypass tests.

Runtime versions/hashes must be reviewed together with Robolectric/SDK updates.
The compatibility regression compares the pinned version, test SDK annotations
and targetSdk. A different SDK cannot silently fall back to a network download.

## Artifacts and local validation

GitHub → Actions → relevant run → **Artifacts**. Download the artifact named
`android-production-aab-<SHA>`, `ios-production-ipa-<SHA>`,
`android-development-…-<SHA>` or `ios-development-ipa-<SHA>`.
Retention is seven days, including metadata reports. The App Store IPA is not an
ad-hoc installation package. Dev IPA device eligibility remains profile-dependent.

Local static checks (Python with PyYAML, Bash; existing local WSL tooling):

```text
python3 .github/test_component_scope.py
python3 .github/check_workflows.py
python3 .github/test_android_gradle_retry.py
python3 ios/Checks/test-production-push.py
```

These validate YAML, event/branch matrices, dependencies, revision binding, shell
and embedded Python syntax, and the iOS signing event fence using synthetic data.
They do not execute GitHub Actions, Xcode, Gradle, signing, or validate live secret
values. The first authorized Actions runs must verify runner/toolchain availability,
real credential/profile compatibility, artifact generation and protection behavior.

References: [GitHub secure use](https://docs.github.com/en/actions/reference/security/secure-use),
[environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments),
[variable availability](https://docs.github.com/en/actions/reference/workflows-and-actions/variables).


### Integrity-verified runtime cache

Android validation invokes `.github/actions/prepare-robolectric` before tests.
The cache key includes OS, architecture, the pinned manifest, preparation script,
offline Gradle init configuration and composite action. No broad restore keys.
Restore is followed unconditionally by SHA-512 verification against the checked-out
manifest, never a checksum supplied by the cache. Valid existing files need no network;
missing files use the same bounded downloader. Corrupt files fail closed, without
replacement, tests or cache saving. Only manifest-listed JAR paths are saved after
all manifest-listed artifacts verify, before tests. No temporary files or checksum sidecars are saved.
The existing Test JVM integrity check remains as defense in depth.
Cache service misses/eviction fall back to verified preparation; cache availability
is an optimization, not a trust boundary. Exact-key caches are immutable: a corrupt
or partial exact entry cannot be overwritten. A partial entry can be completed for
this run; repairing the persistent entry requires separately authorized cache deletion
or a reviewed cache-key generation bump. Never disable verification to repair it.

GitHub cache visibility (for a repository whose default branch is `main`; verify the live setting):
- main runs can restore main caches, not develop or PR merge-ref caches.
- develop runs can restore develop and default-main caches.
- PR runs can restore their merge-ref and allowed base/default-branch caches.
- PR-created caches stay scoped to that PR merge ref; they do not populate main.
Therefore the same key is intentionally branch-independent, but visibility is still
controlled by GitHub. Cross-branch availability cannot be proven by a local mock.
Reference: https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching

After review/merge, a separately authorized maintainer may seed the main cache with:
`gh workflow run robolectric-cache.yml --ref main`
This manual-only, main-only workflow checks out its exact trusted SHA and runs only
the shared restore/verify/save action. No Gradle, Android SDK, tests, signing, secrets,
release or deployment. It does not replace or satisfy Android required checks.
The workflow must first exist on main. If Maven returns 429, the existing three
attempts remain bounded; warming does not bypass network failure. No workflow was
triggered during local implementation. Once seeded, later compatible develop/PR/main
runs can use that main entry without requesting SDK jars from Maven Central.

Activation verification (not performed locally): warm main, inspect saved cache ref/key,
then inspect cache restoration and `verified_existing` for both SDKs in authorized
main/develop/PR runs. Confirm no `verified_download`/network calls on a warm hit.
Pinned digest checks remain mandatory even for PR-supplied cached content. Repository
review protections, not the classifier itself, protect trusted manifest/script changes.


### Pinned native runtime dependency (CI only)

The same verified Robolectric cache also stores the JAR and POM for exactly
`org.robolectric:nativeruntime-dist-compat:1.0.18`, in Maven directory layout.
Both SHA-512 digests are pinned in `robolectric_runtime.json` from Maven Central:

- https://repo.maven.apache.org/maven2/org/robolectric/nativeruntime-dist-compat/1.0.18/nativeruntime-dist-compat-1.0.18.jar.sha512
- https://repo.maven.apache.org/maven2/org/robolectric/nativeruntime-dist-compat/1.0.18/nativeruntime-dist-compat-1.0.18.pom.sha512

The published POM has no dependencies. CI's existing init script verifies both
files before dependency resolution and adds an exclusive settings-level Maven
repository for this exact group, module and version. It uses the verified POM
and disables Gradle metadata redirection. Other coordinates, including other
versions of this module, retain their normal repositories. Missing/corrupt native
files fail closed; they do not fall back to an unverified network download.
Application Gradle files and developer builds without the CI init script are unchanged.

The cache key remains independent of application Gradle files. A Gradle cache
miss after changing those files therefore does not require downloading this
native artifact when the verified cache is warm. This extension changes the
existing verified cache key once; the first cold preparation still requires
Maven Central and uses the existing bounded download retries (no new cache or
retry mechanism). A completely cold cache can still fail during a sustained 429.

Local offline integration regression: set `FCA_TEST_GRADLE` to an already
installed Gradle executable, then run `python .github/test_robolectric_runtime.py`.
It uses synthetic local Maven repositories, fresh Gradle user homes, changed
build files, unrelated dependencies and another native module version. It also
checks corruption and missing files with a warm Gradle cache. No Android build,
remote repository access or application configuration is required. Without this
variable only this integration test is skipped; the existing offline preparation
and CI policy regressions still run.
