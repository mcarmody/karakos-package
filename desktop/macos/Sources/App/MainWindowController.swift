import AppKit

final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

final class MainWindowController: NSWindowController, NSWindowDelegate, NSTextFieldDelegate {
    private let rootView = FlippedView()
    private let bandView = BandView()
    private let bodyContainer = FlippedView()
    private let detailsScroll = NSScrollView()
    private let detailsTextView = NSTextView()

    private(set) var currentState: AppState = .size
    private var limits: FormLimits = KarakosLogic.formLimits(from: VMStatus.example)
    private var selectedMemory: Int = 4
    private var selectedDisk: Int = 30
    private var selectedCPUs: Int = 2
    private var selectedLAN: Bool = false

    private var steps: [StepLine] = []
    private var progressPercent: Int? = nil
    private var rawLines: [String] = []
    private var detailsExpanded = false
    private var macOSVersionText = "12.7"
    private var failureBodyOverride: String? = nil

    // Interactive controls kept for updates
    private var memorySlider: NSSlider?
    private var memoryValueLabel: NSTextField?
    private var diskField: NSTextField?
    private var diskStepper: NSStepper?
    private var cpusField: NSTextField?
    private var cpusStepper: NSStepper?
    private var lanSwitch: NSSwitch?
    private var progressBar: NSProgressIndicator?
    private var stepsContainer: FlippedView?
    private var detailsToggleButton: NSButton?
    private var confirmField: NSTextField?
    private var uninstallButton: NSButton?

    // Action callbacks
    var onInstall: ((Int, Int, Int, Bool) -> Void)?
    var onCancelInstall: (() -> Void)?
    var onOpenSetupAgain: (() -> Void)?
    var onOpenDashboard: (() -> Void)?
    var onTryAgain: (() -> Void)?
    var onOpenSystemSettings: (() -> Void)?
    var onUninstallConfirm: (() -> Void)?
    var onQuit: (() -> Void)?
    var onCloseWindow: (() -> Void)?

    init() {
        let contentRect = NSRect(
            x: 0,
            y: 0,
            width: Layout.windowWidth,
            height: Layout.sizeWindowHeight
        )
        let win = NSWindow(
            contentRect: contentRect,
            styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        win.title = Copy.appTitle
        win.titleVisibility = .hidden
        win.titlebarAppearsTransparent = true
        win.isMovableByWindowBackground = true
        win.isReleasedWhenClosed = false
        win.backgroundColor = .windowBackgroundColor
        win.appearance = nil

        super.init(window: win)
        win.delegate = self

        rootView.frame = contentRect
        win.contentView = rootView

        bandView.frame = NSRect(x: 0, y: 0, width: Layout.windowWidth, height: Layout.bandHeight)
        rootView.addSubview(bandView)

        bodyContainer.frame = NSRect(
            x: 0,
            y: Layout.bandHeight,
            width: Layout.windowWidth,
            height: contentRect.height - Layout.bandHeight
        )
        rootView.addSubview(bodyContainer)

        setupDetailsArea()
        showState(.size, animate: false)
        win.center()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) not used")
    }

    private func setupDetailsArea() {
        detailsTextView.isEditable = false
        detailsTextView.isSelectable = true
        detailsTextView.font = NSFont.monospacedSystemFont(ofSize: 11, weight: .regular)
        detailsTextView.textColor = .labelColor
        detailsTextView.backgroundColor = .textBackgroundColor
        detailsTextView.textContainerInset = NSSize(width: 8, height: 8)
        detailsTextView.isHorizontallyResizable = false
        detailsTextView.isVerticallyResizable = true
        detailsTextView.autoresizingMask = [.width]

        detailsScroll.documentView = detailsTextView
        detailsScroll.hasVerticalScroller = true
        detailsScroll.borderType = .bezelBorder
        detailsScroll.isHidden = true
        rootView.addSubview(detailsScroll)
    }

    func configure(from status: VMStatus, macOSVersion: String) {
        self.macOSVersionText = macOSVersion
        self.limits = KarakosLogic.formLimits(from: status)
        self.selectedMemory = limits.memoryDefault
        self.selectedDisk = limits.diskDefault
        self.selectedCPUs = limits.cpusDefault
        if currentState == .size {
            rebuildBody()
        }
    }

    func showState(_ state: AppState, animate: Bool = true) {
        currentState = state
        if state != .progress {
            detailsExpanded = false
        }
        bandView.update(litRays: state.litRays, busyRay: state.isBusyRay)
        updateWindowHeight(targetContentHeight: targetHeight(), animate: animate)
        rebuildBody()
    }

    func beginProgress() {
        steps = []
        rawLines = []
        progressPercent = nil
        failureBodyOverride = nil
        detailsExpanded = false
        showState(.progress, animate: true)
    }

    func appendRawLine(_ line: String) {
        rawLines.append(line)
        if rawLines.count > 2000 {
            rawLines.removeFirst(rawLines.count - 2000)
        }
        detailsTextView.string = rawLines.joined(separator: "\n")
        detailsTextView.scrollToEndOfDocument(nil)
    }

    func handleProgressEvent(_ event: ProgressEvent) {
        KarakosLogic.applyProgressEvent(event, to: &steps)
        if let pct = event.percent {
            progressPercent = pct
        } else {
            progressPercent = nil
        }
        if currentState == .progress {
            updateProgressBar()
            rebuildStepRows()
        }
    }

    func showFailure(scriptMessage: String?) {
        if let msg = scriptMessage, !msg.isEmpty {
            failureBodyOverride = msg
        } else {
            failureBodyOverride = nil
        }
        showState(.failed, animate: true)
    }

    /// Lines of the action that starts now; a failure box must not show older ones.
    func clearRawLines() {
        rawLines = []
        detailsTextView.string = ""
    }

    func copyDetailsToPasteboard() {
        let content = rawLines.joined(separator: "\n")
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(content, forType: .string)
    }

    private func targetHeight() -> CGFloat {
        let base = CGFloat(currentState.windowHeight)
        if currentState == .progress && detailsExpanded {
            return base + CGFloat(Layout.detailsExtraHeight)
        }
        return base
    }

    private func updateWindowHeight(targetContentHeight: CGFloat, animate: Bool) {
        guard let win = window else { return }
        let targetRect = win.frameRect(forContentRect: NSRect(x: 0, y: 0, width: Layout.windowWidth, height: targetContentHeight))
        var frame = win.frame
        let topY = frame.maxY
        frame.size.width = targetRect.size.width
        frame.size.height = targetRect.size.height
        frame.origin.y = topY - frame.size.height

        rootView.frame = NSRect(x: 0, y: 0, width: Layout.windowWidth, height: targetContentHeight)
        bandView.frame = NSRect(x: 0, y: 0, width: Layout.windowWidth, height: Layout.bandHeight)
        bodyContainer.frame = NSRect(
            x: 0,
            y: Layout.bandHeight,
            width: Layout.windowWidth,
            height: targetContentHeight - Layout.bandHeight
        )
        win.setFrame(frame, display: true, animate: animate)
    }

    private func rebuildBody() {
        bodyContainer.subviews.forEach { $0.removeFromSuperview() }
        detailsScroll.isHidden = true
        memorySlider = nil
        memoryValueLabel = nil
        diskField = nil
        diskStepper = nil
        cpusField = nil
        cpusStepper = nil
        lanSwitch = nil
        progressBar = nil
        stepsContainer = nil
        detailsToggleButton = nil
        confirmField = nil
        uninstallButton = nil

        let left = CGFloat(Layout.contentLeft)
        let right = CGFloat(Layout.contentRight)
        let contentW = CGFloat(Layout.windowWidth) - left - right
        let bodyH = bodyContainer.bounds.height

        let heading = makeLabel(
            Copy.heading(for: currentState),
            font: .systemFont(ofSize: CGFloat(Layout.headingSize), weight: .semibold),
            color: .labelColor,
            width: contentW
        )
        heading.frame.origin = NSPoint(x: left, y: CGFloat(Layout.contentTop))
        bodyContainer.addSubview(heading)

        let bodyText: String
        if currentState == .failed, let override = failureBodyOverride {
            bodyText = override
        } else {
            bodyText = Copy.body(for: currentState, macOSVersion: macOSVersionText)
        }
        let body = makeWrappingLabel(
            bodyText,
            font: .systemFont(ofSize: CGFloat(Layout.bodySize), weight: .regular),
            color: .secondaryLabelColor,
            width: contentW
        )
        body.frame.origin = NSPoint(x: left, y: heading.frame.maxY + 4)
        bodyContainer.addSubview(body)

        let buttonsY = bodyH - CGFloat(Layout.contentBottom) - CGFloat(Layout.buttonHeight)

        switch currentState {
        case .size:
            buildSizeForm(left: left, top: body.frame.maxY + 12, width: contentW)
            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.installButton, #selector(installClicked), false, true)
            )

        case .progress:
            buildProgressContent(left: left, top: body.frame.maxY + 18, width: contentW, buttonsY: buttonsY)
            let toggle = NSButton(
                title: detailsExpanded ? Copy.hideDetailsButton : Copy.showDetailsButton,
                target: self,
                action: #selector(toggleDetailsClicked)
            )
            toggle.bezelStyle = .inline
            toggle.isBordered = false
            toggle.contentTintColor = .controlAccentColor
            toggle.font = .systemFont(ofSize: 13, weight: .regular)
            toggle.sizeToFit()
            let toggleLabel = (detailsExpanded ? "▾ " : "› ") + (detailsExpanded ? Copy.hideDetailsButton : Copy.showDetailsButton)
            toggle.title = toggleLabel
            toggle.sizeToFit()
            toggle.frame.origin = NSPoint(x: left, y: buttonsY + (CGFloat(Layout.buttonHeight) - toggle.frame.height) / 2.0)
            bodyContainer.addSubview(toggle)
            detailsToggleButton = toggle

            if detailsExpanded {
                detailsScroll.isHidden = false
                let scrollTop = Layout.bandHeight + (body.frame.maxY + 18 + 16 + 14 + 3 * 27 + 6)
                detailsScroll.frame = NSRect(
                    x: left,
                    y: CGFloat(scrollTop),
                    width: contentW,
                    height: 150
                )
            }

            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.cancelButton, #selector(cancelClicked), false, false)
            )

        case .browser:
            buildSpinnerRow(left: left, top: body.frame.maxY + 18, text: Copy.browserWait, width: contentW)
            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.openSetupAgainButton, #selector(openSetupAgainClicked), false, true)
            )

        case .done:
            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: (Copy.closeButton, #selector(closeClicked)),
                primary: (Copy.openDashboardButton, #selector(openDashboardClicked), false, true)
            )

        case .failed:
            let detailBox = NSBox()
            detailBox.boxType = .custom
            detailBox.fillColor = .textBackgroundColor
            detailBox.borderColor = .separatorColor
            detailBox.borderWidth = 1
            detailBox.cornerRadius = 6
            detailBox.frame = NSRect(x: left, y: body.frame.maxY + 14, width: contentW, height: 34)
            let lastLine = KarakosLogic.sanitizedDetailLine(from: rawLines)
            let codeLabel = NSTextField(labelWithString: lastLine)
            codeLabel.font = NSFont.monospacedSystemFont(ofSize: 11.5, weight: .regular)
            codeLabel.textColor = .labelColor
            codeLabel.lineBreakMode = .byTruncatingMiddle
            codeLabel.sizeToFit()
            let labelH = codeLabel.frame.height
            detailBox.contentViewMargins = .zero
            codeLabel.frame = NSRect(x: 10, y: (32 - labelH) / 2, width: contentW - 22, height: labelH)
            detailBox.contentView?.addSubview(codeLabel)
            if !lastLine.isEmpty { bodyContainer.addSubview(detailBox) }

            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: (Copy.copyDetailsButton, #selector(copyDetailsClicked)),
                primary: (Copy.tryAgainButton, #selector(tryAgainClicked), false, true)
            )

        case .unsupported:
            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: (Copy.quitButton, #selector(quitClicked)),
                primary: (Copy.openSystemSettingsButton, #selector(openSystemSettingsClicked), false, true)
            )

        case .uninstall:
            let prompt = makeLabel(
                Copy.confirmLabel,
                font: .systemFont(ofSize: 12, weight: .medium),
                color: .labelColor,
                width: contentW
            )
            prompt.frame.origin = NSPoint(x: left, y: body.frame.maxY + 14)
            bodyContainer.addSubview(prompt)

            let field = NSTextField(frame: NSRect(x: left, y: prompt.frame.maxY + 6, width: CGFloat(Layout.confirmFieldWidth), height: 24))
            field.delegate = self
            field.placeholderString = ""
            bodyContainer.addSubview(field)
            confirmField = field

            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: (Copy.cancelButton, #selector(closeClicked)),
                primary: (Copy.uninstallButton, #selector(uninstallConfirmClicked), true, false)
            )
            uninstallButton?.isEnabled = false

        case .removing:
            buildSpinnerRow(left: left, top: body.frame.maxY + 18, text: Copy.removingWait, width: contentW)

        case .gone:
            addButtons(
                rightEdge: CGFloat(Layout.windowWidth) - right,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.quitButton, #selector(quitClicked), false, true)
            )
        }
    }

    private func buildSizeForm(left: CGFloat, top: CGFloat, width: CGFloat) {
        let rowHeights: [CGFloat] = [52, 44, 44, 54]
        let totalH = rowHeights.reduce(0, +)

        let box = FlippedView(frame: NSRect(x: left, y: top, width: width, height: totalH))
        box.wantsLayer = true
        box.layer?.backgroundColor = NSColor.controlBackgroundColor.withAlphaComponent(0.5).cgColor
        box.layer?.borderColor = NSColor.separatorColor.cgColor
        box.layer?.borderWidth = 1
        box.layer?.cornerRadius = 8
        box.layer?.masksToBounds = true

        let content = box

        var y: CGFloat = 0
        func addSeparator(at sy: CGFloat) {
            let line = NSView(frame: NSRect(x: 1, y: sy, width: width - 2, height: 1))
            line.wantsLayer = true
            line.layer?.backgroundColor = NSColor.separatorColor.cgColor
            content.addSubview(line)
        }

        // Row 0: Memory
        let r0H = rowHeights[0]
        addRowLabels(
            to: content,
            y: y,
            rowHeight: r0H,
            title: Copy.memoryLabel,
            help: Copy.memoryHelp(hostMemory: limits.hostMemory),
            maxTextWidth: width - 205
        )
        let slider = NSSlider(
            value: Double(selectedMemory),
            minValue: Double(limits.memoryMin),
            maxValue: Double(limits.memoryMax),
            target: self,
            action: #selector(memorySliderChanged)
        )
        slider.allowsTickMarkValuesOnly = false
        slider.isContinuous = true
        slider.frame = NSRect(x: width - 190, y: y + (r0H - 22) / 2.0, width: CGFloat(Layout.sliderWidth), height: 22)
        content.addSubview(slider)
        memorySlider = slider

        let memVal = NSTextField(labelWithString: "\(selectedMemory) GB")
        memVal.alignment = .right
        memVal.font = NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .medium)
        memVal.textColor = .labelColor
        memVal.frame = NSRect(x: width - 52, y: y + (r0H - 18) / 2.0, width: CGFloat(Layout.valueWidth) + 4, height: 18)
        content.addSubview(memVal)
        memoryValueLabel = memVal
        y += r0H
        addSeparator(at: y)

        // Row 1: Disk
        let r1H = rowHeights[1]
        addRowLabels(
            to: content,
            y: y,
            rowHeight: r1H,
            title: Copy.diskLabel,
            help: Copy.diskHelp(hostDiskFree: limits.hostDiskFree),
            maxTextWidth: width - 125
        )
        let dField = NSTextField(string: "\(selectedDisk) GB")
        dField.alignment = .right
        dField.isEditable = false
        dField.isBezeled = true
        dField.bezelStyle = .roundedBezel
        dField.font = NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .regular)
        dField.frame = NSRect(x: width - 108, y: y + (r1H - 24) / 2.0, width: 72, height: 24)
        content.addSubview(dField)
        diskField = dField

        let dStep = NSStepper(frame: NSRect(x: width - 32, y: y + (r1H - 24) / 2.0, width: 19, height: 24))
        dStep.minValue = Double(limits.diskMin)
        dStep.maxValue = Double(limits.diskMax)
        dStep.increment = Double(limits.diskStep)
        dStep.integerValue = selectedDisk
        dStep.target = self
        dStep.action = #selector(diskStepperChanged)
        content.addSubview(dStep)
        diskStepper = dStep
        y += r1H
        addSeparator(at: y)

        // Row 2: Processors
        let r2H = rowHeights[2]
        addRowLabels(
            to: content,
            y: y,
            rowHeight: r2H,
            title: Copy.cpusLabel,
            help: Copy.cpusHelp(hostCPUs: limits.hostCPUs),
            maxTextWidth: width - 125
        )
        let cField = NSTextField(string: "\(selectedCPUs)")
        cField.alignment = .right
        cField.isEditable = false
        cField.isBezeled = true
        cField.bezelStyle = .roundedBezel
        cField.font = NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .regular)
        cField.frame = NSRect(x: width - 108, y: y + (r2H - 24) / 2.0, width: 72, height: 24)
        content.addSubview(cField)
        cpusField = cField

        let cStep = NSStepper(frame: NSRect(x: width - 32, y: y + (r2H - 24) / 2.0, width: 19, height: 24))
        cStep.minValue = Double(limits.cpusMin)
        cStep.maxValue = Double(limits.cpusMax)
        cStep.increment = 1
        cStep.integerValue = selectedCPUs
        cStep.target = self
        cStep.action = #selector(cpusStepperChanged)
        content.addSubview(cStep)
        cpusStepper = cStep
        y += r2H
        addSeparator(at: y)

        // Row 3: LAN
        let r3H = rowHeights[3]
        addRowLabels(
            to: content,
            y: y,
            rowHeight: r3H,
            title: Copy.lanLabel,
            help: Copy.lanHelp,
            maxTextWidth: width - 70
        )
        let sw = NSSwitch()
        sw.state = selectedLAN ? .on : .off
        sw.target = self
        sw.action = #selector(lanSwitchChanged)
        sw.sizeToFit()
        sw.frame.origin = NSPoint(x: width - sw.frame.width - 14, y: y + (r3H - sw.frame.height) / 2.0)
        content.addSubview(sw)
        lanSwitch = sw

        bodyContainer.addSubview(box)
    }

    private func addRowLabels(
        to container: NSView,
        y: CGFloat,
        rowHeight: CGFloat,
        title: String,
        help: String,
        maxTextWidth: CGFloat
    ) {
        let titleLab = makeLabel(title, font: .systemFont(ofSize: 13, weight: .medium), color: .labelColor, width: maxTextWidth)
        let helpLab = makeWrappingLabel(help, font: .systemFont(ofSize: CGFloat(Layout.helpSize), weight: .regular), color: .secondaryLabelColor, width: maxTextWidth)
        let combinedH = titleLab.frame.height + 1 + helpLab.frame.height
        let startY = y + (rowHeight - combinedH) / 2.0
        titleLab.frame.origin = NSPoint(x: 14, y: startY)
        helpLab.frame.origin = NSPoint(x: 14, y: startY + titleLab.frame.height + 1)
        container.addSubview(titleLab)
        container.addSubview(helpLab)
    }

    private func buildProgressContent(left: CGFloat, top: CGFloat, width: CGFloat, buttonsY: CGFloat) {
        let bar = NSProgressIndicator(frame: NSRect(x: left, y: top, width: width, height: 12))
        bar.style = .bar
        bar.minValue = 0
        bar.maxValue = 100
        bodyContainer.addSubview(bar)
        progressBar = bar
        updateProgressBar()

        let list = FlippedView(frame: NSRect(x: left, y: bar.frame.maxY + 14, width: width, height: 90))
        bodyContainer.addSubview(list)
        stepsContainer = list
        rebuildStepRows()
    }

    private func updateProgressBar() {
        guard let bar = progressBar else { return }
        if let pct = progressPercent {
            bar.isIndeterminate = false
            bar.doubleValue = Double(min(max(pct, 0), 100))
            bar.stopAnimation(nil)
        } else {
            bar.isIndeterminate = true
            bar.startAnimation(nil)
        }
    }

    private func rebuildStepRows() {
        guard let list = stepsContainer else { return }
        list.subviews.forEach { $0.removeFromSuperview() }
        let shown = KarakosLogic.visibleSteps(from: steps, maxCount: 3)
        var y: CGFloat = 0
        for item in shown {
            if item.status == .done {
                let icon = NSTextField(labelWithString: "✓")
                icon.font = .systemFont(ofSize: 13, weight: .semibold)
                icon.textColor = .secondaryLabelColor
                icon.frame = NSRect(x: 0, y: y, width: 16, height: 18)
                list.addSubview(icon)
            } else {
                let spinner = NSProgressIndicator(frame: NSRect(x: 1, y: y + 2, width: 14, height: 14))
                spinner.style = .spinning
                spinner.controlSize = .small
                spinner.startAnimation(nil)
                list.addSubview(spinner)
            }

            let lab = NSTextField(labelWithString: item.text)
            lab.font = .systemFont(ofSize: 13, weight: item.status == .running ? .medium : .regular)
            lab.textColor = item.status == .running ? .labelColor : .secondaryLabelColor
            lab.lineBreakMode = .byTruncatingTail
            lab.frame = NSRect(x: 22, y: y, width: list.bounds.width - 22, height: 18)
            list.addSubview(lab)
            y += 27
        }
    }

    private func buildSpinnerRow(left: CGFloat, top: CGFloat, text: String, width: CGFloat) {
        let spinner = NSProgressIndicator(frame: NSRect(x: left, y: top + 1, width: 16, height: 16))
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.startAnimation(nil)
        bodyContainer.addSubview(spinner)

        let lab = makeLabel(text, font: .systemFont(ofSize: 13, weight: .regular), color: .secondaryLabelColor, width: width - 24)
        lab.frame.origin = NSPoint(x: left + 24, y: top)
        bodyContainer.addSubview(lab)
    }

    private func addButtons(
        rightEdge: CGFloat,
        y: CGFloat,
        secondary: (title: String, action: Selector)?,
        primary: (title: String, action: Selector, destructive: Bool, isDefault: Bool)
    ) {
        let mainBtn = makeButton(title: primary.title, action: primary.action)
        if primary.isDefault {
            mainBtn.keyEquivalent = "\r"
        }
        if primary.destructive {
            mainBtn.hasDestructiveAction = true
            mainBtn.bezelColor = .systemRed
            uninstallButton = mainBtn
        }
        let mainW = max(CGFloat(Layout.buttonMinWidth), mainBtn.intrinsicContentSize.width + 24)
        mainBtn.frame = NSRect(x: rightEdge - mainW, y: y, width: mainW, height: CGFloat(Layout.buttonHeight))
        bodyContainer.addSubview(mainBtn)

        if let sec = secondary {
            let secBtn = makeButton(title: sec.title, action: sec.action)
            if sec.title == Copy.cancelButton {
                secBtn.keyEquivalent = "\u{1b}"
            }
            let secW = max(CGFloat(Layout.buttonMinWidth), secBtn.intrinsicContentSize.width + 24)
            secBtn.frame = NSRect(x: mainBtn.frame.minX - CGFloat(Layout.buttonGap) - secW, y: y, width: secW, height: CGFloat(Layout.buttonHeight))
            bodyContainer.addSubview(secBtn)
        }
    }

    private func makeButton(title: String, action: Selector) -> NSButton {
        let b = NSButton(title: title, target: self, action: action)
        b.bezelStyle = .rounded
        b.font = .systemFont(ofSize: 13, weight: .regular)
        return b
    }

    private func makeLabel(_ text: String, font: NSFont, color: NSColor, width: CGFloat) -> NSTextField {
        let f = NSTextField(labelWithString: text)
        f.font = font
        f.textColor = color
        f.lineBreakMode = .byTruncatingTail
        f.sizeToFit()
        f.frame.size.width = min(width, max(f.frame.width + 4, 40))
        return f
    }

    private func makeWrappingLabel(_ text: String, font: NSFont, color: NSColor, width: CGFloat) -> NSTextField {
        let f = NSTextField(wrappingLabelWithString: text)
        f.font = font
        f.textColor = color
        f.preferredMaxLayoutWidth = width
        let needed = f.sizeThatFits(NSSize(width: width, height: 1000))
        f.frame = NSRect(x: 0, y: 0, width: width, height: ceil(needed.height))
        return f
    }

    // MARK: - Actions

    @objc private func memorySliderChanged(_ sender: NSSlider) {
        let rounded = Int(sender.doubleValue.rounded())
        selectedMemory = KarakosLogic.clampedMemory(rounded, limits: limits)
        sender.doubleValue = Double(selectedMemory)
        memoryValueLabel?.stringValue = "\(selectedMemory) GB"
    }

    @objc private func diskStepperChanged(_ sender: NSStepper) {
        selectedDisk = KarakosLogic.clampedDisk(sender.integerValue, limits: limits)
        sender.integerValue = selectedDisk
        diskField?.stringValue = "\(selectedDisk) GB"
    }

    @objc private func cpusStepperChanged(_ sender: NSStepper) {
        selectedCPUs = KarakosLogic.clampedCPUs(sender.integerValue, limits: limits)
        sender.integerValue = selectedCPUs
        cpusField?.stringValue = "\(selectedCPUs)"
    }

    @objc private func lanSwitchChanged(_ sender: NSSwitch) {
        selectedLAN = (sender.state == .on)
    }

    @objc private func installClicked() {
        onInstall?(selectedMemory, selectedDisk, selectedCPUs, selectedLAN)
    }

    @objc private func toggleDetailsClicked() {
        detailsExpanded.toggle()
        updateWindowHeight(targetContentHeight: targetHeight(), animate: true)
        rebuildBody()
    }

    @objc private func cancelClicked() {
        promptStopInstall()
    }

    @objc private func openSetupAgainClicked() {
        onOpenSetupAgain?()
    }

    @objc private func openDashboardClicked() {
        onOpenDashboard?()
    }

    @objc private func closeClicked() {
        window?.close()
    }

    @objc private func copyDetailsClicked() {
        copyDetailsToPasteboard()
    }

    @objc private func tryAgainClicked() {
        onTryAgain?()
    }

    @objc private func quitClicked() {
        onQuit?()
    }

    @objc private func openSystemSettingsClicked() {
        onOpenSystemSettings?()
    }

    @objc private func uninstallConfirmClicked() {
        guard let text = confirmField?.stringValue, KarakosLogic.uninstallWordMatches(text) else {
            return
        }
        onUninstallConfirm?()
    }

    // MARK: - NSTextFieldDelegate

    func controlTextDidChange(_ obj: Notification) {
        guard let field = obj.object as? NSTextField, field === confirmField else { return }
        uninstallButton?.isEnabled = KarakosLogic.uninstallWordMatches(field.stringValue)
    }

    // MARK: - Window Close Guard

    func windowWillClose(_ notification: Notification) {
        onCloseWindow?()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if currentState == .progress {
            promptStopInstall()
            return false
        }
        return true
    }

    func promptStopInstall() {
        guard let win = window else { return }
        let alert = NSAlert()
        alert.messageText = Copy.cancelHeading
        alert.informativeText = Copy.cancelBody
        alert.alertStyle = .informational
        let keep = alert.addButton(withTitle: Copy.cancelKeep)
        keep.keyEquivalent = "\r"
        alert.addButton(withTitle: Copy.cancelStop)
        alert.beginSheetModal(for: win) { [weak self] response in
            if response == .alertSecondButtonReturn {
                self?.onCancelInstall?()
            }
        }
    }

    // MARK: - Offscreen Developer Rendering

    func renderState(_ name: String, to path: String) -> Bool {
        if name == "cancel" {
            return renderCancelCard(to: path)
        }
        if name.hasPrefix("menu-"), let mbState = MenuBarState(rawValue: String(name.dropFirst(5))) {
            return renderMenuPreview(mbState, to: path)
        }
        guard let state = AppState(rawValue: name) else {
            fputs("Unknown state: \(name)\n", stderr)
            return false
        }

        configure(from: VMStatus.example, macOSVersion: "12.7")
        steps = Copy.exampleProgressSteps
        progressPercent = 46
        rawLines = [Copy.exampleFailureNote]
        failureBodyOverride = nil
        showState(state, animate: false)

        guard let win = window, let content = win.contentView else { return false }
        content.layoutSubtreeIfNeeded()
        content.displayIfNeeded()
        guard let rep = content.bitmapImageRepForCachingDisplay(in: content.bounds) else { return false }
        if let ctx = NSGraphicsContext(bitmapImageRep: rep) {
            // The window paints its background, and there is no window here.
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = ctx
            NSColor.windowBackgroundColor.setFill()
            content.bounds.fill()
            NSGraphicsContext.restoreGraphicsState()
        }
        content.cacheDisplay(in: content.bounds, to: rep)
        return writePNG(rep, to: path)
    }

    private func renderCancelCard(to path: String) -> Bool {
        let size = NSSize(width: 280, height: 196)
        let card = FlippedView(frame: NSRect(origin: .zero, size: size))
        card.wantsLayer = true
        card.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor

        let mark = MarkView(frame: NSRect(x: (size.width - 48) / 2.0, y: 18, width: 48, height: 48))
        mark.wantsLayer = true
        mark.layer?.backgroundColor = BrandMarkDrawing.color(BrandColors.bandGround).cgColor
        mark.layer?.cornerRadius = 10
        mark.litRays = 6
        card.addSubview(mark)

        let title = makeLabel(Copy.cancelHeading, font: .systemFont(ofSize: 13.5, weight: .bold), color: .labelColor, width: size.width - 36)
        title.alignment = .center
        title.frame = NSRect(x: 18, y: 78, width: size.width - 36, height: 18)
        card.addSubview(title)

        let body = makeWrappingLabel(Copy.cancelBody, font: .systemFont(ofSize: 11.5, weight: .regular), color: .secondaryLabelColor, width: size.width - 36)
        body.alignment = .center
        body.frame.origin = NSPoint(x: 18, y: 102)
        card.addSubview(body)

        let stopBtn = NSButton(title: Copy.cancelStop, target: nil, action: nil)
        stopBtn.bezelStyle = .rounded
        stopBtn.frame = NSRect(x: 20, y: 152, width: 115, height: 28)
        card.addSubview(stopBtn)

        let keepBtn = NSButton(title: Copy.cancelKeep, target: nil, action: nil)
        keepBtn.bezelStyle = .rounded
        keepBtn.keyEquivalent = "\r"
        keepBtn.frame = NSRect(x: 145, y: 152, width: 115, height: 28)
        card.addSubview(keepBtn)

        guard let rep = card.bitmapImageRepForCachingDisplay(in: card.bounds) else { return false }
        card.cacheDisplay(in: card.bounds, to: rep)
        return writePNG(rep, to: path)
    }

    private func renderMenuPreview(_ state: MenuBarState, to path: String) -> Bool {
        let width: CGFloat = 240
        let itemH: CGFloat = 24
        let hasPrimary = Copy.menuPrimaryAction(for: state) != nil
        let menuH: CGFloat = hasPrimary ? 132 : 112
        let stripH: CGFloat = 28
        let totalH = stripH + menuH + 10

        let canvas = FlippedView(frame: NSRect(x: 0, y: 0, width: width, height: totalH))
        canvas.wantsLayer = true
        canvas.layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor

        let strip = FlippedView(frame: NSRect(x: 0, y: 0, width: width, height: stripH))
        strip.wantsLayer = true
        strip.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        let icon = MenuBarIcon.image(for: state)
        let iv = NSImageView(frame: NSRect(x: width - 92, y: (stripH - icon.size.height) / 2.0, width: icon.size.width, height: icon.size.height))
        iv.image = icon
        strip.addSubview(iv)
        let clock = NSTextField(labelWithString: "Tue 9:41")
        clock.font = .systemFont(ofSize: 12, weight: .medium)
        clock.frame = NSRect(x: width - 58, y: 6, width: 52, height: 16)
        strip.addSubview(clock)
        canvas.addSubview(strip)

        let card = FlippedView(frame: NSRect(x: 6, y: stripH + 4, width: width - 12, height: menuH))
        card.wantsLayer = true
        card.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        card.layer?.cornerRadius = 8
        card.layer?.borderWidth = 1
        card.layer?.borderColor = NSColor.separatorColor.cgColor
        var y: CGFloat = 8

        let statusLine = NSTextField(labelWithString: Copy.menuStatusLine(for: state))
        statusLine.font = .systemFont(ofSize: 12, weight: .regular)
        statusLine.textColor = .secondaryLabelColor
        statusLine.frame = NSRect(x: 12, y: y, width: card.bounds.width - 24, height: 18)
        card.addSubview(statusLine)
        y += itemH

        if let primary = Copy.menuPrimaryAction(for: state) {
            let pLab = NSTextField(labelWithString: primary)
            pLab.font = .systemFont(ofSize: 13, weight: .medium)
            pLab.frame = NSRect(x: 12, y: y, width: card.bounds.width - 24, height: 18)
            card.addSubview(pLab)
            y += itemH
        }

        let actionTitle = (state == .stopped) ? Copy.menuStart : Copy.menuStop
        let aLab = NSTextField(labelWithString: actionTitle)
        aLab.font = .systemFont(ofSize: 13, weight: .regular)
        aLab.frame = NSRect(x: 12, y: y, width: card.bounds.width - 24, height: 18)
        card.addSubview(aLab)
        y += itemH + 6

        let uninstallLab = NSTextField(labelWithString: Copy.menuUninstall)
        uninstallLab.font = .systemFont(ofSize: 13, weight: .regular)
        uninstallLab.frame = NSRect(x: 12, y: y, width: card.bounds.width - 24, height: 18)
        card.addSubview(uninstallLab)
        y += itemH

        let quitLab = NSTextField(labelWithString: Copy.menuQuitIcon)
        quitLab.font = .systemFont(ofSize: 13, weight: .regular)
        quitLab.frame = NSRect(x: 12, y: y, width: card.bounds.width - 24, height: 18)
        card.addSubview(quitLab)

        canvas.addSubview(card)

        guard let rep = canvas.bitmapImageRepForCachingDisplay(in: canvas.bounds) else { return false }
        canvas.cacheDisplay(in: canvas.bounds, to: rep)
        return writePNG(rep, to: path)
    }

    private func writePNG(_ rep: NSBitmapImageRep, to path: String) -> Bool {
        guard let png = rep.representation(using: .png, properties: [:]) else {
            return false
        }
        let url = URL(fileURLWithPath: path)
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try png.write(to: url)
            return true
        } catch {
            fputs("Failed to write PNG to \(path): \(error.localizedDescription)\n", stderr)
            return false
        }
    }
}
