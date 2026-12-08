import XCTest
import UIKit
import SwiftUI
@testable import FamilyCarAgent

@MainActor
final class ChatNativeAdCardTests: XCTestCase {
    private func advertiserIcon() -> UIImage {
        // Ad creatives supply raster images, not SF Symbols with typographic
        // alignment metadata. Keep this fixture independent of system fonts.
        UIGraphicsImageRenderer(size: CGSize(width: 56, height: 40)).image { context in
            UIColor.systemBlue.setFill()
            context.fill(CGRect(x: 0, y: 0, width: 56, height: 40))
        }
    }

    private func card(longText: Bool = false, icon: Bool = true) -> FCANativeAdView {
        let view = FCANativeAdView()
        view.setTextAssets(headline: "נסיעה טובה", body: longText ? String(repeating: "תיאור ארוך בעברית לשמירה על קריאות. ", count: 12) : "לגלות משהו חדש",
                           advertiserName: "מפרסם", action: "למידע נוסף", iconImage: advertiserIcon(), hasIcon: icon)
        return view
    }

    private func tree(_ view: UIView) -> [UIView] { [view] + view.subviews.flatMap(tree) }

    private struct ConstraintState: Equatable {
        let id: ObjectIdentifier
        let active: Bool
        let constant: CGFloat
        let priority: Float
    }
    private func constraints(_ view: UIView) -> [ConstraintState] {
        tree(view).flatMap(\.constraints).map {
            ConstraintState(id: ObjectIdentifier($0), active: $0.isActive, constant: $0.constant, priority: $0.priority.rawValue)
        }
    }

    @discardableResult private func place(_ view: FCANativeAdView, width: CGFloat) -> CGSize {
        let size = view.fittingSize(width: width)
        view.frame = CGRect(origin: .zero, size: size)
        view.setNeedsLayout(); view.layoutIfNeeded()
        return size
    }

    func testRepeatedMeasurementDoesNotTouchLiveConstraintsOrScheduleLayout() {
        for width in [CGFloat(160), 343, 358, 398] {
            let view = card()
            let expected = place(view, width: width)
            let before = constraints(view)
            let applications = view.layoutApplications
            let passes = view.layoutPasses
            for _ in 0..<300 {
                XCTAssertEqual(view.fittingSize(width: width), expected)
                view.layoutIfNeeded() // No explicit invalidation: measurement must not schedule it.
            }
            XCTAssertEqual(constraints(view), before)
            XCTAssertEqual(view.layoutApplications, applications)
            XCTAssertEqual(view.layoutPasses, passes)
        }
    }

    func testSizingProbesCannotChangeTheCurrentlyDisplayedLayout() {
        let view = card()
        place(view, width: 358)
        let before = constraints(view)
        let applications = view.layoutApplications
        let proposals: [CGFloat?] = [nil, 0, -1, .nan, .infinity, -.infinity, 1, 160, 520, .greatestFiniteMagnitude]
        for width in proposals {
            let size = view.fittingSize(width: width)
            XCTAssertTrue(size.width.isFinite && size.height.isFinite)
            XCTAssertGreaterThanOrEqual(size.width, 136)
            XCTAssertGreaterThan(size.height, 0)
            XCTAssertEqual(view.fittingSize(width: width), size)
        }
        view.layoutIfNeeded()
        XCTAssertEqual(constraints(view), before)
        XCTAssertEqual(view.layoutApplications, applications)
    }

    func testWidthChangesAreStableAndMediaNeverStretches() throws {
        let view = card(longText: true)
        var sizes: [CGFloat: CGSize] = [:]
        for width in [CGFloat(358), 160, 398, 343, 160, 358, 398, 343] {
            let size = place(view, width: width)
            if let previous = sizes[width] { XCTAssertEqual(size, previous) }
            sizes[width] = size
            let media = try XCTUnwrap(view.mediaView)
            XCTAssertEqual(media.bounds.width, media.bounds.height, accuracy: 0.5)
            XCTAssertGreaterThanOrEqual(media.bounds.height, 120)
            XCTAssertLessThanOrEqual(media.bounds.height, 256)
            let count = view.layoutApplications
            let before = constraints(view)
            for _ in 0..<20 { view.setNeedsLayout(); view.layoutIfNeeded() }
            XCTAssertEqual(view.layoutApplications, count)
            XCTAssertEqual(constraints(view), before)
        }
    }

    func testNormalCardMeetsCompactTargetAndLongContentCanGrow() throws {
        let short = card()
        let normalSize = place(short, width: 358)
        XCTAssertGreaterThanOrEqual(normalSize.height, 166)
        XCTAssertLessThanOrEqual(normalSize.height, 190)
        let long = card(longText: true)
        let longSize = place(long, width: 358)
        XCTAssertGreaterThan(longSize.height, normalSize.height)
        let body = try XCTUnwrap(long.bodyView as? UILabel)
        let required = body.sizeThatFits(CGSize(width: body.bounds.width, height: .greatestFiniteMagnitude)).height
        XCTAssertGreaterThanOrEqual(body.bounds.height + 1, required)
    }

    func testIconPresenceAndSDKAssets() throws {
        let view = card()
        place(view, width: 358)
        let icon = try XCTUnwrap(view.iconView)
        let imageView = try XCTUnwrap(icon as? UIImageView)
        let image = try XCTUnwrap(imageView.image)
        XCTAssertFalse(image.isSymbolImage)
        XCTAssertEqual(image.alignmentRectInsets, .zero)
        XCTAssertEqual(imageView.contentMode, .scaleAspectFit)
        XCTAssertFalse(icon.isHidden)
        XCTAssertEqual(icon.bounds.width, 28, accuracy: 0.5)
        XCTAssertEqual(icon.bounds.height, 28, accuracy: 0.5)
        for asset in [view.headlineView, view.bodyView, view.advertiserView, view.callToActionView, view.mediaView] {
            XCTAssertTrue(try XCTUnwrap(asset).isDescendant(of: view))
        }
        XCTAssertFalse(try XCTUnwrap(view.callToActionView).isUserInteractionEnabled)
        // Retain the original symbol case as an explicit diagnosis: Auto Layout
        // constrains its alignment rectangle, which need not equal its bounds.
        let symbolCard = FCANativeAdView()
        let symbol = try XCTUnwrap(UIImage(systemName: "car"))
        symbolCard.setTextAssets(headline: "נסיעה טובה", body: "לגלות משהו חדש", advertiserName: "מפרסם",
                                 action: "למידע נוסף", iconImage: symbol, hasIcon: true)
        place(symbolCard, width: 358)
        let symbolView = try XCTUnwrap(symbolCard.iconView)
        let alignment = symbolView.alignmentRect(forFrame: symbolView.frame)
        XCTAssertEqual(alignment.width, 28, accuracy: 0.5)
        XCTAssertEqual(alignment.height, 28, accuracy: 0.5)
        XCTAssertEqual(symbolView.bounds.height - alignment.height,
                       symbolView.alignmentRectInsets.top + symbolView.alignmentRectInsets.bottom, accuracy: 0.5)
        let diagnostic = XCTAttachment(string: "SF Symbol bounds=\(symbolView.bounds) alignment=\(alignment) insets=\(symbolView.alignmentRectInsets); raster bounds=\(icon.bounds) insets=\(icon.alignmentRectInsets)")
        diagnostic.lifetime = .keepAlways
        add(diagnostic)
        view.setTextAssets(headline: "נסיעה טובה", body: nil, advertiserName: nil, action: "למידע נוסף", iconImage: nil, hasIcon: false)
        place(view, width: 358)
        XCTAssertTrue(icon.isHidden)
        XCTAssertTrue(try XCTUnwrap(view.bodyView).isHidden)
        XCTAssertTrue(try XCTUnwrap(view.advertiserView).isHidden)
    }

    func testDynamicTypeAndDirectionInsideRealUIKitHierarchy() throws {
        let parent = UIViewController()
        let child = UIViewController()
        parent.addChild(child); parent.view.addSubview(child.view); child.didMove(toParent: parent)
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window.rootViewController = parent; window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        let view = card(longText: true)
        child.view.addSubview(view)
        var results: [UIContentSizeCategory: CGSize] = [:]
        for category in [UIContentSizeCategory.large, .accessibilityExtraExtraExtraLarge, .large] {
            child.traitOverrides.preferredContentSizeCategory = category
            child.updateTraitsIfNeeded()
            XCTAssertTrue(view.window === window)
            XCTAssertEqual(view.traitCollection.preferredContentSizeCategory, category)
            for direction in [UISemanticContentAttribute.forceRightToLeft, .forceLeftToRight] {
                view.semanticContentAttribute = direction
                XCTAssertEqual(view.effectiveUserInterfaceLayoutDirection,
                               direction == .forceRightToLeft ? .rightToLeft : .leftToRight)
                let size = place(view, width: 358)
                if let previous = results[category] { XCTAssertEqual(size, previous) }
                results[category] = size
                let media = try XCTUnwrap(view.mediaView)
                let headline = try XCTUnwrap(view.headlineView)
                if category.isAccessibilityCategory {
                    XCTAssertGreaterThanOrEqual(headline.convert(headline.bounds, to: view).minY, media.convert(media.bounds, to: view).maxY)
                }
                let before = constraints(view)
                for _ in 0..<50 { XCTAssertEqual(view.fittingSize(width: 358), size) }
                XCTAssertEqual(constraints(view), before)
            }
        }
        XCTAssertGreaterThan(try XCTUnwrap(results[.accessibilityExtraExtraExtraLarge]).height,
                             try XCTUnwrap(results[.large]).height)
    }

    private struct Harness: UIViewRepresentable {
        let card: FCANativeAdView
        func makeUIView(context: Context) -> FCANativeAdView { card }
        func updateUIView(_ uiView: FCANativeAdView, context: Context) {}
        func sizeThatFits(_ proposal: ProposedViewSize, uiView: FCANativeAdView, context: Context) -> CGSize? {
            uiView.fittingSize(width: proposal.width)
        }
    }

    func testFixedMediaAtTwoAndThreeTimesScaleInBothAppearances() throws {
        let parent = UIViewController()
        let child = UIViewController()
        parent.addChild(child); parent.view.addSubview(child.view); child.didMove(toParent: parent)
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window.rootViewController = parent; window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        let view = card()
        child.view.addSubview(view)
        for scale in [CGFloat(2), 3] {
            for appearance in [UIUserInterfaceStyle.light, .dark] {
                child.traitOverrides.displayScale = scale
                child.traitOverrides.userInterfaceStyle = appearance
                child.traitOverrides.preferredContentSizeCategory = .large
                child.updateTraitsIfNeeded()
                XCTAssertTrue(view.window === window)
                XCTAssertEqual(view.traitCollection.displayScale, scale)
                XCTAssertEqual(view.traitCollection.userInterfaceStyle, appearance)
                XCTAssertEqual(view.traitCollection.preferredContentSizeCategory, .large)
                place(view, width: 358)
                let media = try XCTUnwrap(view.mediaView)
                XCTAssertEqual(media.bounds.width, scale == 2 ? 128 : 120, accuracy: 0.5)
                XCTAssertEqual(media.bounds.height, scale == 2 ? 128 : 120, accuracy: 0.5)
                XCTAssertGreaterThanOrEqual(view.bounds.height, 166)
                XCTAssertLessThanOrEqual(view.bounds.height, 190)
            }
        }
    }

    func testSwiftUIHostingRemainsResponsiveAcrossRepeatedLayout() async {
        let view = card()
        let host = UIHostingController(rootView: ScrollView { Harness(card: view).frame(maxWidth: 520) })
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window.rootViewController = host; window.makeKeyAndVisible()
        defer { window.isHidden = true; window.rootViewController = nil }
        host.view.layoutIfNeeded()
        for _ in 0..<10 {
            // A main-queue heartbeat, rather than a sleep, exercises actual run-loop delivery.
            await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
                DispatchQueue.main.async { continuation.resume() }
            }
            host.view.layoutIfNeeded()
        }
        let count = view.layoutApplications
        let before = constraints(view)
        for _ in 0..<100 { _ = view.fittingSize(width: view.bounds.width); host.view.layoutIfNeeded() }
        XCTAssertEqual(view.layoutApplications, count)
        XCTAssertEqual(constraints(view), before)
        XCTAssertGreaterThan(view.bounds.height, 0)
    }
}
