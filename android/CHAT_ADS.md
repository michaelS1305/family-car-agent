# Android chat native ads — Phase 2

Local implementation; commercial activation is not approved. Server policy is environment-specific and must be checked by the operator;
the local commercial gate remains false. No migration, quota, environment setting or backend change is needed
for this Android code. The already-applied chat ads migration must not be rerun.

## Boundaries

The server owns frequency, user-wide counting, eligibility and one-shot claims.
`ChatAdsApi` calls the existing authenticated policy/claim endpoints with a single
attempt (including on HTTP 401); it sends no chat content. `ChatAdsController` only
tracks request IDs begun and answered in the current visible, foreground chat
session. It has no frequency counter and no persistence. History, pagination,
re-entry, decisions and old pending recovery do not create local candidates.
The backend remains authoritative about model errors and completed logical AI
messages. Current-session starts/completions are retained in memory while policy work is
active, subject to the original deadline; history is never used to reconstruct them.

The UI signals that an assistant answer and all of its proposal cards are composed
before claiming. The answer is never delayed for ads. One ad is anchored after
that group. A successful new load destroys/replaces the old ad; no fill retains the
old ad until its original expiry. Exit, background, owner/family change, consent
change, policy disable/version change or policy failure removes the ad. Returning
to the screen starts a new session, not a replay of missed opportunities.

Policy refresh occurs on chat entry/foreground, connectivity restoration and new
eligible answer presentation. Concurrent refresh/claim work is coalesced. A displayed-answer event waits in
current-session memory while policy/load work is busy and is consumed once it can
be processed safely. Deadline/session checks run again; failed claims or loads are
not retried and no backlog survives exit. No polling is used.
Server time establishes the session boundary. A monotonic deadline is calculated
from expires_at minus server_time, subtracting the entire claim round trip and
capped by both policy permit_seconds and 300 seconds. Changing the device wall
clock cannot lengthen a permit. A one-shot local timer destroys the displayed ad.
Asynchronous callbacks recheck session, owner, consent, policy and deadline.
Without polling, a remote kill switch is observed at the next approved refresh
point; an already-granted display can remain until its existing <=300s deadline.

The SDK loader has a process-wide single-flight guard, including across Activity
recreation. It retains Application context only; late results are destroyed.
NativeAdView and MediaView handle clicks, impressions, video and official AdChoices.
FCA does not call performClick/recordImpression or add click handlers to the card.
Media uses FIT_CENTER, fixed dimensions of max(120dp, 256 physical pixels divided
by density), and does not stretch to text-column height. The optional advertiser
icon is 28×28dp and its space disappears when absent. Horizontal is the default
when reading width permits; narrow widths/large text use a vertical layout without
truncating text. Ordinary-content height targets 166–190dp, not a hard clipping cap. Test coverage exercises native Android
view measurement in RTL/LTR and both color palettes. Real creative rendering still
requires device acceptance.

## SDK and privacy

Pinned stable dependencies verified on 2026-12-06:
- Google Mobile Ads **Next-Gen 1.7.0** (not the legacy Mobile Ads artifact).
- User Messaging Platform **4.0.0**.

Ads initialization occurs only after policy, consent and a valid claim. It runs
outside the main thread and waits for initialization completion. Before that call,
RequestConfiguration disables coarse-location collection, disables publisher
privacy personalization, and sets maximum content rating T. Video starts muted.
The optional SDK crash reporter is explicitly disabled at initialization to avoid
adding another crash-data collection channel. The merged manifest removes AD_ID and the SDK-added READ_BASIC_PHONE_STATE
permission. Existing FCA coarse/fine/background location permissions remain. An explicit
RECEIVE_BOOT_COMPLETED merge preserves the permission previously supplied by FCA's
WorkManager dependency: the Ads library otherwise removes it transitively. No new
receiver or background job is introduced.
The SDK still transitively includes its identifier/location libraries; removing
permissions and configuring collection explicitly is necessary even with NPA.
No mediation adapters or additional analytics integration are introduced.

UMP is checked at Activity launch (including recreation). Cached canRequestAds
alone does not bypass the update/form sequence. Failures leave ads unavailable
without blocking FCA. Settings exposes the official privacy options form when UMP
requires it; opening that form immediately invalidates current ad consent.
Regional RDP/TCF/GPP signals are managed by UMP and consumed by the SDK; FCA does
not infer geography or force RDP off. No consent-sync ID, user/family/car ID, chat
content, coordinates, or manually supplied device ID is passed to Google.
Network SDKs necessarily receive IP/network metadata; this is not a promise of
zero tracking or of anonymous advertising.

No age, date of birth or age assertion is collected or sent. Child/under-age/teen
flags are not set as facts about an unknown user. NPA, T, no AD_ID and location
suppression do not settle the commercial minor-consent policy. That policy, store
privacy declarations, published UMP messages and legal disclosures require owner
review before commercial activation.

## Identifiers and release gate

Dev App ID: ca-app-pub-3940256099942544~3347511713 (Google test).
Prod App ID: (configured Production identifier; see app configuration) (owner-supplied, also used by UMP).
Test mode always initializes Ads with Google's test App ID and requests Google's
Native test unit ca-app-pub-3940256099942544/2247696110 in both flavors.
The official video test unit constant is available for a separately approved
physical test harness: ca-app-pub-3940256099942544/1044960115. There is no in-app
switch or automatic fallback to that unit.
Prod commercial unit: (configured Production identifier; see app configuration).
`ADS_COMMERCIAL_ENABLED=false` in both flavors. Even an accidental server
commercial policy cannot request a commercial ad with this build. Dev can never
select commercial IDs. Commercial release needs separate explicit owner approval
and a targeted release-gate change; do not toggle it during this phase.
No AdMob IDs are credentials. Existing authentication and environment guards are
unchanged. The initialized SDK identity cannot switch in-process.

## Local verification

From android with the existing JDK/configuration:

```powershell
.\gradlew.bat :app:testDevDebugUnitTest :app:lintDevDebug :app:assembleDevDebug :app:testProdDebugUnitTest :app:lintProdDebug :app:assembleProdDebug
```

New tests under app/src/test/java/il/fca/companion/ads use synthetic gateways,
permits, consent callbacks and creatives. They do not initialize the SDK, request
ads, contact FCA, or call AI. Inspect the merged manifests for each flavor: no
AD_ID/READ_BASIC_PHONE_STATE, business location and WorkManager reboot permissions
preserved, correct
App ID, no MobileAds auto-init provider. Release signing/device runtime are not
proven by debug assembly.

## Device acceptance before enabling test policy

1. Publish/configure the intended UMP messages in AdMob when approved; current
   drafts are not sufficient evidence of working consent. Exercise required/not
   required/denied/error and privacy withdrawal using approved UMP test devices.
2. Enable only Development **test** policy through the owner-managed process.
   Verify a live eligible response plus all proposal cards precedes the test ad;
   approvals/cancellations, history and recovery from an older session never claim.
3. Exercise test image and video creatives, muted playback, AdChoices, attribution,
   SDK CTA, RTL, light/dark, large text, scrolling, keyboard and TalkBack.
4. Verify no fill/lost claim response, offline/reconnect, policy off/version change,
   expiry, rotation, dashboard navigation, logout, account/family change and return
   from background. No duplicates/retries; existing chat recovery remains usable.
5. Inspect SDK network/privacy behavior with location permission granted, including
   RDP regional signals. Confirm no AD_ID access and measure memory/video/frame
   performance on devices. Application-side flags are not a packet-level audit.
6. Production physical tests must still use server test mode/Google test units.
   Do not click commercial ads. Store release/signing and commercial activation
   are outside this local change.

## Official references

- https://developers.google.com/admob/android/next-gen/quick-start
- https://developers.google.com/admob/android/next-gen/targeting
- https://developers.google.com/admob/android/next-gen/native
- https://developers.google.com/admob/android/next-gen/native/advanced
- https://developers.google.com/admob/android/next-gen/native/options
- https://developers.google.com/admob/android/privacy
- https://developers.google.com/admob/android/next-gen/privacy/us-states
- https://support.google.com/admob/answer/6329638
