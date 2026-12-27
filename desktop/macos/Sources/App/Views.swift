import AppKit

/// A rounded box. It draws itself, so that its colours follow light and dark.
final class PanelView: NSView {
    override var isFlipped: Bool { true }

    override func draw(_ dirtyRect: NSRect) {
        let path = NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: 8, yRadius: 8)
        NSColor.controlBackgroundColor.withAlphaComponent(0.6).setFill()
        path.fill()
        NSColor.separatorColor.setStroke()
        path.stroke()
    }
}

/// A thin line between two rows.
final class LineView: NSView {
    override func draw(_ dirtyRect: NSRect) {
        NSColor.separatorColor.setFill()
        bounds.fill()
    }
}

/// One of the two places on the "where" window: a radio button the size of a card.
/// The whole card can be pressed, and the arrow keys move between the two.
final class ChoiceCard: NSView {
    var selected = false {
        didSet { needsDisplay = true }
    }
    var onChoose: (() -> Void)?
    var onArrow: (() -> Void)?

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }
    override var canBecomeKeyView: Bool { true }

    /// The labels on the card do not take the press.
    override func hitTest(_ point: NSPoint) -> NSView? {
        super.hitTest(point) == nil ? nil : self
    }

    override func mouseDown(with event: NSEvent) {
        window?.makeFirstResponder(self)
        onChoose?()
    }

    override func keyDown(with event: NSEvent) {
        switch event.keyCode {
        case 123, 124, 125, 126: onArrow?()   // left, right, down, up
        case 49: onChoose?()                  // space
        default: super.keyDown(with: event)
        }
    }

    override func drawFocusRingMask() {
        NSBezierPath(roundedRect: bounds, xRadius: 8, yRadius: 8).fill()
    }

    override var focusRingMaskBounds: NSRect { bounds }

    override func draw(_ dirtyRect: NSRect) {
        let accent = NSColor.controlAccentColor
        let width: CGFloat = selected ? 2 : 1
        let path = NSBezierPath(roundedRect: bounds.insetBy(dx: width / 2, dy: width / 2), xRadius: 8, yRadius: 8)
        NSColor.controlBackgroundColor.setFill()
        path.fill()
        (selected ? accent : NSColor.separatorColor).setStroke()
        path.lineWidth = width
        path.stroke()

        let dot = NSRect(x: 13, y: 12, width: 15, height: 15)
        let outer = NSBezierPath(ovalIn: dot)
        if selected {
            accent.setFill()
            outer.fill()
            NSColor.white.setFill()
            NSBezierPath(ovalIn: dot.insetBy(dx: 4.5, dy: 4.5)).fill()
        } else {
            NSColor.textBackgroundColor.setFill()
            outer.fill()
            NSColor.tertiaryLabelColor.setStroke()
            outer.stroke()
        }
    }

    override func isAccessibilityElement() -> Bool { true }
    override func accessibilityRole() -> NSAccessibility.Role? { .radioButton }
    override func accessibilityValue() -> Any? { selected ? 1 : 0 }
    override func accessibilityPerformPress() -> Bool {
        onChoose?()
        return true
    }
}

/// A sheet that Escape closes.
final class SheetPanel: NSPanel {
    var onCancel: (() -> Void)?

    override func cancelOperation(_ sender: Any?) {
        onCancel?()
    }
}
