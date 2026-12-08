import SwiftUI
import GoogleMobileAds
import UserMessagingPlatform

@MainActor final class AdConsent: ObservableObject {
    static let shared = AdConsent()
    @Published private(set) var revision = 0
    @Published private(set) var privacyOptionsRequired = false
    @Published private(set) var busy = false
    @Published private(set) var failed = false
    private var launched = false
    private var checked = false
    var canRequestAds: Bool { checked && !busy && ConsentInformation.shared.canRequestAds }

    static func configurePrivacy() {
        let configuration = MobileAds.shared.requestConfiguration
        configuration.coarseLocationCollectionEnabled = false
        configuration.setPublisherFirstPartyIDEnabled(false)
        configuration.publisherPrivacyPersonalizationState = .disabled
        configuration.maxAdContentRating = GADMaxAdContentRating.teen
        // Age is unknown. No age assertion and no ATT request. UMP owns regional RDP signals.
    }
    func launch() async {
        guard !launched, (try? AppEnvironment.current()) != nil else { return }
        launched = true; busy = true
        Self.configurePrivacy()
        let parameters = RequestParameters()
        let success: Bool = await withCheckedContinuation { continuation in
            ConsentInformation.shared.requestConsentInfoUpdate(with: parameters) { error in
                continuation.resume(returning: error == nil)
            }
        }
        checked = true
        if success {
            do { try await ConsentForm.loadAndPresentIfRequired(from: nil) }
            catch { failed = true }
        } else { failed = true }
        finish()
    }
    func privacyOptions() async {
        guard privacyOptionsRequired, !busy else { return }
        busy = true; failed = false; revision += 1
        do { try await ConsentForm.presentPrivacyOptionsForm(from: nil) }
        catch { failed = true }
        finish()
    }
    private func finish() {
        privacyOptionsRequired = ConsentInformation.shared.privacyOptionsRequirementStatus == .required
        busy = false; revision += 1
    }
}

@MainActor final class GoogleChatAdResource: ChatAdResource {
    private(set) var ad: NativeAd?
    weak var view: NativeAdView?
    init(_ ad: NativeAd) { self.ad = ad }
    func release() { view?.nativeAd = nil; view?.mediaView?.mediaContent = nil; view = nil; ad = nil }
}

/// Process-wide single loader. Cancellation invalidates results; it cannot start a second SDK load.
@MainActor final class GoogleChatAdSource: NSObject, ChatAdSource, NativeAdLoaderDelegate {
    static let shared = GoogleChatAdSource()
    private var initialized = false
    private var busy = false
    private var loader: AdLoader?
    private var continuation: CheckedContinuation<(any ChatAdResource)?, Never>?
    private var valid: (@MainActor () -> Bool)?

    func load(unit: String, valid: @escaping @MainActor () -> Bool) async -> (any ChatAdResource)? {
        guard !busy, valid(), AdConsent.shared.canRequestAds,
              unit == ChatAdsConfiguration.testUnit || (ChatAdsConfiguration.ADS_COMMERCIAL_ENABLED && unit == ChatAdsConfiguration.productionUnit),
              let environment = try? AppEnvironment.current(),
              Bundle.main.object(forInfoDictionaryKey: "GADApplicationIdentifier") as? String ==
                (environment == .production ? ChatAdsConfiguration.productionApp : ChatAdsConfiguration.testApp) else { return nil }
        busy = true
        if !initialized {
            AdConsent.configurePrivacy()
            await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
                MobileAds.shared.start { _ in done.resume() }
            }
            initialized = true
        }
        guard valid(), AdConsent.shared.canRequestAds else { busy = false; return nil }
        self.valid = valid
        return await withCheckedContinuation { continuation in
            self.continuation = continuation
            let video = VideoOptions(); video.shouldStartMuted = true
            let options = NativeAdViewAdOptions(); options.preferredAdChoicesPosition = .topRightCorner
            let loader = AdLoader(adUnitID: unit, rootViewController: nil, adTypes: [.native], options: [video, options])
            self.loader = loader; loader.delegate = self
            // No user/content/location targeting, no custom extras overriding UMP regional consent.
            loader.load(Request())
        }
    }
    func adLoader(_ adLoader: AdLoader, didReceive nativeAd: NativeAd) {
        guard adLoader === loader else { return }
        finish(valid?() == true && AdConsent.shared.canRequestAds ? GoogleChatAdResource(nativeAd) : nil)
    }
    func adLoader(_ adLoader: AdLoader, didFailToReceiveAdWithError error: Error) {
        guard adLoader === loader else { return }
        finish(nil) // Never log SDK errors, response IDs, device identifiers or payloads.
    }
    private func finish(_ resource: (any ChatAdResource)?) {
        let callback = continuation
        continuation = nil; loader?.delegate = nil; loader = nil; valid = nil; busy = false
        callback?.resume(returning: resource)
    }
}
