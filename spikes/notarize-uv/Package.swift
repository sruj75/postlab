// swift-tools-version: 6.0
// T1 spike (throwaway): does a notarized app that downloads Python + MLX at runtime work on a fresh Mac?
import PackageDescription

let package = Package(
    name: "PostLabSpike",
    platforms: [.macOS(.v14)],
    targets: [.executableTarget(name: "PostLabSpike")]
)
