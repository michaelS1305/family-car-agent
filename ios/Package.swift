// swift-tools-version: 6.0

import PackageDescription

let package = Package(
    name: "FamilyCarAgent",
    platforms: [
        .iOS(.v17),
        .macOS(.v14),
    ],
    products: [
        // An xtool project should contain exactly one library product,
        // representing the main app.
        .library(
            name: "FamilyCarAgent",
            targets: ["FamilyCarAgent"]
        ),
    ],
    dependencies: [
        .package(url: "https://github.com/firebase/firebase-ios-sdk.git", exact: "12.19.3"),
        .package(url: "https://github.com/googleads/swift-package-manager-google-mobile-ads.git", exact: "13.13.0"),
        .package(url: "https://github.com/googleads/swift-package-manager-google-user-messaging-platform.git", exact: "3.1.0"),
    ],
    targets: [
        .target(
            name: "FamilyCarAgent",
            dependencies: [
                .product(name: "FirebaseMessaging", package: "firebase-ios-sdk", condition: .when(platforms: [.iOS])),
                .product(name: "GoogleMobileAds", package: "swift-package-manager-google-mobile-ads", condition: .when(platforms: [.iOS])),
                .product(name: "GoogleUserMessagingPlatform", package: "swift-package-manager-google-user-messaging-platform", condition: .when(platforms: [.iOS]))
            ],
            resources: [
                .copy("PrivacyInfo.xcprivacy"),
                .copy("Resources/EntryAssets"),
                .copy("Resources/AppAssets")
            ]
        ),
        .testTarget(
            name: "ChatNativeAdCardTests",
            dependencies: ["FamilyCarAgent"],
            path: "Tests/ChatNativeAdCardTests"
        ),
    ]
)
