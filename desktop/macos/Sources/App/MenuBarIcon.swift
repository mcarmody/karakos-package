import AppKit

enum MenuBarIcon {
    /// Renders the menu bar icon for the given state.
    /// Template image for normal states; non-template when a red alert badge is shown.
    static func image(for state: MenuBarState) -> NSImage {
        let iconH = CGFloat(Layout.menuBarIconHeight)
        let markH: CGFloat = 15
        let markW = markH * CGFloat(MarkGeometry.viewBoxWidth / MarkGeometry.viewBoxHeight)
        let badged = state.showsBadge || state.showsQuestion
        let padRight: CGFloat = badged ? 5 : 1
        let size = NSSize(width: ceil(markW + padRight + 1), height: iconH)

        let img = NSImage(size: size, flipped: true) { rect in
            guard let ctx = NSGraphicsContext.current?.cgContext else { return false }

            let alpha: CGFloat = state.isDimmed ? 0.55 : 1.0
            let strokeColor = badged ? NSColor.labelColor.withAlphaComponent(alpha) : NSColor.black.withAlphaComponent(alpha)
            let markRect = CGRect(x: 0.5, y: (rect.height - markH) / 2.0, width: markW, height: markH)

            drawTrayMark(in: ctx, rect: markRect, color: strokeColor, showLongRays: state.showsRays)

            if badged {
                let d = CGFloat(Layout.menuBarBadgeSize)
                let badgeRect = CGRect(x: rect.width - d, y: 0.5, width: d, height: d)
                let fill = state.showsQuestion ? BrandColors.glow : BrandColors.badgeRed
                ctx.setFillColor(BrandMarkDrawing.color(fill).cgColor)
                ctx.fillEllipse(in: badgeRect)

                let bang = (state.showsQuestion ? "?" : "!") as NSString
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: NSFont.systemFont(ofSize: 8.5, weight: .bold),
                    .foregroundColor: state.showsQuestion ? BrandMarkDrawing.color(BrandColors.askText) : NSColor.white,
                ]
                let textSize = bang.size(withAttributes: attrs)
                bang.draw(
                    at: NSPoint(
                        x: badgeRect.midX - textSize.width / 2.0,
                        y: badgeRect.midY - textSize.height / 2.0 - 0.3
                    ),
                    withAttributes: attrs
                )
            }
            return true
        }
        img.isTemplate = !badged
        return img
    }

    private static func drawTrayMark(in ctx: CGContext, rect: CGRect, color: NSColor, showLongRays: Bool) {
        ctx.saveGState()
        let scale = min(rect.width / MarkGeometry.viewBoxWidth, rect.height / MarkGeometry.viewBoxHeight)
        let drawnW = MarkGeometry.viewBoxWidth * scale
        let drawnH = MarkGeometry.viewBoxHeight * scale
        let ox = rect.origin.x + (rect.width - drawnW) / 2.0 - MarkGeometry.viewBoxX * scale
        let oy = rect.origin.y + (rect.height - drawnH) / 2.0 - MarkGeometry.viewBoxY * scale
        ctx.translateBy(x: ox, y: oy)
        ctx.scaleBy(x: scale, y: scale)

        let flip = CGAffineTransform(translationX: MarkGeometry.flipWidth, y: 0).scaledBy(x: -1, y: 1)
        ctx.setFillColor(color.cgColor)

        let brace = BrandMarkDrawing.makeBracePath()
        ctx.addPath(brace)
        ctx.fillPath()
        if let flippedBrace = brace.copy(using: [flip]) {
            ctx.addPath(flippedBrace)
            ctx.fillPath()
        }

        let tri = CGMutablePath()
        tri.addPath(BrandMarkDrawing.makePolygonPath(MarkGeometry.centerTriangleOuter))
        tri.addPath(BrandMarkDrawing.makePolygonPath(MarkGeometry.centerTriangleInner))
        ctx.addPath(tri)
        ctx.fillPath(using: .evenOdd)

        // At 18 pt only the two long rays (halfRays[1] and its mirror) stay crisp.
        if showLongRays {
            let longRay = BrandMarkDrawing.makePolygonPath(MarkGeometry.halfRays[1])
            ctx.addPath(longRay)
            ctx.fillPath()
            if let flippedRay = longRay.copy(using: [flip]) {
                ctx.addPath(flippedRay)
                ctx.fillPath()
            }
        }

        ctx.restoreGState()
    }
}
