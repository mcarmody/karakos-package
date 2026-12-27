import AppKit

// The windows of approval from another device: "phone", "qr" and "devices".
// They draw what MainWindowController.approval holds and report presses; the
// ApprovalSetupController decides what happens.

enum ApprovalAction: Equatable {
    case setUp
    case check
    case useAddress
    case openGuide
    case cancelAddress
    case copyLink
    case cancelCode
    case newCode
    case changeAddress
    case remove(String)
    case addDevice
    case done
}

/// The controls of "phone" that change while the person types.
struct PhoneControls {
    let field: NSTextField
    let check: NSButton
    let next: NSButton
    let result: NSView
}

/// A QR code: black on white also in the dark look, and every module a whole
/// number of pixels.
final class QRCodeView: NSView {
    private let modules: [[Bool]]
    /// The light margin around the code, in modules.
    private static let margin = 4

    override var isFlipped: Bool { true }

    init?(text: String, frame: NSRect) {
        guard let modules = QRCode.modules(for: text) else { return nil }
        self.modules = modules
        super.init(frame: frame)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) not used")
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.white.setFill()
        NSBezierPath(roundedRect: bounds, xRadius: 8, yRadius: 8).fill()
        let scale = max(1, convertToBacking(NSSize(width: 1, height: 1)).width)
        let count = modules.count
        let pixels = max(1, floor(bounds.width * scale / CGFloat(count + 2 * Self.margin)))
        let side = pixels / scale
        let start = floor((bounds.width - side * CGFloat(count)) / 2 * scale) / scale
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current?.shouldAntialias = false
        NSColor.black.setFill()
        for (row, line) in modules.enumerated() {
            for (column, dark) in line.enumerated() where dark {
                NSRect(x: start + CGFloat(column) * side, y: start + CGFloat(row) * side,
                       width: side, height: side).fill()
            }
        }
        NSGraphicsContext.restoreGraphicsState()
    }

    override func isAccessibilityElement() -> Bool { true }
    override func accessibilityRole() -> NSAccessibility.Role? { .image }
    override func accessibilityLabel() -> String? { Copy.qrLabel }
}

extension MainWindowController {
    static let approvalStates: [AppState] = [.phone, .qr, .devices]

    private var left: CGFloat { CGFloat(Layout.contentLeft) }
    private var contentWidth: CGFloat { CGFloat(Layout.windowWidth) - left - CGFloat(Layout.contentRight) }
    private var rightEdge: CGFloat { CGFloat(Layout.windowWidth) - CGFloat(Layout.contentRight) }
    private var buttonsY: CGFloat {
        bodyContainer.bounds.height - CGFloat(Layout.contentBottom) - CGFloat(Layout.buttonHeight)
    }

    func buildApproval() {
        phoneControls = nil
        switch currentState {
        case .phone: buildPhone()
        case .qr: buildCode()
        case .devices: buildDevices()
        default: break
        }
    }

    // MARK: "phone": the address

    private func buildPhone() {
        let body = addHeading(to: bodyContainer, state: .phone)

        let check = makeButton(title: Copy.checkButton, action: #selector(checkAddressClicked))
        let checkWidth = max(CGFloat(Layout.buttonMinWidth), check.intrinsicContentSize.width + 20)
        let top = body.frame.maxY + 12
        check.frame = NSRect(x: rightEdge - checkWidth, y: top, width: checkWidth, height: CGFloat(Layout.buttonHeight))
        let field = NSTextField(frame: NSRect(x: left, y: top + 2, width: contentWidth - checkWidth - 8, height: 24))
        field.stringValue = approval.field
        field.placeholderString = Copy.addressPlaceholder
        field.font = .systemFont(ofSize: 13)
        field.cell?.usesSingleLineMode = true
        field.cell?.isScrollable = true
        field.cell?.sendsActionOnEndEditing = false
        field.target = self
        field.action = #selector(checkAddressClicked)
        field.delegate = self
        field.setAccessibilityLabel(Copy.addressLabel)
        bodyContainer.addSubview(field)
        bodyContainer.addSubview(check)

        // What the check found, or why it cannot run.
        let result = FlippedView(frame: NSRect(x: left, y: top + 36, width: contentWidth, height: 0))
        var line: String?
        var good = false
        var busy = false
        if approval.portFailed {
            line = Copy.noPort
        } else {
            switch approval.state {
            case .none: break
            case .checking:
                line = Copy.checkingAddress
                busy = true
            case .problem(let problem): line = problem.sentence
            case .result(let found):
                line = found.sentence
                good = found == .reaches
            }
        }
        if let line = line {
            if busy {
                let spinner = NSProgressIndicator(frame: NSRect(x: 0, y: 1, width: 14, height: 14))
                spinner.style = .spinning
                spinner.controlSize = .small
                spinner.startAnimation(nil)
                result.addSubview(spinner)
            } else {
                let mark = NSTextField(labelWithString: good ? "✓" : "✕")
                mark.font = .systemFont(ofSize: 13, weight: .semibold)
                mark.textColor = good ? .secondaryLabelColor : .systemRed
                mark.frame = NSRect(x: 0, y: 0, width: 18, height: 18)
                mark.setAccessibilityElement(false)
                result.addSubview(mark)
            }
            let text = makeWrappingLabel(line, font: .systemFont(ofSize: CGFloat(Layout.bodySize)),
                                         color: .labelColor, width: contentWidth - 22)
            text.frame.origin = NSPoint(x: 22, y: 0)
            result.addSubview(text)
            result.frame.size.height = text.frame.maxY
        }
        bodyContainer.addSubview(result)

        var y = line == nil ? top + 37 : result.frame.maxY + 9
        var fine = [Copy.noAddressYet]
        if let port = approval.port, !approval.portFailed { fine.append(Copy.listenLine(port)) }
        for sentence in fine {
            let label = makeWrappingLabel(sentence, font: .systemFont(ofSize: CGFloat(Layout.helpSize)),
                                          color: .secondaryLabelColor, width: contentWidth)
            label.frame.origin = NSPoint(x: left, y: y)
            bodyContainer.addSubview(label)
            y = label.frame.maxY + 6
        }

        let next = addButtons(
            to: bodyContainer,
            rightEdge: rightEdge,
            y: buttonsY,
            secondary: (Copy.cancelButton, #selector(cancelAddressClicked)),
            primary: (Copy.continueButton, #selector(useAddressClicked), false, false)
        )
        let guide = makeLink(Copy.openGuideLink, action: #selector(openGuideClicked))
        guide.frame.origin = NSPoint(x: left, y: buttonsY + (CGFloat(Layout.buttonHeight) - guide.frame.height) / 2.0)
        bodyContainer.addSubview(guide)

        phoneControls = PhoneControls(field: field, check: check, next: next, result: result)
        updatePhoneButtons()
    }

    /// Return checks, and after a good check goes on.
    func updatePhoneButtons() {
        guard let controls = phoneControls else { return }
        controls.next.isEnabled = approval.canContinue
        controls.next.keyEquivalent = approval.canContinue ? "\r" : ""
        controls.check.isEnabled = approval.canCheck && !approval.portFailed
        controls.check.keyEquivalent = approval.canContinue ? "" : "\r"
    }

    /// The text changed: what was found is about another address.
    func addressEdited(_ text: String) {
        approval.edit(text)
        if !approval.portFailed { phoneControls?.result.isHidden = true }
        updatePhoneButtons()
    }

    // MARK: "qr": the code that adds a device

    private func buildCode() {
        let body = addHeading(to: bodyContainer, state: .qr)
        let top = body.frame.maxY + 14
        let side = CGFloat(Layout.qrSide)

        guard let link = approval.invite,
              let code = QRCodeView(text: link, frame: NSRect(x: left, y: top, width: side, height: side)) else {
            let ended = makeLabel(Copy.codeEnded, font: .systemFont(ofSize: CGFloat(Layout.bodySize), weight: .medium),
                                  color: .labelColor, width: contentWidth)
            ended.frame.origin = NSPoint(x: left, y: top)
            bodyContainer.addSubview(ended)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: (Copy.cancelButton, #selector(cancelCodeClicked)),
                primary: (Copy.newCodeButton, #selector(newCodeClicked), false, true)
            )
            return
        }
        bodyContainer.addSubview(code)

        let listLeft = left + side + 20
        let listWidth = rightEdge - listLeft
        let steps = FlippedView(frame: NSRect(x: listLeft, y: top, width: listWidth, height: side))
        var y: CGFloat = 0
        for (index, step) in Copy.addDeviceSteps.enumerated() {
            let number = makeLabel("\(index + 1).", font: .systemFont(ofSize: CGFloat(Layout.bodySize)),
                                   color: .labelColor, width: 18)
            number.frame.origin = NSPoint(x: 0, y: y)
            steps.addSubview(number)
            let text = makeWrappingLabel(step, font: .systemFont(ofSize: CGFloat(Layout.bodySize)),
                                         color: .labelColor, width: listWidth - 22)
            text.frame.origin = NSPoint(x: 22, y: y)
            steps.addSubview(text)
            y = text.frame.maxY + 7
        }
        steps.frame = NSRect(x: listLeft, y: top + max(0, (side - y + 7) / 2), width: listWidth, height: y)
        bodyContainer.addSubview(steps)

        let cancel = addButtons(
            to: bodyContainer,
            rightEdge: rightEdge,
            y: buttonsY,
            secondary: nil,
            primary: (Copy.cancelButton, #selector(cancelCodeClicked), false, false)
        )
        cancel.keyEquivalent = "\u{1b}"
        let copy = makeButton(title: Copy.copyLinkButton, action: #selector(copyLinkClicked))
        let width = max(CGFloat(Layout.buttonMinWidth), copy.intrinsicContentSize.width + 24)
        copy.frame = NSRect(x: left, y: buttonsY, width: width, height: CGFloat(Layout.buttonHeight))
        bodyContainer.addSubview(copy)
    }

    // MARK: "devices": the address and who may answer

    private func buildDevices() {
        let body = addHeading(to: bodyContainer, state: .devices)

        let change = makeLink(Copy.changeLink, action: #selector(changeAddressClicked))
        // A long address takes a second line: it says where the devices answer.
        let addressWidth = contentWidth - change.frame.width - 10
        let address = makeWrappingLabel(approval.address ?? "", font: .systemFont(ofSize: CGFloat(Layout.bodySize)),
                                        color: .labelColor, width: addressWidth)
        address.maximumNumberOfLines = 2
        address.lineBreakMode = .byCharWrapping
        address.cell?.truncatesLastVisibleLine = true
        let needed = address.sizeThatFits(NSSize(width: addressWidth, height: 1000))
        address.frame.size = NSSize(width: min(addressWidth, ceil(needed.width) + 4), height: ceil(needed.height))
        address.toolTip = approval.address
        address.frame.origin = NSPoint(x: left, y: body.frame.maxY + 8)
        bodyContainer.addSubview(address)
        change.frame.origin = NSPoint(x: address.frame.maxX + 6, y: address.frame.midY - change.frame.height / 2)
        bodyContainer.addSubview(change)

        var bottom = buttonsY - 14
        let sentence = approval.portFailed ? Copy.noPort
            : (approval.devices.count >= ApprovalStore.maxDevices ? Copy.devicesFull : nil)
        if let sentence = sentence {
            let notice = makeWrappingLabel(sentence, font: .systemFont(ofSize: CGFloat(Layout.helpSize)),
                                           color: approval.portFailed ? .systemRed : .secondaryLabelColor,
                                           width: contentWidth)
            notice.frame.origin = NSPoint(x: left, y: bottom - notice.frame.height + 4)
            bodyContainer.addSubview(notice)
            bottom = notice.frame.minY - 8
        }

        let top = address.frame.maxY + 12
        let box = PanelView(frame: NSRect(x: left, y: top, width: contentWidth, height: bottom - top))
        bodyContainer.addSubview(box)
        if approval.devices.isEmpty {
            let none = makeLabel(Copy.noDevices, font: .systemFont(ofSize: CGFloat(Layout.bodySize), weight: .medium),
                                 color: .labelColor, width: contentWidth - 40)
            none.frame.origin = NSPoint(x: (contentWidth - none.frame.width) / 2, y: (box.frame.height - none.frame.height) / 2)
            box.addSubview(none)
        } else {
            addDeviceRows(to: box)
        }

        let done = addButtons(
            to: bodyContainer,
            rightEdge: rightEdge,
            y: buttonsY,
            secondary: (Copy.addDeviceButton, #selector(addDeviceClicked)),
            primary: (Copy.doneButton, #selector(approvalDoneClicked), false, true)
        )
        for case let button as NSButton in bodyContainer.subviews
        where button !== done && button.title == Copy.addDeviceButton {
            button.isEnabled = approval.canAddDevice
        }
    }

    private func addDeviceRows(to box: NSView) {
        let width = box.frame.width - 2
        let rowHeight = CGFloat(Layout.deviceRowHeight)
        let rows = FlippedView(frame: NSRect(x: 0, y: 0, width: width,
                                             height: rowHeight * CGFloat(approval.devices.count)))
        for (index, device) in approval.devices.enumerated() {
            let y = CGFloat(index) * rowHeight
            if index > 0 {
                rows.addSubview(LineView(frame: NSRect(x: 12, y: y, width: width - 24, height: 1)))
            }
            let remove = makeButton(title: Copy.removeButton, action: #selector(removeDeviceClicked))
            remove.controlSize = .small
            remove.font = .systemFont(ofSize: 12)
            remove.identifier = NSUserInterfaceItemIdentifier(device.id)
            remove.setAccessibilityLabel(Copy.removeDeviceLabel(device.name))
            remove.frame = NSRect(x: width - 90, y: y + (rowHeight - 24) / 2, width: 80, height: 24)
            rows.addSubview(remove)

            let textWidth = width - 14 - 100
            let name = makeLabel(device.name, font: .systemFont(ofSize: 13, weight: .medium),
                                 color: .labelColor, width: textWidth)
            name.toolTip = device.name
            name.frame.origin = NSPoint(x: 14, y: y + 5)
            rows.addSubview(name)
            let detail = makeLabel(device.detail, font: .systemFont(ofSize: CGFloat(Layout.helpSize)),
                                   color: .secondaryLabelColor, width: textWidth)
            detail.frame.origin = NSPoint(x: 14, y: y + 23)
            rows.addSubview(detail)
        }
        let scroll = NSScrollView(frame: NSRect(x: 1, y: 1, width: width, height: box.frame.height - 2))
        scroll.documentView = rows
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        box.addSubview(scroll)
    }

    // MARK: The row of "done"

    func addPhoneRow(left: CGFloat, top: CGFloat, width: CGFloat) {
        let panel = PanelView(frame: NSRect(x: left, y: top, width: width, height: 46))
        let button = makeButton(title: Copy.setUpButton, action: #selector(setUpClicked))
        let buttonWidth = max(CGFloat(Layout.buttonMinWidth), button.intrinsicContentSize.width + 20)
        let textWidth = width - 12 - buttonWidth - 20
        let title = makeLabel(Copy.phoneRowTitle, font: .systemFont(ofSize: 13, weight: .medium),
                              color: .labelColor, width: textWidth)
        title.frame.origin = NSPoint(x: 12, y: 6)
        panel.addSubview(title)
        let text = makeWrappingLabel(Copy.phoneRowText, font: .systemFont(ofSize: CGFloat(Layout.helpSize)),
                                     color: .secondaryLabelColor, width: textWidth)
        text.frame.origin = NSPoint(x: 12, y: title.frame.maxY + 2)
        panel.addSubview(text)
        panel.frame.size.height = max(46, text.frame.maxY + 7)
        button.frame = NSRect(x: width - buttonWidth - 10, y: (panel.frame.height - CGFloat(Layout.buttonHeight)) / 2,
                              width: buttonWidth, height: CGFloat(Layout.buttonHeight))
        panel.addSubview(button)
        bodyContainer.addSubview(panel)
    }

    // MARK: Presses

    @objc private func setUpClicked() { onApproval?(.setUp) }
    @objc private func checkAddressClicked() { onApproval?(.check) }
    @objc private func useAddressClicked() { onApproval?(.useAddress) }
    @objc private func openGuideClicked() { onApproval?(.openGuide) }
    @objc private func cancelAddressClicked() { onApproval?(.cancelAddress) }
    @objc private func cancelCodeClicked() { onApproval?(.cancelCode) }
    @objc private func newCodeClicked() { onApproval?(.newCode) }
    @objc private func changeAddressClicked() { onApproval?(.changeAddress) }
    @objc private func addDeviceClicked() { onApproval?(.addDevice) }
    @objc private func approvalDoneClicked() { onApproval?(.done) }

    @objc private func copyLinkClicked(_ sender: NSButton) {
        onApproval?(.copyLink)
        // Wider than the first title would be cut: make room to the right.
        sender.title = Copy.linkCopiedButton
        sender.frame.size.width = max(sender.frame.width, sender.intrinsicContentSize.width + 24)
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak sender] in
            sender?.title = Copy.copyLinkButton
        }
    }

    @objc private func removeDeviceClicked(_ sender: NSButton) {
        guard let id = sender.identifier?.rawValue else { return }
        onApproval?(.remove(id))
    }

    // MARK: The pictures. Invented values; nothing here reads or starts anything.

    static func exampleApproval(_ name: String) -> (form: ApprovalForm, state: AppState)? {
        let address = "https://approve.example"
        var form = ApprovalForm()
        form.port = 18796
        form.address = address
        func checked(_ result: AddressCheck) -> (ApprovalForm, AppState) {
            form.edit(address)
            if let run = form.startCheck() { form.finishCheck(result, of: run.address, run: run.run) }
            return (form, .phone)
        }
        let devices = [
            DeviceRow(id: "1", name: "Phone", added: "Jan 5, 2026", used: "4 minutes ago"),
            DeviceRow(id: "2", name: "Kitchen tablet", added: "Jan 6, 2026"),
        ]
        // Long enough for a code of the size that a long address gives.
        let link = address + "/add#" + String(repeating: "Ab3dEf7hIj9", count: 4)
        switch name {
        case "phone": return (form, .phone)
        case "phone-ok": return checked(.reaches)
        case "phone-no-answer": return checked(.noAnswer)
        case "phone-no-https": return checked(.noHTTPS)
        case "phone-elsewhere": return checked(.elsewhere)
        case "phone-refused":
            form.edit("http://approve.example")
            _ = form.startCheck()
            return (form, .phone)
        case "phone-no-port":
            form.portFailed = true
            return (form, .phone)
        case "qr":
            form.invite = link
            return (form, .qr)
        case "qr-ended": return (form, .qr)
        case "devices":
            form.devices = devices
            return (form, .devices)
        case "devices-long":
            form.address = "https://approve.a-rather-long-name-of-a-household-server.tail0000.example"
            form.devices = (1...ApprovalStore.maxDevices).map { number in
                // 40 characters, the longest name that is kept.
                let title = "Tablet beside the door, upstairs room " + (number < 10 ? "0" : "") + String(number)
                return DeviceRow(id: String(number), name: title, added: "Jan 5, 2026",
                                 used: number % 3 == 0 ? nil : "2 weeks ago")
            }
            return (form, .devices)
        case "devices-none": return (form, .devices)
        case "devices-no-port":
            form.devices = devices
            form.portFailed = true
            return (form, .devices)
        default: return nil
        }
    }
}
