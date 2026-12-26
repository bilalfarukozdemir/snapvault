// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "SnapvaultCore",
    platforms: [.iOS(.v15), .macOS(.v12)],
    products: [.library(name: "SnapvaultCore", targets: ["SnapvaultCore"])],
    dependencies: [
        .package(url: "https://github.com/apple/swift-crypto.git", exact: "3.12.5")
    ],
    targets: [
        .target(
            name: "SnapvaultCore",
            dependencies: [.product(name: "Crypto", package: "swift-crypto")]
        ),
        .testTarget(name: "SnapvaultCoreTests", dependencies: ["SnapvaultCore"])
    ]
)
