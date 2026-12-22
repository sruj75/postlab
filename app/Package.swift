// swift-tools-version: 6.0
// PostLab macOS app. `PostLabCore` holds logic (unit-tested); `PostLab` is the SwiftUI shell.
import PackageDescription

let package = Package(
    name: "PostLab",
    platforms: [.macOS(.v15)],
    targets: [
        .target(name: "PostLabCore"),
        .executableTarget(name: "PostLab", dependencies: ["PostLabCore"]),
        .testTarget(name: "PostLabTests", dependencies: ["PostLabCore"], exclude: ["Fixtures"]),
    ]
)
