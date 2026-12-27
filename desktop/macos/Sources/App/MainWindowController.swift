import AppKit

final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

final class MainWindowController: NSWindowController, NSWindowDelegate, NSTextFieldDelegate {
    private let rootView = FlippedView()
    private let bandView = BandView()
    let bodyContainer = FlippedView()
    private let detailsScroll = NSScrollView()
    private let detailsTextView = NSTextView()

    private(set) var currentState: AppState = .welcome
    /// The place chosen on "where", or the installation that is here.
    var kind: InstallKind = .vm
    private var accountName = Copy.accountName(full: NSFullUserName(), short: NSUserName())
    private var limits: FormLimits = KarakosLogic.formLimits(from: VMStatus.example)
    private var selectedMemory: Int = 4
    private var selectedDisk: Int = 30
    private var selectedCPUs: Int = 2
    private var selectedLAN: Bool = false
    private var selectedFolders = Set(GuardedFolder.all.filter(\.checked).map(\.name))
    /// The list of the "folders" window and of "manage". The app sets it.
    private(set) var folderRows: [FolderRow] = []
    private var homePath = NSHomeDirectory()
    private var restartChange: FolderChange = .add([])
    private var restartSteps: [StepLine] = []
    private var restartWaiting = false
    /// The agent whose request caused the restart that runs.
    private var restartAsker: String?
    private var folderList: FolderListView?
    /// The waiting requests of "manage". The app sets them.
    private(set) var askRows: [AskRow] = []
    /// The window of one request.
    private(set) var requestForm: RequestForm?
    /// The windows of approval from another device (ApprovalViews).
    var approval = ApprovalForm()
    var phoneControls: PhoneControls?

    private var steps: [StepLine] = []
    private var progressPercent: Int? = nil
    private var rawLines: [String] = []
    private var detailsExpanded = false
    private var macOSVersionText = "12.7"
    private var failureBodyOverride: String? = nil

    // Interactive controls kept for updates
    private var vmCard: ChoiceCard?
    private var localCard: ChoiceCard?
    private var sizeSheet: SheetPanel?
    private var memoryField: NSTextField?
    private var memoryStepper: NSStepper?
    private var diskField: NSTextField?
    private var diskStepper: NSStepper?
    private var cpusField: NSTextField?
    private var cpusStepper: NSStepper?
    private var progressBar: NSProgressIndicator?
    private var stepsContainer: FlippedView?
    private var detailsToggleButton: NSButton?
    private var confirmField: NSTextField?
    private var uninstallButton: NSButton?

    // Action callbacks
    var onInstall: ((InstallKind, Int, Int, Int, Bool, [String], [FolderRow]) -> Void)?
    var onShowFolders: (() -> Void)?
    var onAddFolders: (() -> Void)?
    var onRemoveFolder: ((Int) -> Void)?
    var onFolderLevel: ((Int, FolderLevel) -> Void)?
    var onRestartNow: (() -> Void)?
    var onAnswer: ((String) -> Void)?
    var onChooseForRequest: (() -> Void)?
    var onAllowRequest: (() -> Void)?
    var onRefuseRequest: (() -> Void)?
    var onApproval: ((ApprovalAction) -> Void)?
    /// The window leaves "phone" or "qr", or is closed there.
    var onLeaveApproval: ((AppState) -> Void)?
    var onSomewhereElse: (() -> Void)?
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
            height: Layout.tallWindowHeight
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
        showState(.welcome, animate: false)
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
        detailsTextView.setAccessibilityLabel("Details")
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
        if currentState == .welcome || currentState == .whereToLive {
            rebuildBody()
        }
    }

    func showState(_ state: AppState, animate: Bool = true) {
        endSizeSheet()
        if state != currentState && (currentState == .phone || currentState == .qr) {
            onLeaveApproval?(currentState)
        }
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

    // MARK: - Shared folders

    func setFolderRows(_ rows: [FolderRow]) {
        folderRows = rows
        if currentState == .folders || currentState == .manage {
            rebuildBody()
        }
    }

    func setAskRows(_ rows: [AskRow]) {
        guard rows != askRows else { return }
        askRows = rows
        if currentState == .manage {
            rebuildBody()
        }
    }

    /// The "restarting" window for a change that starts now.
    func beginRestart(_ change: FolderChange, asker: String? = nil) {
        prepareRestart(change, asker: asker)
        showState(.restarting, animate: true)
    }

    /// The same without the window, for a change that nobody started here.
    func prepareRestart(_ change: FolderChange, asker: String? = nil) {
        restartChange = change
        restartAsker = asker
        restartWaiting = false
        restartSteps = KarakosLogic.restartSteps(for: change)
    }

    // MARK: - A folder request

    func showRequest(_ form: RequestForm) {
        requestForm = form
        showState(.request, animate: true)
    }

    /// Changes the request that the window holds, if it is still that one.
    func updateRequest(_ id: String, _ change: (inout RequestForm) -> Void) {
        guard var form = requestForm, form.request.id == id else { return }
        change(&form)
        guard form != requestForm else { return }
        requestForm = form
        if currentState == .request {
            rebuildBody()
        }
    }

    func clearRequest() {
        requestForm = nil
    }

    // MARK: - Approval from another device

    func showApproval(_ form: ApprovalForm, state: AppState) {
        approval = form
        showState(state, animate: true)
    }

    /// Changes what the window holds, and draws it again if it shows it.
    func updateApproval(_ change: (inout ApprovalForm) -> Void) {
        var form = approval
        change(&form)
        guard form != approval else { return }
        approval = form
        if Self.approvalStates.contains(currentState) {
            rebuildBody()
        }
    }

    func handleRestartEvent(_ event: ProgressEvent) {
        guard event.step == "idle" || event.step == "restart" else { return }
        var event = event
        if let asker = restartAsker, event.text == Copy.finishedWorkStep {
            event = ProgressEvent(step: event.step, status: event.status, text: Copy.finishedStep(asker))
        }
        KarakosLogic.applyProgressEvent(event, to: &restartSteps)
        if event.step == "idle" {
            restartWaiting = event.status == .running
        }
        if currentState == .restarting {
            rebuildBody()
        }
    }

    /// A sheet with two buttons. `then` gets true for `confirm`.
    func ask(_ heading: String, text: String, confirm: String, cancel: String,
             destructive: Bool = false, then: @escaping (Bool) -> Void) {
        guard let win = window else { return }
        let alert = NSAlert()
        alert.messageText = heading
        alert.informativeText = text
        let yes = alert.addButton(withTitle: confirm)
        let no = alert.addButton(withTitle: cancel)
        if destructive {
            yes.hasDestructiveAction = true
            yes.keyEquivalent = ""
        }
        no.keyEquivalent = "\u{1b}"
        alert.beginSheetModal(for: win) { response in
            then(response == .alertFirstButtonReturn)
        }
    }

    func showNotice(_ heading: String, text: String = "") {
        guard let win = window else { return }
        let alert = NSAlert()
        alert.messageText = heading
        alert.informativeText = text
        alert.beginSheetModal(for: win)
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
        vmCard = nil
        localCard = nil
        folderList = nil
        progressBar = nil
        stepsContainer = nil
        detailsToggleButton = nil
        confirmField = nil
        uninstallButton = nil
        phoneControls = nil

        let left = CGFloat(Layout.contentLeft)
        let right = CGFloat(Layout.contentRight)
        let contentW = CGFloat(Layout.windowWidth) - left - right
        let rightEdge = CGFloat(Layout.windowWidth) - right
        let bodyH = bodyContainer.bounds.height

        if currentState == .request {
            buildRequest()
            window?.recalculateKeyViewLoop()
            return
        }
        if Self.approvalStates.contains(currentState) {
            buildApproval()
            window?.recalculateKeyViewLoop()
            if let field = phoneControls?.field {
                window?.makeFirstResponder(field)
                // The cursor at the end, not the whole text selected.
                field.currentEditor()?.selectedRange = NSRange(location: (field.stringValue as NSString).length, length: 0)
            }
            return
        }

        var override = currentState == .failed ? failureBodyOverride : nil
        if currentState == .restarting, let asker = restartAsker {
            override = Copy.restartingBody(asker)
        }
        let title = currentState == .restarting ? Copy.restartingHeading(for: restartChange) : nil
        let body = addHeading(to: bodyContainer, state: currentState, override: override, title: title)

        let buttonsY = bodyH - CGFloat(Layout.contentBottom) - CGFloat(Layout.buttonHeight)

        switch currentState {
        case .welcome:
            buildWelcomeRows(left: left, top: body.frame.maxY + 10, width: contentW)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.continueButton, #selector(continueClicked), false, true)
            )

        case .whereToLive:
            buildWhere(left: left, top: body.frame.maxY + 10, width: contentW)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: (Copy.backButton, #selector(backClicked)),
                primary: (Copy.continueButton, #selector(continueClicked), false, true)
            )
            let elsewhere = makeLink(Copy.somewhereElseLink, action: #selector(somewhereElseClicked))
            elsewhere.frame.origin = NSPoint(x: left, y: buttonsY + (CGFloat(Layout.buttonHeight) - elsewhere.frame.height) / 2.0)
            bodyContainer.addSubview(elsewhere)

        case .size:
            break   // a sheet: makeSizeContent()

        case .request:
            break   // above: buildRequest()

        case .phone, .qr, .devices:
            break   // above: buildApproval()

        case .folders:
            buildFolderList(left: left, top: body.frame.maxY + 12, width: contentW)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: (Copy.backButton, #selector(backClicked)),
                primary: (Copy.installButton, #selector(installClicked), false, true)
            )

        case .manage:
            buildFolderList(left: left, top: body.frame.maxY + 12, width: contentW)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.closeButton, #selector(closeClicked), false, true)
            )

        case .restarting:
            let list = FlippedView(frame: NSRect(x: left, y: body.frame.maxY + 16, width: contentW, height: 60))
            bodyContainer.addSubview(list)
            addStepRows(restartSteps, to: list)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: restartWaiting ? (Copy.restartNowButton, #selector(restartNowClicked)) : nil,
                primary: (Copy.closeButton, #selector(closeClicked), false, false)
            )

        case .foldersLocal:
            buildFolders(left: left, top: body.frame.maxY + 12, width: contentW)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: (Copy.backButton, #selector(backClicked)),
                primary: (Copy.installButton, #selector(installClicked), false, true)
            )

        case .progress:
            buildProgressContent(left: left, top: body.frame.maxY + 18, width: contentW, buttonsY: buttonsY)
            let toggleTitle = detailsExpanded ? Copy.hideDetailsButton : Copy.showDetailsButton
            let toggle = makeLink((detailsExpanded ? "▾ " : "› ") + toggleTitle, action: #selector(toggleDetailsClicked))
            toggle.setAccessibilityLabel(toggleTitle)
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
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.cancelButton, #selector(cancelClicked), false, false)
            )

        case .browser:
            buildSpinnerRow(left: left, top: body.frame.maxY + 18, text: Copy.browserWait, width: contentW)
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.openSetupAgainButton, #selector(openSetupAgainClicked), false, true)
            )

        case .done:
            if kind == .vm {
                addPhoneRow(left: left, top: body.frame.maxY + 12, width: contentW)
            }
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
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
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: (Copy.copyDetailsButton, #selector(copyDetailsClicked)),
                primary: (Copy.tryAgainButton, #selector(tryAgainClicked), false, true)
            )

        case .unsupported:
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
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
            field.setAccessibilityLabel(Copy.confirmLabel)
            bodyContainer.addSubview(field)
            confirmField = field

            uninstallButton = addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: (Copy.cancelButton, #selector(closeClicked)),
                primary: (Copy.uninstallButton, #selector(uninstallConfirmClicked), true, false)
            )
            uninstallButton?.isEnabled = false

        case .removing:
            buildSpinnerRow(left: left, top: body.frame.maxY + 18, text: Copy.removingWait(for: kind), width: contentW)

        case .gone:
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.quitButton, #selector(quitClicked), false, true)
            )
        }

        window?.recalculateKeyViewLoop()
        if let card = kind == .vm ? vmCard : localCard {
            window?.makeFirstResponder(card)
        }
        if let list = folderList, !folderRows.isEmpty {
            window?.makeFirstResponder(list.keyView)
        }
    }

    private func buildFolderList(left: CGFloat, top: CGFloat, width: CGFloat) {
        let list = FolderListView(
            frame: NSRect(x: left, y: top, width: width, height: CGFloat(Layout.folderTableHeight)),
            rows: folderRows,
            home: homePath,
            asks: currentState == .manage ? askRows : []
        )
        list.onAnswer = { [weak self] id in self?.onAnswer?(id) }
        list.onAdd = { [weak self] in self?.onAddFolders?() }
        list.onRemove = { [weak self] row in self?.onRemoveFolder?(row) }
        list.onLevel = { [weak self] row, level in self?.onFolderLevel?(row, level) }
        bodyContainer.addSubview(list)
        folderList = list
    }

    /// A text that somebody else may have written: plain, wrapping, and not
    /// selectable.
    private func makePlainText(_ text: String, font: NSFont, color: NSColor, width: CGFloat) -> NSTextField {
        let field = makeWrappingLabel(text, font: font, color: color, width: width)
        field.isSelectable = false
        field.allowsEditingTextAttributes = false
        return field
    }

    /// The window of one request, with and without a chosen folder. The texts of
    /// the agent may be long, so the window grows with them.
    private func buildRequest() {
        guard let form = requestForm else { return }
        let request = form.request
        let left = CGFloat(Layout.contentLeft)
        let width = CGFloat(Layout.windowWidth) - left - CGFloat(Layout.contentRight)
        let small = NSFont.systemFont(ofSize: CGFloat(Layout.helpSize))
        let plain = NSFont.systemFont(ofSize: CGFloat(Layout.bodySize))

        func place(_ view: NSView, x: CGFloat, y: CGFloat, in parent: NSView) {
            view.frame.origin = NSPoint(x: x, y: y)
            parent.addSubview(view)
        }

        let heading = makePlainText(Copy.asksHeading(request.agent),
                                    font: .systemFont(ofSize: CGFloat(Layout.headingSize), weight: .semibold),
                                    color: .labelColor, width: width)
        place(heading, x: left, y: CGFloat(Layout.contentTop), in: bodyContainer)
        var y = heading.frame.maxY + 10

        if form.ended {
            let text = makePlainText(Copy.requestEnded, font: plain, color: .secondaryLabelColor, width: width)
            place(text, x: left, y: y, in: bodyContainer)
            y = text.frame.maxY
        } else {
            let says = makePlainText(Copy.agentSays(request.agent), font: small, color: .secondaryLabelColor, width: width - 15)
            place(says, x: left + 15, y: y, in: bodyContainer)
            let reason = makePlainText(request.reason, font: plain, color: .labelColor, width: width - 15)
            place(reason, x: left + 15, y: says.frame.maxY + 2, in: bodyContainer)
            let bar = NSBox(frame: NSRect(x: left, y: y, width: 3, height: reason.frame.maxY - y))
            bar.boxType = .custom
            bar.borderWidth = 0
            bar.fillColor = BrandMarkDrawing.color(BrandColors.glow)
            bodyContainer.addSubview(bar)
            y = reason.frame.maxY + 12

            let panel = PanelView(frame: NSRect(x: left, y: y, width: width, height: 10))
            let labelWidth: CGFloat = 98
            let valueLeft = 14 + labelWidth + 6
            let buttonTitle = form.chosen == nil ? Copy.chooseButton : Copy.changeLink
            let choose = makeButton(title: buttonTitle, action: #selector(chooseForRequestClicked))
            choose.isEnabled = !form.busy
            let chooseWidth = max(CGFloat(Layout.buttonMinWidth), choose.intrinsicContentSize.width + 16)
            choose.frame = NSRect(x: width - chooseWidth - 10, y: 8, width: chooseWidth, height: CGFloat(Layout.buttonHeight))
            let valueWidth = width - valueLeft - chooseWidth - 18

            place(makePlainText(Copy.folderLabel, font: plain, color: .secondaryLabelColor, width: labelWidth),
                  x: 14, y: 13, in: panel)
            var rowBottom: CGFloat
            if let chosen = form.chosen {
                let name = makePlainText(chosen.name, font: plain, color: .labelColor, width: valueWidth)
                place(name, x: valueLeft, y: 13, in: panel)
                let above = (chosen.path as NSString).deletingLastPathComponent
                let parent = makePlainText(KarakosLogic.tildePath(above, home: homePath), font: small,
                                           color: .secondaryLabelColor, width: valueWidth)
                place(parent, x: valueLeft, y: name.frame.maxY + 1, in: panel)
                rowBottom = parent.frame.maxY
            } else {
                let text = request.folder.map(Copy.askedForName) ?? Copy.unknownName(request.agent)
                let value = makePlainText(text, font: plain, color: .labelColor, width: valueWidth)
                place(value, x: valueLeft, y: 13, in: panel)
                rowBottom = value.frame.maxY
            }
            panel.addSubview(choose)
            rowBottom = max(rowBottom, choose.frame.maxY) + 8
            panel.addSubview(LineView(frame: NSRect(x: 12, y: rowBottom, width: width - 24, height: 1)))

            // A long name of an agent gets a line of its own.
            let mayTop = rowBottom + 10
            let may = makePlainText(Copy.agentMay(request.agent), font: plain, color: .secondaryLabelColor, width: width - 28)
            let fits = (Copy.agentMay(request.agent) as NSString).size(withAttributes: [.font: plain]).width <= labelWidth - 6
            if fits { may.frame.size.width = labelWidth }
            place(may, x: 14, y: fits ? mayTop + 3 : mayTop, in: panel)
            let popUpTop = fits ? mayTop : may.frame.maxY + 4
            let popUp = NSPopUpButton(frame: NSRect(x: valueLeft, y: popUpTop, width: CGFloat(Layout.folderPopUpWidth), height: 24),
                                      pullsDown: false)
            popUp.addItems(withTitles: FolderLevel.allCases.map(\.title))
            popUp.selectItem(at: FolderLevel.allCases.firstIndex(of: form.level) ?? 0)
            popUp.target = self
            popUp.action = #selector(requestLevelChosen)
            popUp.isEnabled = !form.busy
            popUp.setAccessibilityLabel(Copy.agentMay(request.agent))
            panel.addSubview(popUp)
            var bottom = popUp.frame.maxY
            if form.level == .change {
                let deleting = makePlainText(Copy.changeIncludesDeleting, font: small, color: .secondaryLabelColor,
                                             width: width - valueLeft - 10)
                place(deleting, x: valueLeft, y: bottom + 4, in: panel)
                bottom = deleting.frame.maxY
            }
            panel.frame.size.height = bottom + 10
            bodyContainer.addSubview(panel)

            let note = makePlainText(form.note, font: small, color: .secondaryLabelColor, width: width)
            place(note, x: left, y: panel.frame.maxY + 8, in: bodyContainer)
            y = note.frame.maxY
        }

        let below = 16 + CGFloat(Layout.buttonHeight) + CGFloat(Layout.contentBottom)
        let height = max(CGFloat(Layout.tallWindowHeight), CGFloat(Layout.bandHeight) + y + below)
        updateWindowHeight(targetContentHeight: height, animate: false)
        let buttonsY = bodyContainer.bounds.height - CGFloat(Layout.contentBottom) - CGFloat(Layout.buttonHeight)
        let rightEdge = CGFloat(Layout.windowWidth) - CGFloat(Layout.contentRight)

        // Escape closes the window and answers nothing.
        let escape = NSButton(title: "", target: self, action: #selector(closeClicked))
        escape.frame = .zero
        escape.isTransparent = true
        escape.refusesFirstResponder = true
        escape.keyEquivalent = "\u{1b}"
        escape.setAccessibilityElement(false)
        bodyContainer.addSubview(escape)

        if form.ended {
            addButtons(
                to: bodyContainer,
                rightEdge: rightEdge,
                y: buttonsY,
                secondary: nil,
                primary: (Copy.closeButton, #selector(closeClicked), false, true)
            )
            return
        }
        // Return allows only after a folder is chosen.
        let allow = addButtons(
            to: bodyContainer,
            rightEdge: rightEdge,
            y: buttonsY,
            secondary: (Copy.refuseButton, #selector(refuseRequestClicked)),
            primary: (form.allowTitle, #selector(allowRequestClicked), false, form.canAllow)
        )
        allow.isEnabled = form.canAllow
        for case let button as NSButton in bodyContainer.subviews where button.title == Copy.refuseButton {
            button.isEnabled = form.canRefuse
        }
    }

    /// The heading and the sentence under it. Returns the sentence.
    func addHeading(to container: NSView, state: AppState, override: String? = nil, title: String? = nil) -> NSTextField {
        let left = CGFloat(Layout.contentLeft)
        let width = CGFloat(Layout.windowWidth) - left - CGFloat(Layout.contentRight)
        let heading = makeLabel(
            title ?? Copy.heading(for: state, kind: kind),
            font: .systemFont(ofSize: CGFloat(Layout.headingSize), weight: .semibold),
            color: .labelColor,
            width: width
        )
        heading.frame.origin = NSPoint(x: left, y: CGFloat(Layout.contentTop))
        container.addSubview(heading)

        let body = makeWrappingLabel(
            override ?? Copy.body(for: state, kind: kind, macOSVersion: macOSVersionText, accountName: accountName),
            font: .systemFont(ofSize: CGFloat(Layout.bodySize), weight: .regular),
            color: .secondaryLabelColor,
            width: width
        )
        body.frame.origin = NSPoint(x: left, y: heading.frame.maxY + 4)
        container.addSubview(body)
        return body
    }

    private func buildWelcomeRows(left: CGFloat, top: CGFloat, width: CGFloat) {
        let column = CGFloat(Layout.welcomeColumnWidth)
        var y = top
        for row in Copy.welcomeRows {
            let line = LineView(frame: NSRect(x: left, y: y, width: width, height: 1))
            bodyContainer.addSubview(line)
            y += 10
            let title = makeLabel(row.title, font: .systemFont(ofSize: 13, weight: .semibold), color: .labelColor, width: column)
            title.frame.origin = NSPoint(x: left, y: y)
            bodyContainer.addSubview(title)
            let text = makeWrappingLabel(row.text, font: .systemFont(ofSize: 13), color: .secondaryLabelColor, width: width - column)
            text.frame.origin = NSPoint(x: left + column, y: y)
            bodyContainer.addSubview(text)
            y += max(title.frame.height, text.frame.height) + 10
        }
    }

    private func buildWhere(left: CGFloat, top: CGFloat, width: CGFloat) {
        let first = addCard(.vm, left: left, top: top, width: width)
        let second = addCard(.local, left: left, top: first + 8, width: width)

        let lan = NSButton(checkboxWithTitle: Copy.lanLabel, target: self, action: #selector(lanChanged))
        lan.state = selectedLAN ? .on : .off
        lan.setAccessibilityLabel(Copy.lanLabel)
        lan.setAccessibilityHelp(Copy.lanHelp)
        lan.sizeToFit()
        lan.frame.origin = NSPoint(x: left, y: second + 10)
        bodyContainer.addSubview(lan)

        let help = makeWrappingLabel(Copy.lanHelp, font: .systemFont(ofSize: CGFloat(Layout.helpSize)), color: .secondaryLabelColor, width: width - 22)
        help.frame.origin = NSPoint(x: left + 22, y: lan.frame.maxY + 1)
        bodyContainer.addSubview(help)
    }

    /// Adds one of the two cards and returns where it ends.
    private func addCard(_ place: InstallKind, left: CGFloat, top: CGFloat, width: CGFloat) -> CGFloat {
        let textLeft = CGFloat(Layout.cardTextLeft)
        let textWidth = width - textLeft - 12
        let card = ChoiceCard(frame: NSRect(x: left, y: top, width: width, height: 80))

        let title = makeLabel(Copy.cardTitle(for: place), font: .systemFont(ofSize: 13, weight: .semibold), color: .labelColor, width: textWidth)
        title.frame.origin = NSPoint(x: textLeft, y: 10)
        card.addSubview(title)
        var spoken = Copy.cardTitle(for: place)
        if place == .vm {
            let mark = makeLabel(Copy.recommended, font: .systemFont(ofSize: CGFloat(Layout.helpSize)), color: .secondaryLabelColor, width: textWidth)
            mark.frame.origin = NSPoint(x: title.frame.maxX + 6, y: 12)
            card.addSubview(mark)
            spoken += ", " + Copy.recommended
        }

        let text = makeWrappingLabel(Copy.cardText(for: place), font: .systemFont(ofSize: 13), color: .secondaryLabelColor, width: textWidth)
        text.frame.origin = NSPoint(x: textLeft, y: title.frame.maxY + 3)
        card.addSubview(text)
        var height = text.frame.maxY + 10

        var change: NSButton?
        if place == .vm {
            let line = makeLabel(Copy.sizeLine(memory: selectedMemory, disk: selectedDisk), font: .systemFont(ofSize: CGFloat(Layout.helpSize)), color: .secondaryLabelColor, width: textWidth - 60)
            line.frame.origin = NSPoint(x: textLeft, y: text.frame.maxY + 5)
            card.addSubview(line)
            height = line.frame.maxY + 10

            // Beside the card, not inside it, so that it takes its own press.
            let link = makeLink(Copy.changeLink, action: #selector(changeSizeClicked), size: CGFloat(Layout.helpSize))
            link.setAccessibilityLabel("Change the size of the virtual machine")
            link.frame.origin = NSPoint(x: left + line.frame.maxX + 6, y: top + line.frame.midY - link.frame.height / 2.0)
            change = link
        }
        card.frame.size.height = height
        card.selected = kind == place
        card.setAccessibilityLabel(spoken)
        card.setAccessibilityHelp(Copy.cardText(for: place))
        card.onChoose = { [weak self] in self?.choose(place) }
        card.onArrow = { [weak self] in
            guard let self = self else { return }
            self.choose(place == .vm ? .local : .vm)
            self.window?.makeFirstResponder(self.kind == .vm ? self.vmCard : self.localCard)
        }
        bodyContainer.addSubview(card)
        if let change = change { bodyContainer.addSubview(change) }
        if place == .vm { vmCard = card } else { localCard = card }
        return card.frame.maxY
    }

    private func choose(_ place: InstallKind) {
        kind = place
        vmCard?.selected = place == .vm
        localCard?.selected = place == .local
    }

    private func buildFolders(left: CGFloat, top: CGFloat, width: CGFloat) {
        var y = top
        for folder in GuardedFolder.all {
            let box = NSButton(checkboxWithTitle: folder.name, target: self, action: #selector(folderChanged))
            box.state = selectedFolders.contains(folder.name) ? .on : .off
            box.identifier = NSUserInterfaceItemIdentifier(folder.name)
            box.setAccessibilityLabel(folder.name)
            box.sizeToFit()
            box.frame.origin = NSPoint(x: left, y: y)
            bodyContainer.addSubview(box)
            y += 30
        }
        for text in [Copy.foldersEverythingElse, Copy.foldersProgramName] {
            let fine = makeWrappingLabel(text, font: .systemFont(ofSize: CGFloat(Layout.helpSize)), color: .secondaryLabelColor, width: width)
            fine.frame.origin = NSPoint(x: left, y: y)
            bodyContainer.addSubview(fine)
            y = fine.frame.maxY + 4
        }
    }

    // MARK: - The size sheet

    private func makeSizeContent() -> NSView {
        let height = CGFloat(Layout.tallWindowHeight)
        let root = FlippedView(frame: NSRect(x: 0, y: 0, width: Layout.windowWidth, height: Layout.tallWindowHeight))
        let band = BandView(frame: NSRect(x: 0, y: 0, width: Layout.windowWidth, height: Layout.bandHeight))
        band.update(litRays: AppState.size.litRays, busyRay: false)
        root.addSubview(band)

        let content = FlippedView(frame: NSRect(x: 0, y: CGFloat(Layout.bandHeight), width: CGFloat(Layout.windowWidth), height: height - CGFloat(Layout.bandHeight)))
        root.addSubview(content)

        let left = CGFloat(Layout.contentLeft)
        let width = CGFloat(Layout.windowWidth) - left - CGFloat(Layout.contentRight)
        let body = addHeading(to: content, state: .size)
        buildSizeRows(in: content, left: left, top: body.frame.maxY + 12, width: width)
        addButtons(
            to: content,
            rightEdge: CGFloat(Layout.windowWidth) - CGFloat(Layout.contentRight),
            y: content.bounds.height - CGFloat(Layout.contentBottom) - CGFloat(Layout.buttonHeight),
            secondary: (Copy.standardSizesButton, #selector(standardSizesClicked)),
            primary: (Copy.doneButton, #selector(sizeDoneClicked), false, true)
        )
        return root
    }

    private func buildSizeRows(in container: NSView, left: CGFloat, top: CGFloat, width: CGFloat) {
        let rowHeight: CGFloat = 46
        let box = PanelView(frame: NSRect(x: left, y: top, width: width, height: rowHeight * 3))

        func row(_ index: Int, title: String, help: String, value: String, range: (Int, Int), increment: Int,
                 current: Int, action: Selector) -> (NSTextField?, NSStepper?) {
            let y = CGFloat(index) * rowHeight
            if index > 0 {
                box.addSubview(LineView(frame: NSRect(x: 12, y: y, width: width - 24, height: 1)))
            }
            addRowLabels(to: box, y: y, rowHeight: rowHeight, title: title, help: help, maxTextWidth: width - 130)

            let field = NSTextField(string: value)
            field.alignment = .right
            field.isEditable = false
            field.isBezeled = true
            field.bezelStyle = .roundedBezel
            field.font = NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .regular)
            field.frame = NSRect(x: width - 108, y: y + (rowHeight - 24) / 2.0, width: 72, height: 24)
            field.setAccessibilityLabel(title)
            box.addSubview(field)

            let stepper = NSStepper(frame: NSRect(x: width - 32, y: y + (rowHeight - 28) / 2.0, width: 19, height: 28))
            stepper.minValue = Double(range.0)
            stepper.maxValue = Double(range.1)
            stepper.increment = Double(increment)
            stepper.valueWraps = false
            stepper.integerValue = current
            stepper.target = self
            stepper.action = action
            stepper.setAccessibilityLabel(title)
            box.addSubview(stepper)
            return (field, stepper)
        }

        (memoryField, memoryStepper) = row(0, title: Copy.memoryLabel, help: Copy.memoryHelp(hostMemory: limits.hostMemory),
                                           value: "\(selectedMemory) GB", range: (limits.memoryMin, limits.memoryMax),
                                           increment: 1, current: selectedMemory, action: #selector(memoryStepperChanged))
        (diskField, diskStepper) = row(1, title: Copy.diskLabel, help: Copy.diskHelp(hostDiskFree: limits.hostDiskFree),
                                       value: "\(selectedDisk) GB", range: (limits.diskMin, limits.diskMax),
                                       increment: limits.diskStep, current: selectedDisk, action: #selector(diskStepperChanged))
        (cpusField, cpusStepper) = row(2, title: Copy.cpusLabel, help: Copy.cpusHelp(hostCPUs: limits.hostCPUs),
                                       value: "\(selectedCPUs)", range: (limits.cpusMin, limits.cpusMax),
                                       increment: 1, current: selectedCPUs, action: #selector(cpusStepperChanged))
        container.addSubview(box)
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

    private func endSizeSheet() {
        guard let sheet = sizeSheet else { return }
        sizeSheet = nil
        window?.endSheet(sheet)
        sheet.orderOut(nil)
    }

    private func buildProgressContent(left: CGFloat, top: CGFloat, width: CGFloat, buttonsY: CGFloat) {
        let bar = NSProgressIndicator(frame: NSRect(x: left, y: top, width: width, height: 12))
        bar.style = .bar
        bar.setAccessibilityLabel(Copy.heading(for: .progress))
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
        addStepRows(KarakosLogic.visibleSteps(from: steps, maxCount: 3), to: list)
    }

    private func addStepRows(_ shown: [StepLine], to list: NSView) {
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
        spinner.setAccessibilityLabel(text)
        bodyContainer.addSubview(spinner)

        let lab = makeLabel(text, font: .systemFont(ofSize: 13, weight: .regular), color: .secondaryLabelColor, width: width - 24)
        lab.frame.origin = NSPoint(x: left + 24, y: top)
        bodyContainer.addSubview(lab)
    }

    @discardableResult
    func addButtons(
        to container: NSView,
        rightEdge: CGFloat,
        y: CGFloat,
        secondary: (title: String, action: Selector)?,
        primary: (title: String, action: Selector, destructive: Bool, isDefault: Bool)
    ) -> NSButton {
        let mainBtn = makeButton(title: primary.title, action: primary.action)
        if primary.isDefault {
            mainBtn.keyEquivalent = "\r"
        }
        if primary.destructive {
            mainBtn.hasDestructiveAction = true
            mainBtn.bezelColor = .systemRed
        }
        let mainW = max(CGFloat(Layout.buttonMinWidth), mainBtn.intrinsicContentSize.width + 24)
        mainBtn.frame = NSRect(x: rightEdge - mainW, y: y, width: mainW, height: CGFloat(Layout.buttonHeight))

        if let sec = secondary {
            let secBtn = makeButton(title: sec.title, action: sec.action)
            if sec.title == Copy.cancelButton || sec.title == Copy.backButton {
                secBtn.keyEquivalent = "\u{1b}"
            }
            let secW = max(CGFloat(Layout.buttonMinWidth), secBtn.intrinsicContentSize.width + 24)
            secBtn.frame = NSRect(x: mainBtn.frame.minX - CGFloat(Layout.buttonGap) - secW, y: y, width: secW, height: CGFloat(Layout.buttonHeight))
            container.addSubview(secBtn)
        }
        container.addSubview(mainBtn)
        return mainBtn
    }

    func makeButton(title: String, action: Selector) -> NSButton {
        let b = NSButton(title: title, target: self, action: action)
        b.bezelStyle = .rounded
        b.font = .systemFont(ofSize: 13, weight: .regular)
        b.setAccessibilityLabel(title)
        return b
    }

    func makeLink(_ title: String, action: Selector, size: CGFloat = 13) -> NSButton {
        let b = NSButton(title: title, target: self, action: action)
        b.bezelStyle = .inline
        b.isBordered = false
        b.contentTintColor = .controlAccentColor
        b.font = .systemFont(ofSize: size, weight: .regular)
        b.setAccessibilityLabel(title)
        b.sizeToFit()
        return b
    }

    func makeLabel(_ text: String, font: NSFont, color: NSColor, width: CGFloat) -> NSTextField {
        let f = NSTextField(labelWithString: text)
        f.font = font
        f.textColor = color
        f.lineBreakMode = .byTruncatingTail
        f.sizeToFit()
        f.frame.size.width = min(width, max(f.frame.width + 4, 40))
        return f
    }

    func makeWrappingLabel(_ text: String, font: NSFont, color: NSColor, width: CGFloat) -> NSTextField {
        let f = NSTextField(wrappingLabelWithString: text)
        f.font = font
        f.textColor = color
        f.preferredMaxLayoutWidth = width
        let needed = f.sizeThatFits(NSSize(width: width, height: 1000))
        f.frame = NSRect(x: 0, y: 0, width: width, height: ceil(needed.height))
        return f
    }

    // MARK: - Actions

    @objc private func memoryStepperChanged(_ sender: NSStepper) {
        selectedMemory = KarakosLogic.clampedMemory(sender.integerValue, limits: limits)
        sender.integerValue = selectedMemory
        memoryField?.stringValue = "\(selectedMemory) GB"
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

    @objc private func changeSizeClicked() {
        guard let win = window, sizeSheet == nil else { return }
        let sheet = SheetPanel(
            contentRect: NSRect(x: 0, y: 0, width: Layout.windowWidth, height: Layout.tallWindowHeight),
            styleMask: [.titled, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        sheet.title = Copy.heading(for: .size)
        sheet.titleVisibility = .hidden
        sheet.titlebarAppearsTransparent = true
        sheet.isReleasedWhenClosed = false
        sheet.contentView = makeSizeContent()
        sheet.onCancel = { [weak self] in self?.sizeDoneClicked() }
        sheet.recalculateKeyViewLoop()
        sizeSheet = sheet
        win.beginSheet(sheet)
    }

    @objc private func standardSizesClicked() {
        selectedMemory = limits.memoryDefault
        selectedDisk = limits.diskDefault
        selectedCPUs = limits.cpusDefault
        memoryStepper?.integerValue = selectedMemory
        diskStepper?.integerValue = selectedDisk
        cpusStepper?.integerValue = selectedCPUs
        memoryField?.stringValue = "\(selectedMemory) GB"
        diskField?.stringValue = "\(selectedDisk) GB"
        cpusField?.stringValue = "\(selectedCPUs)"
    }

    @objc private func sizeDoneClicked() {
        endSizeSheet()
        rebuildBody()   // the line about the size
    }

    @objc private func lanChanged(_ sender: NSButton) {
        selectedLAN = sender.state == .on
    }

    @objc private func folderChanged(_ sender: NSButton) {
        guard let name = sender.identifier?.rawValue else { return }
        if sender.state == .on {
            selectedFolders.insert(name)
        } else {
            selectedFolders.remove(name)
        }
    }

    @objc private func continueClicked() {
        if let next = KarakosLogic.nextState(after: currentState, kind: kind) {
            showState(next)
            if next == .folders {
                onShowFolders?()
            }
        }
    }

    @objc private func backClicked() {
        if let previous = KarakosLogic.previousState(before: currentState) {
            showState(previous)
        }
    }

    @objc private func restartNowClicked() {
        restartWaiting = false
        rebuildBody()
        onRestartNow?()
    }

    @objc private func chooseForRequestClicked() {
        onChooseForRequest?()
    }

    @objc private func requestLevelChosen(_ sender: NSPopUpButton) {
        guard let form = requestForm else { return }
        let level = FolderLevel.allCases[max(0, sender.indexOfSelectedItem)]
        updateRequest(form.request.id) { $0.level = level }
    }

    @objc private func allowRequestClicked() {
        onAllowRequest?()
    }

    @objc private func refuseRequestClicked() {
        onRefuseRequest?()
    }

    @objc private func somewhereElseClicked() {
        onSomewhereElse?()
    }

    @objc private func installClicked() {
        let folders = GuardedFolder.all.map(\.name).filter { selectedFolders.contains($0) }
        onInstall?(kind, selectedMemory, selectedDisk, selectedCPUs, selectedLAN, folders, folderRows)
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
        guard let field = obj.object as? NSTextField else { return }
        if field === phoneControls?.field {
            addressEdited(field.stringValue)
            return
        }
        guard field === confirmField else { return }
        uninstallButton?.isEnabled = KarakosLogic.uninstallWordMatches(field.stringValue)
    }

    // MARK: - Window Close Guard

    func windowWillClose(_ notification: Notification) {
        if currentState == .phone || currentState == .qr {
            onLeaveApproval?(currentState)
        }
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
        let target = KarakosLogic.renderTarget(name)
        guard let appearance = NSAppearance(named: target.dark ? .darkAqua : .aqua) else { return false }
        NSApp.appearance = appearance
        window?.appearance = appearance
        var written = false
        appearance.performAsCurrentDrawingAppearance {
            written = renderPicture(target.state, kind: target.kind, to: path)
        }
        return written
    }

    private func renderPicture(_ name: String, kind place: InstallKind, to path: String) -> Bool {
        // Invented folders of an invented person; nothing here reads this Mac.
        homePath = "/Users/maya"
        let recipes = FolderRow(id: "1", name: "Recipes", path: "/Users/maya/Documents/Recipes", level: .change)
        let photos = FolderRow(id: "2", name: "Family photos", path: "/Users/maya/Pictures/Family photos",
                               missing: name == "manage-missing")
        folderRows = name == "folders-empty" ? [] : [recipes, photos]
        let change = FolderChange.add([photos.name])

        if name == "cancel" {
            return renderAlert(Copy.cancelHeading, text: Copy.cancelBody,
                               left: Copy.cancelStop, right: Copy.cancelKeep, to: path)
        }
        if name == "blocked" {
            return renderAlert(Copy.blockedHeading, text: Copy.blockedBody,
                               left: Copy.cancelButton, right: Copy.chooseAnotherButton, to: path)
        }
        if name == "remove" {
            return renderAlert(Copy.removeHeading(recipes.name), text: Copy.removeBody,
                               left: Copy.keepButton, right: Copy.stopSharingButton, destructive: true, to: path)
        }
        if name == "phone-change" {
            return renderAlert(Copy.changeAddressHeading, text: Copy.changeAddressBody(2),
                               left: Copy.cancelButton, right: Copy.changeAndRemoveButton, destructive: true, to: path)
        }
        if let example = Self.exampleApproval(name) {
            kind = place
            approval = example.form
            showState(example.state, animate: false)
            guard let content = window?.contentView else { return false }
            return writeSnapshot(of: content, to: path)
        }
        if name == "folders-restart" {
            return renderAlert(Copy.restartHeading, text: Copy.restartBody,
                               left: Copy.cancelButton, right: Copy.restartButton, to: path)
        }
        if name.hasPrefix("menu-"), let mbState = MenuBarState(rawValue: String(name.dropFirst(5))) {
            return renderMenuPreview(mbState, kind: place, restart: mbState == .restarting ? change : nil,
                                     asking: mbState == .asks ? "Hearth" : nil, to: path)
        }
        if name == "request" || name.hasPrefix("request-") {
            requestForm = Self.exampleRequest(name)
            guard requestForm != nil else {
                fputs("Unknown state: \(name)\n", stderr)
                return false
            }
            showState(.request, animate: false)
            guard let content = window?.contentView else { return false }
            return writeSnapshot(of: content, to: path)
        }
        let stateName: String
        switch name {
        case "folders-empty": stateName = "folders"
        case "manage-missing": stateName = "manage"
        case "manage-asks":
            stateName = "manage"
            askRows = [
                AskRow(id: "0000000001", title: "Hearth asks for Family photos", since: "4 minutes ago"),
                AskRow(id: "0000000002", title: "Ledger asks for a folder", since: "1 hour ago"),
            ]
        case "restarting-waiting": stateName = "restarting"
        default: stateName = name
        }
        guard let state = AppState(rawValue: stateName) else {
            fputs("Unknown state: \(name)\n", stderr)
            return false
        }

        accountName = "maya"
        kind = place
        configure(from: VMStatus.example, macOSVersion: "12.7")
        steps = Copy.exampleProgressSteps(for: place)
        progressPercent = 46
        rawLines = [Copy.exampleFailureNote]
        failureBodyOverride = nil

        if state == .size {
            return writeSnapshot(of: makeSizeContent(), to: path)
        }
        if state == .restarting {
            beginRestart(change)
            if name == "restarting-waiting" {
                handleRestartEvent(ProgressEvent(step: "idle", status: .running, text: Copy.waitingStep))
            } else {
                handleRestartEvent(ProgressEvent(step: "idle", status: .done, text: Copy.finishedWorkStep))
                handleRestartEvent(ProgressEvent(step: "restart", status: .running, text: Copy.restartStep))
            }
        }
        showState(state, animate: false)
        if state == .manage {
            folderList?.select(0)
        }
        guard let content = window?.contentView else { return false }
        return writeSnapshot(of: content, to: path)
    }

    /// The invented requests of the pictures.
    private static func exampleRequest(_ name: String) -> RequestForm? {
        let photos = FolderRequest(id: "0123456789", agent: "Hearth", folder: "Family photos", level: .look,
                                   reason: "I can look through it and pick the best school photos of each year.")
        let chosen = ChosenFolder(name: "Family photos", path: "/Users/maya/Pictures/Family photos")
        switch name {
        case "request":
            return RequestForm(photos)
        case "request-unnamed":
            return RequestForm(FolderRequest(id: "0123456789", agent: "Hearth", folder: nil, level: .look,
                                             reason: "Where do you keep the invoices for the bakery? I would like to read them to total the year."))
        case "request-chosen":
            return RequestForm(photos, chosen: chosen)
        case "request-change":
            var form = RequestForm(photos, chosen: chosen)
            form.level = .change
            return form
        case "request-ended":
            var form = RequestForm(photos)
            form.ended = true
            return form
        case "request-long":
            func long(_ words: String, _ count: Int) -> String {
                KarakosLogic.cleanText(String(repeating: words, count: count), limit: count)
            }
            return RequestForm(FolderRequest(
                id: "0123456789",
                agent: long("The very patient household librarian ", KarakosLogic.maxAgentName),
                folder: long("Scanned letters and postcards ", KarakosLogic.maxFolderName),
                level: .change,
                reason: long("I would like to sort the old letters by year and write a short list of them. ", KarakosLogic.maxReason)))
        default:
            return nil
        }
    }

    private func writeSnapshot(of view: NSView, to path: String) -> Bool {
        view.layoutSubtreeIfNeeded()
        view.displayIfNeeded()
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
        if let ctx = NSGraphicsContext(bitmapImageRep: rep) {
            // The window paints its background, and there is no window here.
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = ctx
            NSColor.windowBackgroundColor.setFill()
            view.bounds.fill()
            NSGraphicsContext.restoreGraphicsState()
        }
        view.cacheDisplay(in: view.bounds, to: rep)
        return writePNG(rep, to: path)
    }

    /// An alert as a picture: NSAlert itself cannot be drawn without a screen.
    private func renderAlert(_ heading: String, text: String, left: String, right: String,
                             destructive: Bool = false, to path: String) -> Bool {
        let width = CGFloat(Layout.alertWidth)
        let card = FlippedView(frame: NSRect(x: 0, y: 0, width: width, height: 200))
        card.wantsLayer = true

        let mark = MarkView(frame: NSRect(x: (width - 48) / 2.0, y: 18, width: 48, height: 48))
        mark.wantsLayer = true
        mark.layer?.backgroundColor = BrandMarkDrawing.color(BrandColors.bandGround).cgColor
        mark.layer?.cornerRadius = 10
        mark.litRays = 6
        card.addSubview(mark)

        let title = makeWrappingLabel(heading, font: .systemFont(ofSize: 13.5, weight: .bold), color: .labelColor, width: width - 36)
        title.alignment = .center
        title.frame.origin = NSPoint(x: 18, y: 78)
        card.addSubview(title)

        let body = makeWrappingLabel(text, font: .systemFont(ofSize: 11.5, weight: .regular), color: .secondaryLabelColor, width: width - 36)
        body.alignment = .center
        body.frame.origin = NSPoint(x: 18, y: title.frame.maxY + 6)
        card.addSubview(body)

        let buttonsY = body.frame.maxY + 16
        let half = (width - 50) / 2.0
        let leftButton = NSButton(title: left, target: nil, action: nil)
        leftButton.bezelStyle = .rounded
        leftButton.frame = NSRect(x: 20, y: buttonsY, width: half, height: 28)
        card.addSubview(leftButton)

        let rightButton = NSButton(title: right, target: nil, action: nil)
        rightButton.bezelStyle = .rounded
        if destructive {
            rightButton.hasDestructiveAction = true
            rightButton.bezelColor = .systemRed
        } else {
            rightButton.keyEquivalent = "\r"
        }
        rightButton.frame = NSRect(x: 30 + half, y: buttonsY, width: half, height: 28)
        card.addSubview(rightButton)

        // As NSAlert does: a title that does not fit puts the buttons under each other.
        var bottom = buttonsY
        if max(leftButton.intrinsicContentSize.width, rightButton.intrinsicContentSize.width) > half {
            rightButton.frame = NSRect(x: 20, y: buttonsY, width: width - 40, height: 28)
            leftButton.frame = NSRect(x: 20, y: buttonsY + 34, width: width - 40, height: 28)
            bottom += 34
        }

        card.frame.size.height = bottom + 44
        return writeSnapshot(of: card, to: path)
    }

    private func renderMenuPreview(_ state: MenuBarState, kind place: InstallKind, restart: FolderChange?,
                                   asking: String? = nil, to path: String) -> Bool {
        let width: CGFloat = 240
        let itemH: CGFloat = 24
        let stripH: CGFloat = 28

        let card = FlippedView(frame: NSRect(x: 6, y: stripH + 4, width: width - 12, height: 100))
        var y: CGFloat = 8
        // "asks" is shown for a machine that runs.
        let entries = KarakosLogic.menuEntries(state: state == .asks ? .running : state, kind: place,
                                               restart: restart, asking: asking)
        for entry in entries {
            switch entry {
            case .status(let text):
                let line = makeWrappingLabel(text, font: .systemFont(ofSize: 12), color: .secondaryLabelColor, width: card.bounds.width - 24)
                line.frame.origin = NSPoint(x: 12, y: y)
                card.addSubview(line)
                y = line.frame.maxY + 6
            case .separator:
                card.addSubview(LineView(frame: NSRect(x: 12, y: y, width: card.bounds.width - 24, height: 1)))
                y += 7
            case .item(let title, let action, let enabled):
                let label = NSTextField(labelWithString: title)
                let weight: NSFont.Weight = action == .answer ? .bold : (action == .primary ? .medium : .regular)
                label.font = .systemFont(ofSize: 13, weight: weight)
                label.textColor = enabled ? .labelColor : .tertiaryLabelColor
                label.frame = NSRect(x: 12, y: y, width: card.bounds.width - 24, height: 18)
                card.addSubview(label)
                y += itemH
            }
        }
        card.frame.size.height = y + 4
        card.wantsLayer = true
        card.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        card.layer?.cornerRadius = 8
        card.layer?.borderWidth = 1
        card.layer?.borderColor = NSColor.separatorColor.cgColor

        let canvas = FlippedView(frame: NSRect(x: 0, y: 0, width: width, height: card.frame.maxY + 6))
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
