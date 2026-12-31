// Draws the moving menu bar icons (desktop/src-tauri/src/icon.rs) from icons/tray.svg into icons/tray/. From the repository:
//     swift scripts/tray-icons.swift
// Each is one colour with transparency, which macOS turns light or dark. 2 px is 1 pt.
import AppKit

let icons = URL(fileURLWithPath: "desktop/src-tauri/icons")
let mark = try! String(contentsOf: icons.appendingPathComponent("tray.svg"), encoding: .utf8)
/// The mark's four paths, in the file's order.
let (p, l, top, bottom) = (0, 1, 2, 3)

/// `lit` is how strong each path is; `sign` is drawn over them, at full strength.
func draw(_ name: String, lit: [Double], sign: String = "") {
    let parts = mark.components(separatedBy: "<path ")
    precondition(parts.count == 5, "tray.svg has changed: it should have four paths")
    var svg = parts[0]
    for (strength, part) in zip(lit, parts.dropFirst()) { svg += "<path opacity=\"\(strength)\" \(part)" }
    svg = svg.replacingOccurrences(of: "</svg>", with: sign + "</svg>")
    let image = NSImage(data: Data(svg.utf8))!
    let bitmap = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: 30, pixelsHigh: 44, bitsPerSample: 8, samplesPerPixel: 4,
        hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
    image.draw(in: NSRect(x: 0, y: 0, width: 30, height: 44))
    NSGraphicsContext.current!.flushGraphics()
    let file = icons.appendingPathComponent("tray/\(name).png")
    try! bitmap.representation(using: .png, properties: [:])!.write(to: file)
}

try! FileManager.default.createDirectory(at: icons.appendingPathComponent("tray"), withIntermediateDirectories: true)

for (index, corner) in [p, top, bottom, l].enumerated() {
    var lit = [0.3, 0.3, 0.3, 0.3]
    lit[corner] = 1
    draw("training-\(index + 1)", lit: lit)
}

let grey = [0.45, 0.45, 0.45, 0.45]
draw("away", lit: grey)
draw("error", lit: grey, sign: "<path d=\"M14 11.5h3.4v13.5H14zM14 28.5h3.4v3.6H14z\"/>")
