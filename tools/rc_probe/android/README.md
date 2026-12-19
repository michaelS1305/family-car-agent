# Android billing probe

Use only the standalone Play application `com.familycaragent.billingprobe`. The checkout's
Android wrapper supplies Gradle. The separate settings file excludes the FCA application,
Google Services plugin and signing configurations. This lab grants no FCA benefits.

## Local verification

From the repository root on Windows with JDK 17, Android SDK 36 and ANDROID_HOME set:

```powershell
.\android\gradlew.bat -p tools/rc_probe/android :app:testDebugUnitTest :app:compileReleaseKotlin :app:lintDebug :app:lintRelease
python -B -m unittest discover -s tools/rc_probe -p 'test_*.py'
```

Use the Gradle wrapper with `-p` for every task. Keep credentials and generated files outside Git.
Review the merged release manifest for the package, version code and billing permission.
Validate the three Play subscriptions against the matching monthly base plans. Configure
`fca_dev_plus_personal`, `fca_dev_plus_family_s`, `fca_dev_plus_family_m` in Play.
Link each `<subscription>:monthly` in RevenueCat Development to the existing entitlement
named by removing the `fca_dev_` prefix. No offering is required.

## Signing and distribution gates

Only after separate approval for key creation and a signed internal bundle, set
`PROBE_SIGN_DIR` to an existing encrypted, owner-only, non-synced folder outside the
checkout. Use a new upload key on first setup only. Keep its encrypted backup and the
password separately. Never use FCA keys, cloud service JSON or command-line passwords.
Use an interactive terminal with password prompts. Stop on any command failure.

```powershell
$ErrorActionPreference = 'Stop'
if (!$env:PROBE_SIGN_DIR) { throw 'Select a private signing folder' }
$dir = (Resolve-Path -LiteralPath $env:PROBE_SIGN_DIR).Path
if ($dir.StartsWith((Get-Location).Path, [StringComparison]::OrdinalIgnoreCase)) { throw 'Private folder required' }
$key = Join-Path $dir 'probe-upload.p12'
if (Test-Path -LiteralPath $key) { throw 'Already provisioned. Do not replace the upload key.' }
keytool -genkeypair -storetype PKCS12 -keystore $key -alias probe-upload -keyalg RSA -keysize 3072 -validity 10000 -dname 'CN=Billing Probe Upload'
if ($LASTEXITCODE) { throw 'Key generation failed' }
```

For each approved build confirm a fresh versionCode and that the fingerprint matches the
recorded probe upload certificate. Use the same private folder as above.

```powershell
if (!$env:PROBE_SIGN_DIR) { throw 'Private folder required' }
$dir = (Resolve-Path -LiteralPath $env:PROBE_SIGN_DIR).Path
$key = Join-Path $dir 'probe-upload.p12'
$out = Join-Path $dir 'billingprobe-v1.aab'
if (!(Test-Path -LiteralPath $key) -or (Test-Path -LiteralPath $out)) { throw 'Check private input and output' }
keytool -list -v -keystore $key -alias probe-upload
if ($LASTEXITCODE) { throw 'Check upload certificate' }
.\android\gradlew.bat -p tools/rc_probe/android :app:bundleRelease
if ($LASTEXITCODE) { throw 'Bundle failed' }
$bundle = 'tools/rc_probe/android/app/build/outputs/bundle/release/app-release.aab'
jarsigner -keystore $key -signedjar $out $bundle probe-upload
if ($LASTEXITCODE) { throw 'Signing failed' }
jarsigner -verify -verbose -certs $out
if ($LASTEXITCODE) { throw 'Verification failed' }
keytool -printcert -jarfile $out
if ($LASTEXITCODE) { throw 'Certificate missing' }
Get-FileHash -Algorithm SHA256 -LiteralPath $out
```

Require verified bundle entries and matching SHA-256 certificate fingerprints. Investigate
unsigned content or unexpected signers. A self-signed upload certificate is expected.
Record the bundle digest privately. Upload only with separate approval.

1. Select the probe in Play Console. Open Testing → Internal testing and select testers.
2. Choose Play App Signing with a new Google-generated signing key dedicated to the probe.
   Review any terms before acceptance. Never reuse the regular apps' signing keys.
3. Create an internal release. Upload the signed output only. Check package, version,
   signing certificate registration and all warnings before rolling out to the internal track.
4. Revalidate RevenueCat credentials once the package is recognized. Finish required listing
   details if necessary. Do not broaden account permissions to address a missing package.
5. Configure License testing separately. Use the same dedicated Google test account for
   enrollment, opt-in link and Play installation. An internal tester can incur real charges.
   Stop unless the Google purchase sheet explicitly shows a test payment method.

## Physical checks

Provision the [receiver](../README.md) before purchases. Enter only the Google public SDK
key of the Development project. The prefix cannot verify project membership. Use an
isolated test device. The app checks existing account state but cannot guarantee Play
license tester status before checkout. Never enter a service account credential.

Enter the same run UUID and letter as on iOS. The UUID is fixed after SDK setup for
this process. Reconnect explicitly after process loss. Check CustomerInfo and all three
products. Look for monthly prices and matching store and environment. Refresh manually
after returning from Play or a lost response. Never retry a pending or unknown purchase
without reconciling Play and RevenueCat. The pending UI lock lasts for the session only.
Restore changes attribution and requires explicit approval.

- P02 → P04 → P14. Start with a clean tester and identity. Verify Play purchase, signed
  delivery and iOS access with that identity without Restore. Open Manage in Google Play.
  Record only changes actually available in the external UI. An in-app replacement does
  not satisfy P14. Replacement requests use full-price upgrades and deferred downgrades.
- P03 → P08. Use a separate identity with confirmed Apple access. Verify Android access
  without Restore. Only after explicit dual-purchase approval use the marked P08 action.
  Compare subscription sources and both delivery streams even if one entitlement wins.
  Product-level prevention of duplicate grants remains a separate backend test.

Use only synthetic account letters, timestamps, safe status codes and mapped plan names
in reports. Do not share screenshots of payment sheets, order identifiers or logs.
