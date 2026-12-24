import AppKit
import Foundation

// Renders AppIcon.iconset PNGs from the shared Karakos vector mark.
// Usage: make-icon <output-iconset-dir>

@main
struct MakeIcon {
    static func main() throws {
        guard CommandLine.arguments.count == 2 else {
            fputs("Usage: make-icon <output-iconset-dir>\n", stderr)
            exit(2)
        }

        let outDir = URL(fileURLWithPath: CommandLine.arguments[1])
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        let specs: [(String, Int)] = [
            ("icon_16x16.png", 16),
            ("icon_16x16@2x.png", 32),
            ("icon_32x32.png", 32),
            ("icon_32x32@2x.png", 64),
            ("icon_128x128.png", 128),
            ("icon_128x128@2x.png", 256),
            ("icon_256x256.png", 256),
            ("icon_256x256@2x.png", 512),
            ("icon_512x512.png", 512),
            ("icon_512x512@2x.png", 1024),
        ]

        for (name, px) in specs {
            let size = NSSize(width: px, height: px)
            let img = NSImage(size: size)
            img.lockFocusFlipped(true)
            guard let ctx = NSGraphicsContext.current?.cgContext else {
                img.unlockFocus()
                fputs("No graphics context for \(name)\n", stderr)
                exit(1)
            }

            let rect = CGRect(x: 0, y: 0, width: CGFloat(px), height: CGFloat(px))
            let inset = CGFloat(px) * 0.08
            let tileRect = rect.insetBy(dx: inset, dy: inset)
            let radius = tileRect.width * 0.22
            let tilePath = CGPath(roundedRect: tileRect, cornerWidth: radius, cornerHeight: radius, transform: nil)

            ctx.saveGState()
            ctx.addPath(tilePath)
            ctx.clip()

            // Background #1D1612
            ctx.setFillColor(BrandMarkDrawing.color(BrandColors.bandGround).cgColor)
            ctx.fill(tileRect)

            // Warm radial glow #E0A35C
            let cs = CGColorSpaceCreateDeviceRGB()
            let colors = [
                BrandMarkDrawing.color(BrandColors.glow, alpha: 0.45).cgColor,
                BrandMarkDrawing.color(BrandColors.glow, alpha: 0.0).cgColor,
            ] as CFArray
            if let grad = CGGradient(colorsSpace: cs, colors: colors, locations: [0.0, 1.0]) {
                let center = CGPoint(x: tileRect.maxX - tileRect.width * 0.15, y: tileRect.minY + tileRect.height * 0.10)
                ctx.drawRadialGradient(
                    grad,
                    startCenter: center,
                    startRadius: 0,
                    endCenter: center,
                    endRadius: tileRect.width * 0.9,
                    options: [.drawsAfterEndLocation]
                )
            }

            // Vector mark with all 6 rays lit
            let markPad = tileRect.width * 0.16
            let markRect = tileRect.insetBy(dx: markPad, dy: markPad)
            BrandMarkDrawing.drawMark(
                in: ctx,
                rect: markRect,
                litRays: 6,
                busyRay: false,
                busyPhase: 0,
                reduceMotion: true,
                bodyColor: BrandMarkDrawing.color(BrandColors.markFill),
                rayOnColor: BrandMarkDrawing.color(BrandColors.rayOn),
                rayOffColor: BrandMarkDrawing.color(BrandColors.rayOff),
                rayBusyStaticColor: BrandMarkDrawing.color(BrandColors.rayBusyStatic)
            )
            ctx.restoreGState()

            img.unlockFocus()

            guard let tiff = img.tiffRepresentation,
                  let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else {
                fputs("Failed to encode \(name)\n", stderr)
                exit(1)
            }
            try png.write(to: outDir.appendingPathComponent(name))
        }
    }
}
