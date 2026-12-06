import SwiftUI
import GoogleMobileAds

struct ChatNativeAdCard: UIViewRepresentable {
    let resource: GoogleChatAdResource
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.layoutDirection) private var direction
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    func makeUIView(context: Context) -> FCANativeAdView { FCANativeAdView() }
    func updateUIView(_ view: FCANativeAdView, context: Context) {
        resource.view = view
        view.overrideUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        view.semanticContentAttribute = direction == .rightToLeft ? .forceRightToLeft : .forceLeftToRight
        view.backgroundColor = UIColor(FCAColors.color(.surface))
        view.layer.borderColor = UIColor(ChatStyle.border).resolvedColor(with: view.traitCollection).cgColor
        view.labels.forEach { $0.textColor = UIColor(ChatStyle.ink) }
        view.cta.backgroundColor = UIColor(ChatStyle.selected)
        view.cta.setTitleColor(UIColor(ChatStyle.ink), for: .normal)
        view.bind(resource.ad)
    }
    func sizeThatFits(_ proposal: ProposedViewSize, uiView: FCANativeAdView, context: Context) -> CGSize? {
        let width = proposal.width ?? 320
        uiView.arrange(width: width, accessibility: dynamicTypeSize.isAccessibilitySize)
        return uiView.systemLayoutSizeFitting(CGSize(width: width, height: UIView.layoutFittingCompressedSize.height),
            withHorizontalFittingPriority: .required, verticalFittingPriority: .fittingSizeLevel)
    }
    static func dismantleUIView(_ view: FCANativeAdView, coordinator: ()) { view.nativeAd = nil; view.mediaView?.mediaContent = nil }
}

@MainActor final class FCANativeAdView: NativeAdView {
    let title = UILabel(), bodyLabel = UILabel(), advertiser = UILabel(), attribution = UILabel()
    let cta = UIButton(type: .system)
    var labels: [UILabel] { [title, bodyLabel, advertiser, attribution] }
    private let media = MediaView()
    private let content = UIStackView()
    private var mediaWidth: NSLayoutConstraint!
    private var mediaHeight: NSLayoutConstraint!
    override init(frame: CGRect) {
        super.init(frame: frame)
        layer.cornerRadius = 18; layer.borderWidth = 1; clipsToBounds = true
        attribution.text = "פרסומת"; attribution.font = .preferredFont(forTextStyle: .caption1)
        title.font = .preferredFont(forTextStyle: .headline)
        bodyLabel.font = .preferredFont(forTextStyle: .subheadline)
        advertiser.font = .preferredFont(forTextStyle: .caption1)
        labels.forEach { $0.numberOfLines = 0; $0.adjustsFontForContentSizeCategory = true; $0.textAlignment = .natural }
        cta.titleLabel?.font = .preferredFont(forTextStyle: .body)
        cta.titleLabel?.adjustsFontForContentSizeCategory = true; cta.titleLabel?.numberOfLines = 0
        cta.layer.cornerRadius = 12
        cta.isUserInteractionEnabled = false // SDK owns clicks; no custom gesture handlers.
        cta.heightAnchor.constraint(greaterThanOrEqualToConstant: 44).isActive = true
        let text = UIStackView(arrangedSubviews: [title, advertiser, bodyLabel, cta])
        text.axis = .vertical; text.spacing = 8
        content.addArrangedSubview(media); content.addArrangedSubview(text)
        content.spacing = 12; content.alignment = .fill
        let header = UIView()
        header.addSubview(attribution); attribution.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            attribution.leftAnchor.constraint(equalTo: header.leftAnchor),
            attribution.rightAnchor.constraint(equalTo: header.rightAnchor, constant: -28),
            attribution.topAnchor.constraint(equalTo: header.topAnchor),
            attribution.bottomAnchor.constraint(equalTo: header.bottomAnchor)
        ])
        let root = UIStackView(arrangedSubviews: [header, content])
        root.axis = .vertical; root.spacing = 12; root.translatesAutoresizingMaskIntoConstraints = false
        addSubview(root)
        NSLayoutConstraint.activate([
            root.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 16),
            root.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -16),
            root.topAnchor.constraint(equalTo: topAnchor, constant: 16),
            root.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -16),
            attribution.heightAnchor.constraint(greaterThanOrEqualToConstant: 24)
        ])
        // Reserve the top-right corner for the official AdChoices overlay.
        media.contentMode = .scaleAspectFit
        mediaWidth = media.widthAnchor.constraint(equalToConstant: 120)
        mediaHeight = media.heightAnchor.constraint(greaterThanOrEqualToConstant: 120)
        mediaHeight.isActive = true
        headlineView = title; bodyView = bodyLabel; advertiserView = advertiser
        callToActionView = cta; mediaView = media
        accessibilityContainerType = .semanticGroup
    }
    required init?(coder: NSCoder) { fatalError("Programmatic native card") }
    func arrange(width: CGFloat, accessibility: Bool) {
        let vertical = width < 360 || accessibility || traitCollection.preferredContentSizeCategory.isAccessibilityCategory
        mediaWidth.isActive = !vertical
        content.axis = vertical ? .vertical : .horizontal
        mediaHeight.constant = vertical ? max(120, min(240, (width - 32) / 1.5)) : 120
    }
    func bind(_ ad: NativeAd?) {
        guard nativeAd !== ad else { return }
        nativeAd = nil
        title.text = ad?.headline; bodyLabel.text = ad?.body; advertiser.text = ad?.advertiser
        bodyLabel.isHidden = ad?.body == nil; advertiser.isHidden = ad?.advertiser == nil
        cta.setTitle(ad?.callToAction, for: .normal); cta.isHidden = ad?.callToAction == nil
        media.mediaContent = ad?.mediaContent
        nativeAd = ad
    }
}
