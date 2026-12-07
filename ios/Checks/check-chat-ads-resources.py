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
                     "equalToConstant: 120", "cta.isUserInteractionEnabled = false"):
            self.assertIn(term, card)
        self.assertNotIn("onTapGesture", card)
        self.assertNotIn("UITapGestureRecognizer", card)

    def test_compact_card_preserves_video_accessibility_and_sdk_controls(self):
        card = (SOURCES / "Ads/ChatNativeAdCard.swift").read_text(encoding="utf-8")
        for term in ("media.widthAnchor.constraint(equalToConstant: 120)",
                     "media.heightAnchor.constraint(equalToConstant: 120)",
                     "max(120, 256 / max(1, traitCollection.displayScale))",
                     "mediaHeight.constant = minimumMediaSide", "mediaWidth.constant = minimumMediaSide", "media.contentMode = .scaleAspectFit",
                     "cta.heightAnchor.constraint(greaterThanOrEqualToConstant: 44)",
                     "attribution.heightAnchor.constraint(greaterThanOrEqualToConstant: 24)",
                     "header.rightAnchor, constant: -28", "$0.numberOfLines = 0",
                     "cta.titleLabel?.numberOfLines = 0", ".preferredFont(forTextStyle:",
                     "availableTextWidth < readableWidth || needsAccessibleWidth"):
            self.assertIn(term, card)
        self.assertNotIn("min(240", card)
        self.assertNotIn("clipsToBounds = false", card)
        self.assertNotIn("minimumScaleFactor", card)
        self.assertNotIn("adChoicesView =", card)  # Retain the official SDK overlay.
        screen = (SOURCES / "Chat/ChatScreen.swift").read_text(encoding="utf-8")
        self.assertIn(".frame(maxWidth: 520).frame(maxWidth: .infinity)", screen)

    def test_horizontal_layout_and_dimension_only_debug_diagnostics(self):
        card = (SOURCES / "Ads/ChatNativeAdCard.swift").read_text(encoding="utf-8")
        for term in ("NSLayoutConstraint.activate([mediaWidth, mediaHeight])",
                     "content.alignment = vertical ? .leading : .top",
                     "verticalTextWidth.isActive = vertical", "measuredTextHeight(width:",
                     "title.font.pointSize * 6", "width - 16"):
            self.assertIn(term, card)
        self.assertNotIn("width < 360", card)
        self.assertNotIn("mediaWidth.isActive = !vertical", card)
        self.assertNotIn("content.alignment = .fill", card)
        diagnostics = card.split("override func layoutSubviews()", 1)[1].split("#endif", 1)[0]
        self.assertIn("#if DEBUG && !FCA_PRODUCTION\n    override func layoutSubviews()", card)
        self.assertIn("diagnostic != lastLayoutDiagnostic", diagnostics)
        for field in ("card=", "media=", "text=", "mode="):
            self.assertIn(field, diagnostics)
        for sensitive in ("requestID", "ad?.", ".text", "unitID"):
            self.assertNotIn(sensitive, diagnostics)

    def test_supplied_icon_is_registered_and_collapses_when_absent(self):
        card = (SOURCES / "Ads/ChatNativeAdCard.swift").read_text(encoding="utf-8")
        for term in ("icon.contentMode = .scaleAspectFit", "iconView = icon",
                     "icon.widthAnchor.constraint(equalToConstant: 28)",
                     "icon.heightAnchor.constraint(equalToConstant: 28)",
                     "iconWidth.priority = .defaultHigh",
                     "UIStackView(arrangedSubviews: [icon, identityText])",
                     "UIStackView(arrangedSubviews: [title, advertiser])",
                     "identity.axis = .horizontal", "identity.alignment = .top"):
            self.assertIn(term, card)
        bind = card.split("func bind(_ ad: NativeAd?)", 1)[1]
        self.assertIn("icon.image = ad?.icon?.image", bind)
        self.assertIn("icon.isHidden = ad?.icon == nil", bind)
        self.assertLess(bind.index("icon.image ="), bind.index("nativeAd = ad"))
        self.assertNotIn("icon.tintColor", card)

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
