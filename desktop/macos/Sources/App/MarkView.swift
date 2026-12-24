import AppKit

enum BrandMarkDrawing {
    static func color(_ rgb: (r: Double, g: Double, b: Double), alpha: CGFloat = 1.0) -> NSColor {
        NSColor(srgbRed: CGFloat(rgb.r), green: CGFloat(rgb.g), blue: CGFloat(rgb.b), alpha: alpha)
    }

    /// Converts an SVG elliptical arc (endpoint form) to a CGPath arc using W3C SVG 1.1 F.6.5.
    private static func addSVGArc(
        to path: CGMutablePath,
        from p0: CGPoint,
        to p1: CGPoint,
        rx rawRx: CGFloat,
        ry rawRy: CGFloat,
        largeArc: Bool,
        sweep: Bool
    ) {
        if p0 == p1 { return }
        var rx = abs(rawRx)
        var ry = abs(rawRy)
        if rx == 0 || ry == 0 {
            path.addLine(to: p1)
            return
        }
        let dx2 = (p0.x - p1.x) / 2.0
        let dy2 = (p0.y - p1.y) / 2.0
        let x1p = dx2
        let y1p = dy2
        let lambda = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
        if lambda > 1.0 {
            let s = sqrt(lambda)
            rx *= s
            ry *= s
        }
        let rx2 = rx * rx
        let ry2 = ry * ry
        let x1p2 = x1p * x1p
        let y1p2 = y1p * y1p
        let num = max(0, rx2 * ry2 - rx2 * y1p2 - ry2 * x1p2)
        let den = rx2 * y1p2 + ry2 * x1p2
        let sign: CGFloat = (largeArc == sweep) ? -1.0 : 1.0
        let coef = den == 0 ? 0 : sign * sqrt(num / den)
        let cxp = coef * (rx * y1p / ry)
        let cyp = coef * (-ry * x1p / rx)
        let cx = cxp + (p0.x + p1.x) / 2.0
        let cy = cyp + (p0.y + p1.y) / 2.0

        let ux = (x1p - cxp) / rx
        let uy = (y1p - cyp) / ry
        let vx = (-x1p - cxp) / rx
        let vy = (-y1p - cyp) / ry

        let startAngle = atan2(uy, ux)
        var deltaAngle = atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        if !sweep && deltaAngle > 0 {
            deltaAngle -= 2.0 * .pi
        } else if sweep && deltaAngle < 0 {
            deltaAngle += 2.0 * .pi
        }

        let transform = CGAffineTransform(translationX: cx, y: cy).scaledBy(x: rx, y: ry)
        path.addRelativeArc(
            center: .zero,
            radius: 1.0,
            startAngle: startAngle,
            delta: deltaAngle,
            transform: transform
        )
    }

    static func makeBracePath() -> CGPath {
        // M278 72 H705 A154 154 0 0 1 859 226 V238 H760 A60 60 0 0 0 705 178 H460 L552 332 H859 V435 H495 Z
        let p = CGMutablePath()
        p.move(to: CGPoint(x: 278, y: 72))
        p.addLine(to: CGPoint(x: 705, y: 72))
        addSVGArc(to: p, from: CGPoint(x: 705, y: 72), to: CGPoint(x: 859, y: 226), rx: 154, ry: 154, largeArc: false, sweep: true)
        p.addLine(to: CGPoint(x: 859, y: 238))
        p.addLine(to: CGPoint(x: 760, y: 238))
        addSVGArc(to: p, from: CGPoint(x: 760, y: 238), to: CGPoint(x: 705, y: 178), rx: 60, ry: 60, largeArc: false, sweep: false)
        p.addLine(to: CGPoint(x: 460, y: 178))
        p.addLine(to: CGPoint(x: 552, y: 332))
        p.addLine(to: CGPoint(x: 859, y: 332))
        p.addLine(to: CGPoint(x: 859, y: 435))
        p.addLine(to: CGPoint(x: 495, y: 435))
        p.closeSubpath()
        return p
    }

    static func makePolygonPath(_ pts: [(Double, Double)]) -> CGPath {
        let p = CGMutablePath()
        guard let first = pts.first else { return p }
        p.move(to: CGPoint(x: first.0, y: first.1))
        for pt in pts.dropFirst() {
            p.addLine(to: CGPoint(x: pt.0, y: pt.1))
        }
        p.closeSubpath()
        return p
    }

    static func drawMark(
        in ctx: CGContext,
        rect: CGRect,
        litRays: Int,
        busyRay: Bool,
        busyPhase: CGFloat,
        reduceMotion: Bool,
        bodyColor: NSColor,
        rayOnColor: NSColor,
        rayOffColor: NSColor,
        rayBusyStaticColor: NSColor
    ) {
        ctx.saveGState()
        let scale = min(rect.width / MarkGeometry.viewBoxWidth, rect.height / MarkGeometry.viewBoxHeight)
        let drawnW = MarkGeometry.viewBoxWidth * scale
        let drawnH = MarkGeometry.viewBoxHeight * scale
        let ox = rect.origin.x + (rect.width - drawnW) / 2.0 - MarkGeometry.viewBoxX * scale
        let oy = rect.origin.y + (rect.height - drawnH) / 2.0 - MarkGeometry.viewBoxY * scale
        ctx.translateBy(x: ox, y: oy)
        ctx.scaleBy(x: scale, y: scale)

        let flipTransform = CGAffineTransform(translationX: MarkGeometry.flipWidth, y: 0).scaledBy(x: -1, y: 1)

        // Braces
        let brace = makeBracePath()
        ctx.setFillColor(bodyColor.cgColor)
        ctx.addPath(brace)
        ctx.fillPath()
        if let flippedBrace = brace.copy(using: [flipTransform]) {
            ctx.addPath(flippedBrace)
            ctx.fillPath()
        }

        // Center triangle (even-odd hole)
        let tri = CGMutablePath()
        tri.addPath(makePolygonPath(MarkGeometry.centerTriangleOuter))
        tri.addPath(makePolygonPath(MarkGeometry.centerTriangleInner))
        ctx.addPath(tri)
        ctx.fillPath(using: .evenOdd)

        // Six rays left to right: left indices 0,1,2; right indices 5,4,3
        for (i, pts) in MarkGeometry.halfRays.enumerated() {
            let leftPath = makePolygonPath(pts)
            ctx.setFillColor(rayColor(index: i, litRays: litRays, busyRay: busyRay, busyPhase: busyPhase, reduceMotion: reduceMotion, on: rayOnColor, off: rayOffColor, staticBusy: rayBusyStaticColor).cgColor)
            ctx.addPath(leftPath)
            ctx.fillPath()

            let rightIndex = 5 - i
            if let rightPath = leftPath.copy(using: [flipTransform]) {
                ctx.setFillColor(rayColor(index: rightIndex, litRays: litRays, busyRay: busyRay, busyPhase: busyPhase, reduceMotion: reduceMotion, on: rayOnColor, off: rayOffColor, staticBusy: rayBusyStaticColor).cgColor)
                ctx.addPath(rightPath)
                ctx.fillPath()
            }
        }

        ctx.restoreGState()
    }

    private static func rayColor(
        index: Int,
        litRays: Int,
        busyRay: Bool,
        busyPhase: CGFloat,
        reduceMotion: Bool,
        on: NSColor,
        off: NSColor,
        staticBusy: NSColor
    ) -> NSColor {
        if index < litRays {
            return on
        }
        if busyRay && index == litRays {
            if reduceMotion {
                return staticBusy
            }
            let t = 0.5 - 0.5 * cos(busyPhase * 2.0 * .pi)
            return off.blended(withFraction: t, of: on) ?? staticBusy
        }
        return off
    }
}

final class MarkView: NSView {
    var litRays: Int = 0 {
        didSet {
            needsDisplay = true
        }
    }
    var busyRay: Bool = false {
        didSet {
            updateTimer()
            needsDisplay = true
        }
    }

    private var timer: Timer?
    private var busyPhase: CGFloat = 0.65

    override var isFlipped: Bool { true }

    deinit {
        timer?.invalidate()
    }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        updateTimer()
    }

    private func updateTimer() {
        let reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        if busyRay && !reduceMotion && window != nil {
            if timer == nil {
                let start = Date()
                timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30.0, repeats: true) { [weak self] _ in
                    guard let self = self else { return }
                    let elapsed = Date().timeIntervalSince(start)
                    self.busyPhase = CGFloat((elapsed / 2.2).truncatingRemainder(dividingBy: 1.0))
                    self.needsDisplay = true
                }
            }
        } else {
            timer?.invalidate()
            timer = nil
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        let reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        BrandMarkDrawing.drawMark(
            in: ctx,
            rect: bounds,
            litRays: litRays,
            busyRay: busyRay,
            busyPhase: busyPhase,
            reduceMotion: reduceMotion,
            bodyColor: BrandMarkDrawing.color(BrandColors.markFill),
            rayOnColor: BrandMarkDrawing.color(BrandColors.rayOn),
            rayOffColor: BrandMarkDrawing.color(BrandColors.rayOff),
            rayBusyStaticColor: BrandMarkDrawing.color(BrandColors.rayBusyStatic)
        )
    }
}

final class BandView: NSView {
    let markView = MarkView()
    private let titleLabel = NSTextField(labelWithString: Copy.appTitle)

    override var isFlipped: Bool { true }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        let markHeight = Layout.markWidth * (MarkGeometry.viewBoxHeight / MarkGeometry.viewBoxWidth)
        markView.frame = NSRect(
            x: Layout.markLeft,
            y: Layout.markCenterY - markHeight / 2.0,
            width: Layout.markWidth,
            height: markHeight
        )
        addSubview(markView)

        titleLabel.font = NSFont.systemFont(ofSize: 20, weight: .semibold)
        titleLabel.textColor = BrandMarkDrawing.color(BrandColors.bandText)
        titleLabel.sizeToFit()
        titleLabel.frame = NSRect(
            x: Layout.markLeft + Layout.markWidth + Layout.brandGap,
            y: Layout.markCenterY - titleLabel.frame.height / 2.0,
            width: titleLabel.frame.width + 8,
            height: titleLabel.frame.height
        )
        addSubview(titleLabel)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) not used")
    }

    func update(litRays: Int, busyRay: Bool) {
        markView.litRays = litRays
        markView.busyRay = busyRay
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        ctx.saveGState()
        // Clip to the band so the radial glow never bleeds into the window body below.
        ctx.clip(to: bounds)
        // Solid ground #1D1612
        ctx.setFillColor(BrandMarkDrawing.color(BrandColors.bandGround).cgColor)
        ctx.fill(bounds)

        // Radial glow #E0A35C from 50% to 0%, centred at 88% width and 20% above top edge
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let colors = [
            BrandMarkDrawing.color(BrandColors.glow, alpha: 0.50).cgColor,
            BrandMarkDrawing.color(BrandColors.glow, alpha: 0.0).cgColor,
        ] as CFArray
        let locations: [CGFloat] = [0.0, 1.0]
        if let gradient = CGGradient(colorsSpace: colorSpace, colors: colors, locations: locations) {
            let center = CGPoint(x: bounds.width * 0.88, y: -bounds.height * 0.20)
            let radius = max(bounds.width * 0.55, bounds.height * 2.1)
            ctx.drawRadialGradient(
                gradient,
                startCenter: center,
                startRadius: 0,
                endCenter: center,
                endRadius: radius,
                options: [.drawsAfterEndLocation]
            )
        }
        ctx.restoreGState()
    }
}
