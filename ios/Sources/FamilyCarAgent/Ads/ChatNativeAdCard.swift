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
    private let icon = UIImageView()
    private let content = UIStackView()
    private let textColumn = UIStackView()
    private var mediaWidth: NSLayoutConstraint!
    private var mediaHeight: NSLayoutConstraint!
    private var verticalTextWidth: NSLayoutConstraint!
#if DEBUG && !FCA_PRODUCTION
    private var lastLayoutDiagnostic: String?
#endif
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
        icon.contentMode = .scaleAspectFit
        icon.isHidden = true
        let iconWidth = icon.widthAnchor.constraint(equalToConstant: 28)
        // Allow UIStackView to collapse the hidden arranged subview to zero width.
        iconWidth.priority = .defaultHigh
        NSLayoutConstraint.activate([iconWidth, icon.heightAnchor.constraint(equalToConstant: 28)])
        let identityText = UIStackView(arrangedSubviews: [title, advertiser])
        identityText.axis = .vertical; identityText.spacing = 6
        let identity = UIStackView(arrangedSubviews: [icon, identityText])
        identity.axis = .horizontal; identity.alignment = .top; identity.spacing = 6
        [identity, bodyLabel, cta].forEach { textColumn.addArrangedSubview($0) }
        textColumn.axis = .vertical; textColumn.spacing = 6
        content.addArrangedSubview(media); content.addArrangedSubview(textColumn)
        content.spacing = 8; content.alignment = .top
        verticalTextWidth = textColumn.widthAnchor.constraint(equalToConstant: 0)
        let header = UIView()
        header.addSubview(attribution); attribution.translatesAutoresizingMaskIntoConstraints = false
        NSLayoutConstraint.activate([
            attribution.leftAnchor.constraint(equalTo: header.leftAnchor),
            attribution.rightAnchor.constraint(equalTo: header.rightAnchor, constant: -28),
            attribution.topAnchor.constraint(equalTo: header.topAnchor),
            attribution.bottomAnchor.constraint(equalTo: header.bottomAnchor)
        ])
        let root = UIStackView(arrangedSubviews: [header, content])
        root.axis = .vertical; root.spacing = 6; root.translatesAutoresizingMaskIntoConstraints = false
        addSubview(root)
        NSLayoutConstraint.activate([
            root.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 8),
            root.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -8),
            root.topAnchor.constraint(equalTo: topAnchor, constant: 8),
            root.bottomAnchor.constraint(equalTo: bottomAnchor, constant: -8),
            attribution.heightAnchor.constraint(greaterThanOrEqualToConstant: 24)
        ])
        // Reserve the top-right corner for the official AdChoices overlay.
        media.contentMode = .scaleAspectFit
        mediaWidth = media.widthAnchor.constraint(equalToConstant: 120)
        mediaHeight = media.heightAnchor.constraint(equalToConstant: 120)
        NSLayoutConstraint.activate([mediaWidth, mediaHeight])
        headlineView = title; bodyView = bodyLabel; advertiserView = advertiser
        callToActionView = cta; mediaView = media
        iconView = icon
        accessibilityContainerType = .semanticGroup
    }
    required init?(coder: NSCoder) { fatalError("Programmatic native card") }
    func arrange(width: CGFloat, accessibility: Bool) {
        // Fixed media geometry prevents SDK intrinsic size or a tall text column
        // from stretching the media. Never impose a fixed height on the card.
        let minimumMediaSide = max(120, 256 / max(1, traitCollection.displayScale))
        mediaWidth.constant = minimumMediaSide
        mediaHeight.constant = minimumMediaSide
        let innerWidth = max(0, width - 16)
        let availableTextWidth = innerWidth - minimumMediaSide - 8
        // Six scaled headline ems, plus the supplied icon: a readability floor,
        // rather than a device-width breakpoint. Full text remains multiline.
        let readableWidth = title.font.pointSize * 6 + (icon.isHidden ? 0 : 34)
        verticalTextWidth.isActive = false
        let accessibilityText = accessibility || traitCollection.preferredContentSizeCategory.isAccessibilityCategory
        let needsAccessibleWidth = accessibilityText && availableTextWidth > 0 &&
            measuredTextHeight(width: availableTextWidth) > measuredTextHeight(width: innerWidth) * 1.5
        let vertical = availableTextWidth < readableWidth || needsAccessibleWidth
        content.axis = vertical ? .vertical : .horizontal
        content.alignment = vertical ? .leading : .top
        verticalTextWidth.constant = innerWidth
        verticalTextWidth.isActive = vertical
    }
    private func measuredTextHeight(width: CGFloat) -> CGFloat {
        textColumn.systemLayoutSizeFitting(CGSize(width: max(1, width), height: 0),
            withHorizontalFittingPriority: .required, verticalFittingPriority: .fittingSizeLevel).height
    }
#if DEBUG && !FCA_PRODUCTION
    override func layoutSubviews() {
        super.layoutSubviews()
        guard bounds.width > 0, bounds.height > 0 else { return }
        let mode = content.axis == .horizontal ? "horizontal" : "vertical"
        let diagnostic = String(format: "FCA_ADS_LAYOUT mode=%@ card=%.1fx%.1f media=%.1fx%.1f text=%.1fx%.1f",
            mode, bounds.width, bounds.height, media.bounds.width, media.bounds.height,
            textColumn.bounds.width, textColumn.bounds.height)
        guard diagnostic != lastLayoutDiagnostic else { return }
        lastLayoutDiagnostic = diagnostic
        print(diagnostic) // Dimensions only; no ad assets, identifiers or user data.
    }
#endif
    func bind(_ ad: NativeAd?) {
        guard nativeAd !== ad else { return }
        nativeAd = nil
        icon.image = ad?.icon?.image
        icon.isHidden = ad?.icon == nil
        title.text = ad?.headline; bodyLabel.text = ad?.body; advertiser.text = ad?.advertiser
        bodyLabel.isHidden = ad?.body == nil; advertiser.isHidden = ad?.advertiser == nil
        cta.setTitle(ad?.callToAction, for: .normal); cta.isHidden = ad?.callToAction == nil
        media.mediaContent = ad?.mediaContent
        nativeAd = ad
    }
}
