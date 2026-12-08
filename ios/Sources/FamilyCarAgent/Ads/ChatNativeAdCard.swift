import SwiftUI
import GoogleMobileAds
#if DEBUG && !FCA_PRODUCTION
import OSLog
#endif

struct ChatNativeAdCard: UIViewRepresentable {
    let resource: GoogleChatAdResource
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.layoutDirection) private var direction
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
        uiView.fittingSize(width: proposal.width)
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
    private var assetsRevision = 0
    private struct MeasurementKey: Equatable {
        let width: CGFloat
        let scale: CGFloat
        let category: UIContentSizeCategory
        let revision: Int
    }
    private struct Plan: Equatable {
        let width: CGFloat
        let height: CGFloat
        let mediaSide: CGFloat
        let vertical: Bool
    }
    private var measuredKey: MeasurementKey?
    private var measuredPlan: Plan?
    private var appliedPlan: Plan?
    private var appliedFontCategory: UIContentSizeCategory?
    // Internal counters let UIKit tests verify that measuring never mutates live layout.
    private(set) var layoutApplications = 0
    private(set) var layoutPasses = 0
#if DEBUG && !FCA_PRODUCTION
    private static let layoutLogger = Logger(subsystem: "com.familycaragent.app", category: "NativeAdLayout")
    private var lastLayoutDiagnostic: String?
    private var lastDiagnosticTime: TimeInterval = -.infinity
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
        // Beat intrinsic-content compression (750), but let the required hidden
        // UIStackView constraint collapse an absent icon without a conflict.
        iconWidth.priority = UILayoutPriority(999)
        NSLayoutConstraint.activate([iconWidth, icon.heightAnchor.constraint(equalToConstant: 28)])
        Self.populate(textColumn, icon: icon, title: title, advertiser: advertiser, body: bodyLabel, cta: cta)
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
    private static func populate(_ column: UIStackView, icon: UIImageView, title: UILabel,
                                 advertiser: UILabel, body: UILabel, cta: UIButton) {
        let identityText = UIStackView(arrangedSubviews: [title, advertiser])
        identityText.axis = .vertical; identityText.spacing = 6
        let identity = UIStackView(arrangedSubviews: [icon, identityText])
        identity.axis = .horizontal; identity.alignment = .top; identity.spacing = 6
        [identity, body, cta].forEach { column.addArrangedSubview($0) }
        column.axis = .vertical; column.spacing = 6
    }
    // This tree has no superview, SDK views or connection to the live constraint engine.
    private func measurementColumn() -> UIStackView {
        func copy(_ source: UILabel, style: UIFont.TextStyle) -> UILabel {
            let label = UILabel()
            label.text = source.text; label.isHidden = source.isHidden
            label.font = .preferredFont(forTextStyle: style, compatibleWith: traitCollection)
            label.numberOfLines = 0; label.textAlignment = .natural
            return label
        }
        let image = UIImageView()
        image.isHidden = icon.isHidden
        let width = image.widthAnchor.constraint(equalToConstant: 28)
        width.priority = UILayoutPriority(999)
        NSLayoutConstraint.activate([width, image.heightAnchor.constraint(equalToConstant: 28)])
        let button = UIButton(type: .system)
        button.setTitle(cta.title(for: .normal), for: .normal); button.isHidden = cta.isHidden
        button.titleLabel?.font = .preferredFont(forTextStyle: .body, compatibleWith: traitCollection)
        button.titleLabel?.numberOfLines = 0
        button.heightAnchor.constraint(greaterThanOrEqualToConstant: 44).isActive = true
        let column = UIStackView()
        Self.populate(column, icon: image, title: copy(title, style: .headline),
                      advertiser: copy(advertiser, style: .caption1), body: copy(bodyLabel, style: .subheadline), cta: button)
        return column
    }
    private func plan(width proposedWidth: CGFloat?) -> Plan {
        let rawScale = traitCollection.displayScale
        let scale = rawScale.isFinite && rawScale > 0 ? rawScale : 2
        let side = max(120, 256 / scale)
        // SwiftUI may probe zero, infinity or an unspecified width. Never send
        // those values into Auto Layout or mutate the last actual layout for a probe.
        let candidate = proposedWidth.flatMap { $0.isFinite && $0 > 0 ? $0 : nil } ?? 320
        let width = max(side + 16, min(candidate, 520))
        let key = MeasurementKey(width: width, scale: scale,
                                 category: traitCollection.preferredContentSizeCategory, revision: assetsRevision)
        if measuredKey == key, let measuredPlan { return measuredPlan }
        let detached = measurementColumn()
        func height(_ width: CGFloat) -> CGFloat {
            ceil(detached.systemLayoutSizeFitting(CGSize(width: width, height: 0),
                withHorizontalFittingPriority: .required, verticalFittingPriority: .fittingSizeLevel).height * scale) / scale
        }
        let innerWidth = width - 16
        let available = innerWidth - side - 8
        let font = UIFont.preferredFont(forTextStyle: .headline, compatibleWith: traitCollection)
        let readable = font.pointSize * 6 + (icon.isHidden ? 0 : 34)
        var vertical = available < readable
        let fullHeight = height(innerWidth)
        let narrowHeight = vertical ? fullHeight : height(available)
        if traitCollection.preferredContentSizeCategory.isAccessibilityCategory && narrowHeight > fullHeight * 1.5 {
            vertical = true
        }
        let badge = UILabel()
        badge.text = attribution.text; badge.numberOfLines = 0
        badge.font = .preferredFont(forTextStyle: .caption1, compatibleWith: traitCollection)
        let badgeHeight = max(24, ceil(badge.sizeThatFits(CGSize(width: innerWidth - 28, height: .greatestFiniteMagnitude)).height))
        let contentHeight = vertical ? side + 8 + fullHeight : max(side, narrowHeight)
        let result = Plan(width: width, height: 16 + badgeHeight + 6 + contentHeight, mediaSide: side, vertical: vertical)
        measuredKey = key; measuredPlan = result
        return result
    }
    func fittingSize(width: CGFloat?) -> CGSize {
        let result = plan(width: width)
        return CGSize(width: result.width, height: result.height)
    }
    private func apply(_ next: Plan) {
        guard appliedPlan != next else { return }
        if mediaWidth.constant != next.mediaSide { mediaWidth.constant = next.mediaSide }
        if mediaHeight.constant != next.mediaSide { mediaHeight.constant = next.mediaSide }
        let axis: NSLayoutConstraint.Axis = next.vertical ? .vertical : .horizontal
        let alignment: UIStackView.Alignment = next.vertical ? .leading : .top
        if content.axis != axis { content.axis = axis }
        if content.alignment != alignment { content.alignment = alignment }
        if verticalTextWidth.constant != next.width - 16 { verticalTextWidth.constant = next.width - 16 }
        if verticalTextWidth.isActive != next.vertical { verticalTextWidth.isActive = next.vertical }
        appliedPlan = next; layoutApplications += 1
    }
    override func layoutSubviews() {
        // Apply only the actual bounds, before UIKit solves this subtree. Sizing
        // probes never toggle live constraints, axis, frames or layout invalidation.
        let category = traitCollection.preferredContentSizeCategory
        if appliedFontCategory != category {
            title.font = .preferredFont(forTextStyle: .headline, compatibleWith: traitCollection)
            bodyLabel.font = .preferredFont(forTextStyle: .subheadline, compatibleWith: traitCollection)
            advertiser.font = .preferredFont(forTextStyle: .caption1, compatibleWith: traitCollection)
            attribution.font = .preferredFont(forTextStyle: .caption1, compatibleWith: traitCollection)
            cta.titleLabel?.font = .preferredFont(forTextStyle: .body, compatibleWith: traitCollection)
            appliedFontCategory = category
        }
        if bounds.width.isFinite && bounds.width >= 136 { apply(plan(width: bounds.width)) }
        super.layoutSubviews()
        layoutPasses += 1
#if DEBUG && !FCA_PRODUCTION
        guard bounds.width > 0, bounds.height > 0 else { return }
        let now = ProcessInfo.processInfo.systemUptime
        guard now - lastDiagnosticTime >= 1 else { return }
        let mode = content.axis == .horizontal ? "horizontal" : "vertical"
        let diagnostic = String(format: "FCA_ADS_LAYOUT mode=%@ card=%.1fx%.1f media=%.1fx%.1f text=%.1fx%.1f",
            mode, bounds.width, bounds.height, media.bounds.width, media.bounds.height,
            textColumn.bounds.width, textColumn.bounds.height)
        guard diagnostic != lastLayoutDiagnostic else { return }
        lastLayoutDiagnostic = diagnostic
        lastDiagnosticTime = now
        Self.layoutLogger.debug("\(diagnostic, privacy: .public)")
#endif
    }
    func bind(_ ad: NativeAd?) {
        guard nativeAd !== ad else { return }
        nativeAd = nil
        setTextAssets(headline: ad?.headline, body: ad?.body, advertiserName: ad?.advertiser,
                      action: ad?.callToAction, iconImage: ad?.icon?.image, hasIcon: ad?.icon != nil)
        media.mediaContent = ad?.mediaContent
        nativeAd = ad
    }
    // Also used with synthetic assets by UIKit tests; no SDK initialization/ad requests.
    func setTextAssets(headline: String?, body: String?, advertiserName: String?, action: String?,
                       iconImage: UIImage?, hasIcon: Bool) {
        icon.image = iconImage; icon.isHidden = !hasIcon
        title.text = headline; bodyLabel.text = body; advertiser.text = advertiserName
        bodyLabel.isHidden = body == nil; advertiser.isHidden = advertiserName == nil
        cta.setTitle(action, for: .normal); cta.isHidden = action == nil
        assetsRevision += 1
        measuredKey = nil
        invalidateIntrinsicContentSize()
        setNeedsLayout()
    }
}
