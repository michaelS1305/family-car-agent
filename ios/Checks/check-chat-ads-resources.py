"""Static integration guards; not a replacement for Xcode, device or UMP testing."""
from pathlib import Path
import plistlib
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "Sources/FamilyCarAgent"


class ChatAdsIntegration(unittest.TestCase):
    def test_privacy_controls_precede_sdk_initialization(self):
        source = (SOURCES / "Ads/AdConsent.swift").read_text(encoding="utf-8")
        for control in ("coarseLocationCollectionEnabled = false", "setPublisherFirstPartyIDEnabled(false)",
                        "publisherPrivacyPersonalizationState = .disabled", "GADMaxAdContentRating.teen"):
            self.assertIn(control, source)
        load = source.split("func load(unit:", 1)[1]
        self.assertLess(load.index("AdConsent.configurePrivacy()"), load.index("MobileAds.shared.start"))
        self.assertIn("video.shouldStartMuted = true", source)
        self.assertIn("ConsentInformation.shared.canRequestAds", source)
        self.assertIn("requestConsentInfoUpdate", source)
        self.assertIn("ConsentForm.presentPrivacyOptionsForm", source)
        self.assertNotIn("ATTrackingManager", source)
        self.assertNotIn("ASIdentifierManager", source)
        self.assertNotIn("tagForUnderAge", source)
        self.assertNotIn("tagForChild", source)

    def test_card_after_proposals_and_no_visual_placeholder(self):
        source = (SOURCES / "Chat/ChatScreen.swift").read_text(encoding="utf-8")
        self.assertLess(source.index("proposalCard(proposal)"), source.index("ChatNativeAdCard(resource:"))
        self.assertIn("visible.anchor == message.requestID", source)
        self.assertNotIn("Color.clear.frame(height: 0)", source)
        card = (SOURCES / "Ads/ChatNativeAdCard.swift").read_text(encoding="utf-8")
        for term in ("NativeAdView", "MediaView()", "פרסומת", "isAccessibilityCategory",
                     "adjustsFontForContentSizeCategory", "forceRightToLeft", "FCAColors.color(.surface)",
                     "greaterThanOrEqualToConstant: 120", "cta.isUserInteractionEnabled = false"):
            self.assertIn(term, card)
        self.assertNotIn("onTapGesture", card)
        self.assertNotIn("UITapGestureRecognizer", card)

    def test_lifecycle_and_commercial_guard(self):
        core = (SOURCES / "Ads/ChatAdsCore.swift").read_text(encoding="utf-8")
        self.assertIn("ADS_COMMERCIAL_ENABLED = false", core)
        self.assertIn("#if DEBUG && !FCA_PRODUCTION", core)
        self.assertNotIn("UserDefaults", core)
        shell = (SOURCES / "AuthenticatedAppShell.swift").read_text(encoding="utf-8")
        for term in ("adScenePhase == .active", "navigation.isRoot", "chat.mode == .chat",
                     "ads.consentChanged()", ".onChange(of: entry.chatIdentity)", ".onDisappear { ads.leave()"):
            self.assertIn(term, shell)
        self.assertIn("await AdConsent.shared.launch()", (SOURCES / "FamilyCarAgentApp.swift").read_text())
        info = plistlib.loads((ROOT / "Config/Info.Dev.plist").read_bytes())
        self.assertEqual(info["GADApplicationIdentifier"], "ca-app-pub-3940256099942544~1458002511")
        self.assertNotIn("NSUserTrackingUsageDescription", info)
        self.assertIn({"SKAdNetworkIdentifier": "cstr6suwn9.skadnetwork"}, info["SKAdNetworkItems"])
        privacy = plistlib.loads((SOURCES / "PrivacyInfo.xcprivacy").read_bytes())
        self.assertEqual(privacy["NSPrivacyAccessedAPITypes"], [{
            "NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategorySystemBootTime",
            "NSPrivacyAccessedAPITypeReasons": ["35F9.1", "8FFB.1"]}])


if __name__ == "__main__":
    unittest.main()
