import AppKit
import ServiceManagement

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var windowController: MainWindowController?
    private var statusItem: NSStatusItem?
    private let runner = ScriptRunner()
    /// Which installation every script call below is about.
    private var kind: InstallKind = .vm
    private static let kindKey = "installKind"
    private static let localArgumentsKey = "localCreateArguments"

    private var setupPollTimer: Timer?
    private var menuPollTimer: Timer?
    private var lastStatus: VMStatus = VMStatus.example
    private var dashboardUnreachableSince: Date?
    private var currentMenuState: MenuBarState = .stopped
    private var cancelledByUser = false
    private var retry: (() -> Void)?
    private var lastCreateArguments: [String]?
    /// The change to the shared folders that runs now. Its script has its own
    /// runner, so that quitting the app does not stop it half way.
    private var restart: FolderChange?
    private let applyRunner = ScriptRunner()
    /// "Stop sharing" from the dashboard runs apart from the changes made here.
    private let stopsRunner = ScriptRunner()
    private var stopping = false
    /// The folder requests that wait, as the last fetch found them.
    private var requests: [FolderRequest] = []
    private var pollCount = 0
    private var fetching = false
    private var fetchAgain: [(FolderRequests?) -> Void] = []
    /// An answer is being given: by a button here, or from another device.
    private let gate = AnswerGate()
    /// Answering from another device: its windows, its server, its devices.
    private var approval: ApprovalSetupController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let wc = MainWindowController()
        windowController = wc
        approval = ApprovalSetupController(host: self, window: wc) { [weak self] in self?.present() }
        wireCallbacks(wc)
        setupMenuBar()

        let os = ProcessInfo.processInfo.operatingSystemVersion
        let versionText = KarakosLogic.macOSVersionString(major: os.majorVersion, minor: os.minorVersion, patch: os.patchVersion)
        if !KarakosLogic.isSupportedMacOS(major: os.majorVersion) {
            wc.configure(from: VMStatus.example, macOSVersion: versionText)
            wc.showState(.unsupported, animate: false)
            present()
            return
        }

        refreshStatusAndRoute(macOSVersion: versionText, quiet: Self.launchedAtLogin())
        startMenuPolling()
    }

    /// Opened again while it runs: the same as opening it.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag && restart != nil {
            windowController?.showState(.restarting, animate: false)
            present()
        } else if !flag {
            refreshStatusAndRoute(macOSVersion: currentMacOSVersion())
        }
        return true
    }

    private static func launchedAtLogin() -> Bool {
        let event = NSAppleEventManager.shared().currentAppleEvent
        return event?.eventID == kAEOpenApplication
            && event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
    }

    static func makeMainMenu() -> NSMenu {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit Karakos", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)
        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)
        let windowItem = NSMenuItem()
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowItem.submenu = windowMenu
        main.addItem(windowItem)
        return main
    }

    private func present() {
        NSApp.setActivationPolicy(.regular)
        windowController?.showWindow(nil)
        windowController?.window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func fail(_ message: String?, retry: @escaping () -> Void) {
        self.retry = retry
        windowController?.showFailure(scriptMessage: message)
        present()
    }

    /// The menu bar icon comes back at the next login. The machine itself has its own launch agent.
    private func setLoginItem(_ on: Bool) {
        let service = SMAppService.mainApp
        do {
            if on, service.status != .enabled {
                try service.register()
            } else if !on, service.status == .enabled {
                try service.unregister()
            }
        } catch {
            NSLog("Login item: \(error.localizedDescription)")
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        // Keep running when the menu bar icon is active and setup is done.
        false
    }

    func applicationWillTerminate(_ notification: Notification) {
        setupPollTimer?.invalidate()
        menuPollTimer?.invalidate()
        approval?.quit()
        runner.cancel()
    }

    private func wireCallbacks(_ wc: MainWindowController) {
        wc.onInstall = { [weak self] kind, memory, disk, cpus, lan, folders, shared in
            self?.startInstall(kind: kind, memory: memory, disk: disk, cpus: cpus, lan: lan, folders: folders, shared: shared)
        }
        wc.onShowFolders = { [weak self] in
            self?.showInstallFolders()
        }
        wc.onAddFolders = { [weak self] in
            self?.chooseFolders()
        }
        wc.onRemoveFolder = { [weak self] row in
            self?.removeFolder(row)
        }
        wc.onFolderLevel = { [weak self] row, level in
            self?.setFolderLevel(row, level)
        }
        wc.onRestartNow = { [weak self] in
            self?.applyRunner.signal(SIGUSR1)
        }
        wc.onAnswer = { [weak self] id in
            self?.showRequest(id)
        }
        wc.onChooseForRequest = { [weak self] in
            self?.chooseForRequest()
        }
        wc.onAllowRequest = { [weak self] in
            self?.allowRequest()
        }
        wc.onRefuseRequest = { [weak self] in
            self?.refuseRequest()
        }
        wc.onApproval = { [weak self] action in
            self?.approval?.act(action)
        }
        wc.onLeaveApproval = { [weak self] state in
            self?.approval?.left(state)
        }
        wc.onSomewhereElse = {
            if let page = Bundle.main.url(forResource: "somewhere-else", withExtension: "html") {
                NSWorkspace.shared.open(page)
            }
        }
        wc.onCancelInstall = { [weak self] in
            guard let self = self else { return }
            self.cancelledByUser = true
            self.runner.cancel()
            wc.showState(.whereToLive, animate: true)
        }
        wc.onOpenSetupAgain = { [weak self] in
            self?.openSetupURL()
        }
        wc.onOpenDashboard = { [weak self] in
            self?.openDashboardURL()
        }
        wc.onTryAgain = { [weak self] in
            self?.retry?()
        }
        wc.onCloseWindow = {
            NSApp.setActivationPolicy(.accessory)
        }
        wc.onOpenSystemSettings = {
            if let url = URL(string: "x-apple.systempreferences:com.apple.Software-Update-Settings.extension") {
                NSWorkspace.shared.open(url)
            }
        }
        wc.onUninstallConfirm = { [weak self] in
            self?.startUninstall()
        }
        wc.onQuit = {
            NSApp.terminate(nil)
        }
    }

    private func currentMacOSVersion() -> String {
        let os = ProcessInfo.processInfo.operatingSystemVersion
        return KarakosLogic.macOSVersionString(major: os.majorVersion, minor: os.minorVersion, patch: os.patchVersion)
    }

    private func refreshStatusAndRoute(macOSVersion: String, quiet: Bool = false) {
        let stored = UserDefaults.standard.string(forKey: Self.kindKey).flatMap(InstallKind.init(rawValue:))
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let vmResult = ScriptRunner.runSync(kind: .vm, arguments: ["status", "--json"])
            let localResult = ScriptRunner.runSync(kind: .local, arguments: ["status", "--json"])
            let vm = KarakosLogic.parseStatusJSON(vmResult.stdout)
            let local = KarakosLogic.parseStatusJSON(localResult.stdout)
            DispatchQueue.main.async {
                guard let self = self, let wc = self.windowController else { return }
                let found = KarakosLogic.installedKind(vm: vm, local: local, stored: stored)
                // Nothing found counts only when both scripts answered.
                let answer: VMStatus?
                if let found = found {
                    answer = found == .vm ? vm : local
                } else {
                    answer = (vm != nil && local != nil) ? vm : nil
                }
                guard let parsed = answer else {
                    if quiet { return }
                    let failed = vm == nil ? vmResult : localResult
                    wc.clearRawLines()
                    wc.appendRawLine(failed.stderr.isEmpty ? "status: code \(failed.code)" : failed.stderr)
                    self.fail(Copy.noStatus) { [weak self] in
                        self?.refreshStatusAndRoute(macOSVersion: macOSVersion)
                    }
                    return
                }
                let chosen = found ?? .vm
                if chosen != self.kind {
                    self.lastCreateArguments = nil
                }
                self.kind = chosen
                wc.kind = chosen
                self.lastStatus = parsed
                // The server of the page starts with the app.
                self.approval?.installation(chosen, parsed)
                if quiet {
                    // Opened by the login: the machine starts by itself, and the icon shows it.
                    self.updateMenuBarState(from: parsed, dashboardReachable: true)
                    return
                }
                wc.configure(from: parsed, macOSVersion: macOSVersion)

                let action = KarakosLogic.launchAction(from: parsed)
                switch action {
                case .showWindow(let state, let needsStart):
                    wc.showState(state, animate: false)
                    self.present()
                    if needsStart {
                        self.startVMInBackground {
                            self.openSetupURL()
                        }
                    } else if state == .browser {
                        self.openSetupURL()
                    }
                    if state == .browser {
                        self.startSetupPolling()
                    }
                case .openDashboardAndMenuBar(let needsStart):
                    if needsStart {
                        self.startVMInBackground {
                            self.openDashboardURL()
                        }
                    } else {
                        self.openDashboardURL()
                    }
                    self.updateMenuBarState(from: parsed, dashboardReachable: true)
                }
            }
        }
    }

    private func startInstall(kind: InstallKind, memory: Int, disk: Int, cpus: Int, lan: Bool, folders: [String], shared: [FolderRow]) {
        self.kind = kind
        UserDefaults.standard.set(kind.rawValue, forKey: Self.kindKey)
        switch kind {
        case .vm:
            runCreate(KarakosLogic.buildCreateArguments(memory: memory, disk: disk, cpus: cpus, lan: lan, folders: shared))
        case .local:
            let args = KarakosLogic.buildLocalCreateArguments(lan: lan, folders: folders)
            // Kept, so that a try after the app was closed asks for the same.
            UserDefaults.standard.set(args, forKey: Self.localArgumentsKey)
            runCreate(args)
        }
    }

    /// Goes on where an earlier run stopped: the script skips what is finished.
    private func resumeInstall() {
        let kept = kind == .local ? UserDefaults.standard.stringArray(forKey: Self.localArgumentsKey) : nil
        runCreate(lastCreateArguments ?? kept ?? ["create", "--progress-json"])
    }

    private func runCreate(_ args: [String]) {
        guard let wc = windowController else { return }
        lastCreateArguments = args
        cancelledByUser = false
        setupPollTimer?.invalidate()
        wc.kind = kind
        wc.beginProgress()

        var lastErrorText: String?

        runner.run(
            kind: kind,
            arguments: args,
            onLine: { [weak wc] line in
                guard let wc = wc else { return }
                wc.appendRawLine(line)
                if let event = KarakosLogic.parseProgressLine(line) {
                    wc.handleProgressEvent(event)
                    if event.status == .failed {
                        lastErrorText = event.text
                    }
                }
            },
            onExit: { [weak self] code in
                guard let self = self, let wc = self.windowController else { return }
                if self.cancelledByUser {
                    return
                }
                let nextState = KarakosLogic.stateFromExitCode(code, setupDone: false)
                if nextState == .browser {
                    wc.showState(.browser, animate: true)
                    if code == 7 {
                        wc.showNotice(Copy.folderFailed)
                    }
                    self.openSetupURL()
                    self.startSetupPolling()
                    self.updateMenuBarState(from: self.lastStatus, dashboardReachable: false)
                } else if code == 3 {
                    // A folder is refused: choose again.
                    self.lastCreateArguments = nil
                    self.fail(lastErrorText) { [weak self] in
                        self?.windowController?.showState(.folders, animate: true)
                        self?.showInstallFolders()
                    }
                } else if nextState == .unsupported {
                    wc.showState(.unsupported, animate: true)
                } else {
                    self.fail(lastErrorText) { [weak self] in self?.resumeInstall() }
                }
            }
        )
    }

    private func startUninstall() {
        guard let wc = windowController else { return }
        setupPollTimer?.invalidate()
        wc.clearRawLines()
        wc.kind = kind
        wc.showState(.removing, animate: true)
        setLoginItem(false)
        dropRequests()
        approval?.uninstalling()
        runner.run(
            kind: kind,
            arguments: KarakosLogic.buildUninstallArguments(),
            onLine: { [weak wc] line in
                wc?.appendRawLine(line)
            },
            onExit: { [weak self] code in
                guard let self = self, let wc = self.windowController else { return }
                if code == 0 {
                    UserDefaults.standard.removeObject(forKey: Self.kindKey)
                    UserDefaults.standard.removeObject(forKey: Self.localArgumentsKey)
                    self.statusItem?.isVisible = false
                    wc.showState(.gone, animate: true)
                } else {
                    self.approval?.uninstallFailed()
                    self.fail(Copy.uninstallFailed) { [weak self] in self?.startUninstall() }
                }
            }
        )
    }

    private func startSetupPolling() {
        setupPollTimer?.invalidate()
        setupPollTimer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            let kind = self.kind
            DispatchQueue.global(qos: .utility).async {
                let res = ScriptRunner.runSync(kind: kind, arguments: ["status", "--json"])
                guard let st = KarakosLogic.parseStatusJSON(res.stdout) else { return }
                DispatchQueue.main.async {
                    self.lastStatus = st
                    if st.setupDone {
                        self.setupPollTimer?.invalidate()
                        self.setupPollTimer = nil
                        self.approval?.installation(kind, st)
                        self.windowController?.showState(.done, animate: true)
                        self.present()
                        self.setLoginItem(true)
                        self.updateMenuBarState(from: st, dashboardReachable: true)
                    }
                }
            }
        }
    }

    private func startVMInBackground(then done: @escaping () -> Void) {
        let kind = self.kind
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let res = ScriptRunner.runSync(kind: kind, arguments: ["start"], timeout: 600)
            DispatchQueue.main.async { [weak self] in
                guard let self = self else { return }
                if res.code == 0 || res.code == 7 {
                    self.approval?.machineStarts()
                    done()
                    if res.code == 7 {
                        self.present()
                        self.windowController?.showNotice(Copy.folderFailed)
                    }
                    return
                }
                self.windowController?.clearRawLines()
                self.windowController?.appendRawLine(res.stderr)
                if kind == .local && !self.lastStatus.setupDone {
                    // An installation that stopped before its setup page: finish it.
                    self.setupPollTimer?.invalidate()
                    self.fail(Copy.setupPageMissing) { [weak self] in self?.resumeInstall() }
                    return
                }
                self.fail(Copy.startFailed) { [weak self] in
                    self?.windowController?.window?.close()
                    self?.startVMInBackground(then: done)
                }
            }
        }
    }

    private func openSetupURL() {
        let kind = self.kind
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let res = ScriptRunner.runSync(kind: kind, arguments: ["setup-url"], timeout: 30)
            let urlStr = res.stdout.trimmingCharacters(in: .whitespacesAndNewlines)
            let url = KarakosLogic.safeWebURL(from: urlStr)
            DispatchQueue.main.async { [weak self] in
                guard let self = self else { return }
                if let url = url {
                    NSWorkspace.shared.open(url)
                } else if !self.lastStatus.setupDone {
                    // An installation that stopped half way has a machine and no setup page.
                    self.setupPollTimer?.invalidate()
                    self.windowController?.clearRawLines()
                    self.fail(Copy.setupPageMissing) { [weak self] in self?.resumeInstall() }
                }
            }
        }
    }

    private func openDashboardURL() {
        let candidate = lastStatus.dashboardURL
        if let url = KarakosLogic.safeWebURL(from: candidate) {
            NSWorkspace.shared.open(url)
            return
        }
        let kind = self.kind
        DispatchQueue.global(qos: .userInitiated).async {
            let res = ScriptRunner.runSync(kind: kind, arguments: ["url"], timeout: 15)
            guard let url = KarakosLogic.safeWebURL(from: res.stdout) else { return }
            DispatchQueue.main.async {
                NSWorkspace.shared.open(url)
            }
        }
    }

    // MARK: - Menu Bar

    private func setupMenuBar() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem = item
        item.isVisible = false  // Nothing to show before there is a machine.
        applyMenuBar(state: .stopped)
    }

    private func startMenuPolling() {
        menuPollTimer?.invalidate()
        menuPollTimer = Timer.scheduledTimer(withTimeInterval: 10.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            self.pollCount += 1
            // Folder requests every third time.
            self.pollMenuStatus(andRequests: self.pollCount % 3 == 0)
        }
    }

    private func pollMenuStatus(andRequests: Bool = false) {
        let kind = self.kind
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self = self else { return }
            let res = ScriptRunner.runSync(kind: kind, arguments: ["status", "--json"], timeout: 10)
            guard let st = KarakosLogic.parseStatusJSON(res.stdout) else { return }

            var reachable = true
            if st.state == "running" && st.setupDone, let url = KarakosLogic.safeWebURL(from: st.dashboardURL) {
                reachable = self.pingDashboard(url: url)
            }

            DispatchQueue.main.async {
                self.lastStatus = st
                self.approval?.installation(kind, st)
                if st.state == "running" && st.setupDone {
                    if reachable {
                        self.dashboardUnreachableSince = nil
                    } else if self.dashboardUnreachableSince == nil {
                        self.dashboardUnreachableSince = Date()
                    }
                    let over30s = self.dashboardUnreachableSince.map { Date().timeIntervalSince($0) >= 30.0 } ?? false
                    self.updateMenuBarState(from: st, dashboardReachable: !over30s)
                } else {
                    self.dashboardUnreachableSince = nil
                    self.updateMenuBarState(from: st, dashboardReachable: false)
                }
                if kind != .vm || st.state != "running" || !st.setupDone {
                    self.dropRequests()
                } else if andRequests && self.restart == nil && !self.stopping && !self.fetching {
                    self.fetchRequests()
                }
            }
        }
    }

    private func pingDashboard(url: URL) -> Bool {
        var request = URLRequest(url: url)
        request.httpMethod = "HEAD"
        request.timeoutInterval = 3.0
        let sem = DispatchSemaphore(value: 0)
        var ok = false
        URLSession.shared.dataTask(with: request) { _, response, _ in
            if let http = response as? HTTPURLResponse, http.statusCode > 0 {
                ok = true
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 4.0)
        return ok
    }

    // MARK: - Shared folders

    private func loadShared(_ done: @escaping ([SharedFolder]) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let res = ScriptRunner.runSync(kind: .vm, arguments: KarakosLogic.folderListArguments(), timeout: 30)
            let list = KarakosLogic.parseFolderList(res.stdout) ?? []
            DispatchQueue.main.async {
                done(list)
            }
        }
    }

    private func loadFolders(_ done: @escaping ([FolderRow]) -> Void) {
        loadShared { done($0.map(FolderRow.init)) }
    }

    /// An earlier try may have left a list; the folders chosen since stay.
    private func showInstallFolders() {
        loadFolders { [weak self] listed in
            guard let wc = self?.windowController else { return }
            let chosen = wc.folderRows.filter { row in
                row.id == nil && !listed.contains { $0.path == row.path }
            }
            wc.setFolderRows(listed + chosen)
        }
    }

    private func showManage(then: (() -> Void)? = nil) {
        loadFolders { [weak self] rows in
            guard let self = self, let wc = self.windowController else { return }
            wc.kind = self.kind
            wc.setAskRows(self.askRows())
            wc.setFolderRows(rows)
            wc.showState(.manage, animate: false)
            self.present()
            then?()
        }
    }

    /// `chosen` are folders that passed the check before "Choose another".
    private func chooseFolders(keeping chosen: [String] = []) {
        guard let win = windowController?.window else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = true
        panel.canCreateDirectories = false
        panel.beginSheetModal(for: win) { [weak self] response in
            let paths = response == .OK ? panel.urls.map(\.path) : []
            // After the panel is gone, or the next sheet cannot open.
            DispatchQueue.main.async {
                self?.checkFolders(paths, keeping: chosen)
            }
        }
    }

    /// The script holds the rules: ask it about each folder.
    private func checkFolders(_ paths: [String], keeping chosen: [String]) {
        guard let wc = windowController else { return }
        let installing = wc.currentState == .folders
        let unlisted = installing ? wc.folderRows.filter { $0.id == nil }.map(\.path) : []
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var accepted = chosen
            var refusal: String?
            for path in paths {
                let res = ScriptRunner.runSync(
                    kind: .vm,
                    arguments: KarakosLogic.folderCheckArguments(path: path, others: unlisted + accepted),
                    timeout: 30
                )
                if res.code == 0 {
                    accepted.append(path)
                } else if refusal == nil {
                    refusal = KarakosLogic.refusalText(res.stderr)
                }
            }
            DispatchQueue.main.async {
                guard let self = self, let wc = self.windowController else { return }
                let go = { self.takeFolders(accepted, installing: installing) }
                guard let text = refusal else {
                    go()
                    return
                }
                wc.ask(Copy.blockedHeading, text: text, confirm: Copy.chooseAnotherButton, cancel: Copy.cancelButton) { again in
                    DispatchQueue.main.async {
                        if again {
                            self.chooseFolders(keeping: accepted)
                        } else {
                            go()
                        }
                    }
                }
            }
        }
    }

    private func takeFolders(_ paths: [String], installing: Bool) {
        guard let wc = windowController, !paths.isEmpty else { return }
        let names = paths.map { ($0 as NSString).lastPathComponent }
        if installing {
            let added = zip(names, paths).map { FolderRow(name: $0.0, path: $0.1) }
            wc.setFolderRows(wc.folderRows + added)
            return
        }
        wc.ask(Copy.restartHeading, text: Copy.restartBody, confirm: Copy.restartButton, cancel: Copy.cancelButton) { [weak self] yes in
            if yes {
                self?.applyChange(.add(names), first: paths.map { KarakosLogic.folderAddArguments(path: $0, level: .look) })
            }
        }
    }

    private func removeFolder(_ row: Int) {
        guard let wc = windowController, wc.folderRows.indices.contains(row) else { return }
        let folder = wc.folderRows[row]
        if wc.currentState == .folders {
            var rows = wc.folderRows
            rows.remove(at: row)
            wc.setFolderRows(rows)
            if let id = folder.id {
                runListChange(KarakosLogic.folderRemoveArguments(id: id))
            }
            return
        }
        guard let id = folder.id else { return }
        wc.ask(Copy.removeHeading(folder.name), text: Copy.removeBody, confirm: Copy.stopSharingButton,
               cancel: Copy.keepButton, destructive: true) { [weak self] yes in
            if yes {
                self?.applyChange(.remove(folder.name), first: [KarakosLogic.folderRemoveArguments(id: id)])
            }
        }
    }

    private func setFolderLevel(_ row: Int, _ level: FolderLevel) {
        guard let wc = windowController, wc.folderRows.indices.contains(row) else { return }
        let folder = wc.folderRows[row]
        if wc.currentState == .folders {
            var rows = wc.folderRows
            rows[row].level = level
            wc.setFolderRows(rows)
            if let id = folder.id {
                runListChange(KarakosLogic.folderSetArguments(id: id, level: level))
            }
            return
        }
        guard let id = folder.id else { return }
        let change: FolderChange = level == .change ? .raise(folder.name) : .lower(folder.name)
        let text = level == .change ? Copy.restartBody : Copy.lowerBody
        wc.ask(Copy.restartHeading, text: text, confirm: Copy.restartButton, cancel: Copy.cancelButton) { [weak self] yes in
            if yes {
                self?.applyChange(change, first: [KarakosLogic.folderSetArguments(id: id, level: level)])
            } else {
                // Put the pop-up back.
                wc.setFolderRows(wc.folderRows)
            }
        }
    }

    private func runListChange(_ arguments: [String]) {
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let res = ScriptRunner.runSync(kind: .vm, arguments: arguments, timeout: 30)
            guard res.code != 0 else { return }
            DispatchQueue.main.async {
                self?.windowController?.showNotice(res.stderr.trimmingCharacters(in: .whitespacesAndNewlines))
                self?.showInstallFolders()
            }
        }
    }

    /// Changes the list, then makes the machine match it.
    private func applyChange(_ change: FolderChange, first: [[String]]) {
        guard let wc = windowController, restart == nil else { return }
        restart = change
        applyMenuBar(state: currentMenuState)
        wc.clearRawLines()
        wc.beginRestart(change)
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var refused: String?
            for arguments in first {
                let res = ScriptRunner.runSync(kind: .vm, arguments: arguments, timeout: 30)
                if res.code != 0 {
                    refused = res.stderr.trimmingCharacters(in: .whitespacesAndNewlines)
                }
            }
            DispatchQueue.main.async {
                self?.runApply(change, refused: refused)
            }
        }
    }

    private func runApply(_ change: FolderChange, refused: String?, progress: ((ProgressEvent) -> Void)? = nil,
                          then: ((Int32) -> Void)? = nil) {
        var failure: String?
        var notes: [String] = []
        applyRunner.run(
            kind: .vm,
            arguments: KarakosLogic.folderApplyArguments(for: change),
            onLine: { [weak self] line in
                self?.windowController?.appendRawLine(line)
                if line.hasPrefix("Warning: ") {
                    let note = String(line.dropFirst("Warning: ".count))
                    if !notes.contains(note) { notes.append(note) }
                }
                guard let event = KarakosLogic.parseProgressLine(line) else { return }
                if event.status == .failed {
                    failure = event.text
                } else if event.step == "check" {
                    notes.append(event.text)
                }
                progress?(event)
                self?.windowController?.handleRestartEvent(event)
            },
            onExit: { [weak self] code in
                guard let self = self else { return }
                self.restart = nil
                self.approval?.machineStarts()
                self.applyMenuBar(state: self.currentMenuState)
                then?(code)
                self.pollMenuStatus()
                // A window that was closed stays closed unless something went wrong.
                let watching = self.windowController?.currentState == .restarting
                    && self.windowController?.window?.isVisible == true
                let message = code == 0 ? refused : (failure ?? Copy.startFailed)
                guard watching || message != nil else { return }
                self.showManage {
                    if let message = message {
                        self.windowController?.showNotice(message, text: notes.joined(separator: "\n"))
                    }
                }
            }
        )
    }

    // MARK: - Folder requests
    //
    // The texts of a request come from the virtual machine. They are only shown
    // (cleaned by KarakosLogic.parseFolderRequests); the folder is always chosen
    // by the person in the file panel, and only its id from the Mac's own list
    // goes into an answer.

    /// Never two fetches at the same time. `done` gets nil when the fetch failed,
    /// which changes nothing on the screen.
    private func fetchRequests(then done: ((FolderRequests?) -> Void)? = nil) {
        if fetching {
            // Its answer may be older than the question: fetch once more after it.
            if let done = done { fetchAgain.append(done) }
            return
        }
        fetching = true
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let res = ScriptRunner.runSync(kind: .vm, arguments: KarakosLogic.folderRequestsArguments(), timeout: 90)
            let failed = res.code != 0 || KarakosLogic.folderRequestsUnanswered(res.stderr)
            let found = failed ? nil : KarakosLogic.parseFolderRequests(res.stdout)
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.fetching = false
                if let found = found { self.takeRequests(found) }
                done?(found)
                let waiting = self.fetchAgain
                self.fetchAgain = []
                if !waiting.isEmpty {
                    self.fetchRequests { again in waiting.forEach { $0(again) } }
                }
            }
        }
    }

    private func takeRequests(_ found: FolderRequests) {
        guard kind == .vm, let wc = windowController else { return }
        setRequests(found.requests)
        if let id = wc.requestForm?.request.id, !gate.busy {
            let ended = !found.requests.contains { $0.id == id }
            wc.updateRequest(id) { $0.ended = ended }
        }
        if !found.stops.isEmpty {
            carryOutStops(found.stops)
        }
    }

    private func setRequests(_ new: [FolderRequest]) {
        guard new != requests else { return }
        requests = new
        applyMenuBar(state: currentMenuState)
        windowController?.setAskRows(askRows())
    }

    private func dropRequests() {
        setRequests([])
    }

    private func askRows() -> [AskRow] {
        let formatter = RelativeDateTimeFormatter()
        formatter.locale = Locale(identifier: "en_US")
        formatter.dateTimeStyle = .named
        formatter.unitsStyle = .full
        let now = Date()
        return requests.map { request in
            // The machine's clock may be ahead: nothing was asked in the future.
            let since = request.askedAt.map { formatter.localizedString(for: min($0, now), relativeTo: now) } ?? ""
            return AskRow(id: request.id, title: KarakosLogic.askTitle(request), since: since)
        }
    }

    private func showRequest(_ id: String) {
        guard let wc = windowController, restart == nil,
              let request = requests.first(where: { $0.id == id }) else { return }
        // A choice made before the window was closed stays.
        if let form = wc.requestForm, form.request == request, !form.ended {
            wc.showState(.request, animate: false)
        } else {
            wc.showRequest(RequestForm(request))
        }
        present()
    }

    private func chooseForRequest() {
        guard let wc = windowController, let win = wc.window, let form = wc.requestForm else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = false
        panel.message = Copy.panelMessage(form.request.agent, folder: form.request.folder)
        let id = form.request.id
        panel.beginSheetModal(for: win) { [weak self] response in
            guard response == .OK, let path = panel.urls.first?.path else { return }
            // After the panel is gone, or the next sheet cannot open.
            DispatchQueue.main.async {
                self?.takeChoice(path, for: id)
            }
        }
    }

    /// A folder that is listed already is taken as it is; any other has to pass
    /// the script's check.
    private func takeChoice(_ path: String, for id: String) {
        loadShared { [weak self] list in
            let real = ApprovalPaths.real(path) ?? path
            if let listed = KarakosLogic.listedFolder(at: real, in: list, same: ApprovalPaths.sameFile) {
                let chosen = ChosenFolder(name: listed.name, path: listed.path, listed: listed)
                self?.windowController?.updateRequest(id) { $0.chosen = chosen }
                return
            }
            DispatchQueue.global(qos: .userInitiated).async {
                let res = ScriptRunner.runSync(kind: .vm, arguments: KarakosLogic.folderCheckArguments(path: real, others: []),
                                               timeout: 30)
                DispatchQueue.main.async {
                    guard let self = self, let wc = self.windowController, wc.requestForm?.request.id == id else { return }
                    if res.code == 0 {
                        let chosen = ChosenFolder(name: (real as NSString).lastPathComponent, path: real)
                        wc.updateRequest(id) { $0.chosen = chosen }
                        return
                    }
                    wc.ask(Copy.blockedHeading, text: KarakosLogic.refusalText(res.stderr),
                           confirm: Copy.chooseAnotherButton, cancel: Copy.cancelButton) { again in
                        if again {
                            DispatchQueue.main.async { self.chooseForRequest() }
                        }
                    }
                }
            }
        }
    }

    /// The answer ended without a change, or is written down.
    private func answerDone(_ id: String) {
        gate.release(id)
        windowController?.updateRequest(id) { $0.busy = false }
    }

    private func answerSettled(_ id: String) {
        gate.settle(id)
        windowController?.updateRequest(id) { $0.busy = false }
    }

    /// An answered request leaves the menu. True when the window holds it.
    @discardableResult
    private func forgetRequest(_ id: String) -> Bool {
        let held = windowController?.requestForm?.request.id == id
        if held { windowController?.clearRequest() }
        setRequests(requests.filter { $0.id != id })
        return held
    }

    private func closeAnswered(_ id: String) {
        let shown = windowController?.currentState == .request
        if forgetRequest(id) && shown {
            windowController?.window?.close()
        }
    }

    /// Runs one call of the script away from the main thread.
    private func script(_ arguments: [String], then done: @escaping (Int32, String, String) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let res = ScriptRunner.runSync(kind: .vm, arguments: arguments, timeout: 60)
            DispatchQueue.main.async {
                done(res.code, res.stdout.trimmingCharacters(in: .whitespacesAndNewlines),
                     res.stderr.trimmingCharacters(in: .whitespacesAndNewlines))
            }
        }
    }

    /// Where an answer comes from. It changes what is shown here, not what is done.
    private enum AnswerSource {
        case here
        case device
    }

    private func claim(_ id: String, level: FolderLevel, allowed: Bool, by device: String?) -> AnswerStart {
        gate.claim(AnsweredRequest(id: id, by: device, at: Date(), allowed: allowed, level: level))
    }

    private func refuseRequest() {
        guard let wc = windowController, let form = wc.requestForm, form.canRefuse else { return }
        let id = form.request.id
        guard case .started = claim(id, level: form.level, allowed: false, by: nil) else { return }
        wc.updateRequest(id) { $0.busy = true }
        refuse(form.request, from: .here) { _ in }
    }

    /// "Refuse", claimed already.
    private func refuse(_ request: FolderRequest, from source: AnswerSource, done: @escaping (AnswerStart) -> Void) {
        let id = request.id
        script(KarakosLogic.folderSettleArguments(id: id, answer: .refused)) { [weak self] code, _, error in
            guard let self = self else { return }
            guard code == 0 else {
                self.answerDone(id)
                if source == .here { self.windowController?.showNotice(error) }
                return done(.failed(error))
            }
            self.answerSettled(id)
            self.closeAnswered(id)
            done(.started)
        }
    }

    private func allowRequest() {
        guard let wc = windowController, let form = wc.requestForm, form.canAllow else { return }
        if restart != nil {
            wc.showState(.restarting, animate: false)
            return
        }
        let id = form.request.id
        guard case .started = claim(id, level: form.level, allowed: true, by: nil) else { return }
        wc.updateRequest(id) { $0.busy = true }
        allow(form, from: .here)
    }

    /// "Allow and restart", claimed already: for the button here and for another
    /// device alike.
    private func allow(_ form: RequestForm, from source: AnswerSource) {
        let id = form.request.id
        gate.report(AnswerStatus(request: id, agent: form.request.agent, folder: form.chosen?.name ?? "",
                                 level: form.level, phase: .working))
        // It may have been refused in the dashboard, or ended, since the window
        // opened. A fetch that fails does not stop what the person decided.
        fetchRequests { [weak self] found in
            guard let self = self else { return }
            if let found = found, !found.requests.contains(where: { $0.id == id }) {
                self.answerDone(id)
                self.gate.move(id, to: .ended)
                self.windowController?.updateRequest(id) { $0.ended = true }
                return
            }
            self.grant(form, from: source)
        }
    }

    private func grant(_ form: RequestForm, from source: AnswerSource) {
        let id = form.request.id
        guard let chosen = form.chosen, let shown = form.grant else {
            gate.move(id, to: .failed)
            return answerDone(id)
        }
        // The list as it is now, not as it was at the choice.
        loadShared { [weak self] list in
            guard let self = self else { return }
            let listed = KarakosLogic.listedFolder(at: chosen.path, in: list, same: ApprovalPaths.sameFile)
            let grant = KarakosLogic.folderGrant(listed: listed, level: form.level)
            // Only what the button said: otherwise show it again.
            guard grant.restarts == shown.restarts, self.restart == nil else {
                self.answerDone(id)
                self.gate.move(id, to: .failed)
                let now = ChosenFolder(name: chosen.name, path: chosen.path, listed: listed)
                if source == .here { self.windowController?.updateRequest(id) { $0.chosen = now } }
                return
            }
            if case .shared(let folderID) = grant {
                self.script(KarakosLogic.folderSettleArguments(id: id, answer: .allowed(folderID: folderID, later: false))) { code, _, error in
                    guard code == 0 else {
                        self.answerDone(id)
                        self.gate.move(id, to: .failed)
                        if source == .here { self.windowController?.showNotice(error) }
                        return
                    }
                    self.answerSettled(id)
                    self.gate.move(id, to: .done)
                    self.closeAnswered(id)
                }
                return
            }
            self.restartForRequest(form, chosen: chosen, grant: grant, from: source)
        }
    }

    /// Adds or raises the folder, writes the answer down, and restarts. The
    /// answer is written first: the app may be gone when the restart ends.
    private func restartForRequest(_ form: RequestForm, chosen: ChosenFolder, grant: FolderGrant,
                                   from source: AnswerSource) {
        let id = form.request.id
        guard let wc = windowController else {
            gate.move(id, to: .failed)
            return answerDone(id)
        }
        let change = FolderChange.add([chosen.name])
        restart = change
        applyMenuBar(state: currentMenuState)
        wc.clearRawLines()
        wc.prepareRestart(change, asker: form.request.agent)

        let fail: (String) -> Void = { [weak self] message in
            guard let self = self, let wc = self.windowController else { return }
            self.restart = nil
            self.applyMenuBar(state: self.currentMenuState)
            self.answerDone(id)
            self.gate.move(id, to: .failed)
            // For another device, a window here does not come to the front.
            guard source == .here || wc.window?.isVisible == true else { return }
            wc.showState(wc.requestForm == nil ? .manage : .request, animate: false)
            if source == .here { self.present() }
            wc.showNotice(message)
        }
        let apply: (String) -> Void = { [weak self] folderID in
            guard let self = self else { return }
            let later = KarakosLogic.folderSettleArguments(id: id, answer: .allowed(folderID: folderID, later: true))
            self.script(later) { code, _, error in
                guard code == 0, let wc = self.windowController else { return fail(error) }
                self.answerSettled(id)
                self.forgetRequest(id)
                wc.beginRestart(change, asker: form.request.agent)
                self.runApply(change, refused: nil, progress: { event in
                    if event.step == "restart" || (event.step == "idle" && event.status == .done) {
                        self.gate.move(id, to: .restarting)
                    }
                }) { code in
                    self.gate.move(id, to: code == 0 ? .done : .failed)
                    let answer: FolderAnswer = code == 0 ? .allowed(folderID: folderID, later: false) : .failed
                    self.script(KarakosLogic.folderSettleArguments(id: id, answer: answer)) { _, _, _ in }
                }
            }
        }

        switch grant {
        case .add:
            script(KarakosLogic.folderAddArguments(path: chosen.path, level: form.level)) { code, out, error in
                guard code == 0, KarakosLogic.isFolderID(out) else { return fail(KarakosLogic.refusalText(error)) }
                apply(out)
            }
        case .raise(let folderID):
            script(KarakosLogic.folderSetArguments(id: folderID, level: .change)) { code, _, error in
                guard code == 0 else { return fail(error) }
                apply(folderID)
            }
        case .apply(let folderID), .shared(let folderID):
            apply(folderID)
        }
    }

    /// "Stop sharing" was pressed in the dashboard. Nothing is asked here: the
    /// person confirmed it there, and it gives less access.
    private func carryOutStops(_ stops: [FolderStop]) {
        guard !stopping, !gate.busy, restart == nil else { return }
        stopping = true
        loadShared { [weak self] list in
            guard let self = self else { return }
            var ours = false
            var failure: String?
            // The menu shows a removal only when a folder is really taken away.
            let showRemoval: (String) -> Void = { name in
                guard !ours, self.restart == nil else { return }
                ours = true
                self.restart = .remove(name)
                self.windowController?.clearRawLines()
                self.windowController?.prepareRestart(.remove(name))
                self.applyMenuBar(state: self.currentMenuState)
            }
            if let folder = list.first(where: { folder in stops.contains { $0.mount == folder.mount } }) {
                showRemoval(folder.name)
            }
            self.stopsRunner.run(
                kind: .vm,
                arguments: KarakosLogic.folderStopsArguments(),
                onLine: { line in
                    if ours { self.windowController?.appendRawLine(line) }
                    guard let event = KarakosLogic.parseProgressLine(line) else { return }
                    if event.status == .failed {
                        failure = event.text
                    } else if event.step == "restart" {
                        showRemoval("")
                    }
                    if ours { self.windowController?.handleRestartEvent(event) }
                },
                onExit: { code in
                    self.stopping = false
                    if ours {
                        self.restart = nil
                        self.applyMenuBar(state: self.currentMenuState)
                        self.pollMenuStatus()
                    }
                    // The window does not come to the front; an open one is brought up to date.
                    guard let wc = self.windowController, wc.window?.isVisible == true,
                          wc.currentState == .manage || wc.currentState == .restarting else { return }
                    self.loadFolders { rows in
                        wc.setFolderRows(rows)
                        wc.showState(.manage, animate: false)
                        if code != 0 {
                            wc.showNotice(failure ?? Copy.startFailed)
                        }
                    }
                }
            )
        }
    }

    private func updateMenuBarState(from status: VMStatus, dashboardReachable: Bool) {
        statusItem?.isVisible = status.state != "absent"
        let next = KarakosLogic.menuBarState(from: status, dashboardReachable: dashboardReachable)
        if next != currentMenuState {
            applyMenuBar(state: next)
        }
    }

    private func applyMenuBar(state: MenuBarState) {
        currentMenuState = state
        guard let item = statusItem else { return }
        let asking = requests.first?.agent
        let shown = KarakosLogic.menuShown(state: state, kind: kind, restart: restart, asking: asking)
        let entries = KarakosLogic.menuEntries(state: state, kind: kind, restart: restart, asking: asking)
        if let button = item.button {
            button.image = MenuBarIcon.image(for: shown)
            if case .status(let line) = entries.first {
                button.toolTip = line
                button.setAccessibilityLabel(line)
            }
        }

        let menu = NSMenu()
        menu.autoenablesItems = false
        for entry in entries {
            switch entry {
            case .status(let line):
                let status = NSMenuItem(title: line, action: nil, keyEquivalent: "")
                status.isEnabled = false
                menu.addItem(status)
            case .separator:
                menu.addItem(.separator())
            case .item(let title, let action, let enabled):
                let selector: Selector
                switch action {
                case .primary: selector = #selector(menuPrimaryClicked)
                case .answer: selector = #selector(menuAnswerClicked)
                case .dashboard: selector = #selector(menuDashboardClicked)
                case .sharedFolders: selector = #selector(menuFoldersClicked)
                case .answerElsewhere: selector = #selector(menuElsewhereClicked)
                case .start: selector = #selector(menuStartClicked)
                case .stop: selector = #selector(menuStopClicked)
                case .uninstall: selector = #selector(menuUninstallClicked)
                case .quit: selector = #selector(menuQuitClicked)
                }
                let menuItem = NSMenuItem(title: title, action: selector, keyEquivalent: "")
                menuItem.target = self
                menuItem.isEnabled = enabled
                if action == .answer {
                    let bold = NSFont.boldSystemFont(ofSize: NSFont.menuFont(ofSize: 0).pointSize)
                    menuItem.attributedTitle = NSAttributedString(string: title, attributes: [.font: bold])
                }
                menu.addItem(menuItem)
            }
        }
        item.menu = menu
    }

    @objc private func menuFoldersClicked() {
        let now = windowController?.currentState
        if restart != nil {
            windowController?.showState(.restarting, animate: false)
            present()
        } else if now == .progress || now == .removing {
            present()
        } else {
            showManage()
        }
    }

    @objc private func menuElsewhereClicked() {
        let now = windowController?.currentState
        if restart != nil {
            windowController?.showState(.restarting, animate: false)
            present()
        } else if now == .progress || now == .removing {
            present()
        } else {
            approval?.open()
        }
    }

    @objc private func menuPrimaryClicked() {
        switch currentMenuState {
        case .running:
            openDashboardURL()
        case .setup:
            openSetupURL()
        case .trouble:
            pollMenuStatus()
        default:
            break
        }
    }

    @objc private func menuAnswerClicked() {
        let now = windowController?.currentState
        if now == .progress || now == .removing {
            present()
        } else if let first = requests.first {
            showRequest(first.id)
        }
    }

    @objc private func menuDashboardClicked() {
        openDashboardURL()
    }

    @objc private func menuStartClicked() {
        applyMenuBar(state: .starting)
        startVMInBackground { [weak self] in
            self?.pollMenuStatus()
        }
    }

    @objc private func menuStopClicked() {
        let kind = self.kind
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            _ = ScriptRunner.runSync(kind: kind, arguments: ["stop"], timeout: 60)
            DispatchQueue.main.async {
                self?.pollMenuStatus()
            }
        }
    }

    @objc private func menuUninstallClicked() {
        guard let wc = windowController else { return }
        wc.kind = kind
        wc.showState(.uninstall, animate: false)
        present()
    }

    @objc private func menuQuitClicked() {
        NSApp.terminate(nil)
    }
}

// MARK: - Answers from another device (ApprovalServer)

extension AppDelegate: ApprovalHost {
    var approvalRequests: [FolderRequest] { requests }
    var approvalGate: AnswerGate { gate }

    func approvalAllow(_ request: FolderRequest, folder: ChosenFolder, level: FolderLevel, by device: String,
                       done: @escaping (AnswerStart) -> Void) {
        // A change of the folders that runs goes first.
        guard restart == nil else { return done(.conflict(nil)) }
        let claimed = claim(request.id, level: level, allowed: true, by: device)
        guard case .started = claimed else { return done(claimed) }
        var form = RequestForm(request, chosen: folder)
        form.level = level
        windowController?.updateRequest(request.id) { $0.busy = true }
        allow(form, from: .device)
        done(.started)
    }

    func approvalRefuse(_ request: FolderRequest, by device: String, done: @escaping (AnswerStart) -> Void) {
        let claimed = claim(request.id, level: request.level, allowed: false, by: device)
        guard case .started = claimed else { return done(claimed) }
        windowController?.updateRequest(request.id) { $0.busy = true }
        refuse(request, from: .device, done: done)
    }
}
