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

    func applicationDidFinishLaunching(_ notification: Notification) {
        let wc = MainWindowController()
        windowController = wc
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
            self?.pollMenuStatus()
        }
    }

    private func pollMenuStatus() {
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

    private func loadFolders(_ done: @escaping ([FolderRow]) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let res = ScriptRunner.runSync(kind: .vm, arguments: KarakosLogic.folderListArguments(), timeout: 30)
            let list = KarakosLogic.parseFolderList(res.stdout) ?? []
            DispatchQueue.main.async {
                done(list.map(FolderRow.init))
            }
        }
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

    private func runApply(_ change: FolderChange, refused: String?) {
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
                self?.windowController?.handleRestartEvent(event)
            },
            onExit: { [weak self] code in
                guard let self = self else { return }
                self.restart = nil
                self.applyMenuBar(state: self.currentMenuState)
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
        let shown: MenuBarState = restart == nil ? state : .restarting
        let entries = KarakosLogic.menuEntries(state: state, kind: kind, restart: restart)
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
                case .sharedFolders: selector = #selector(menuFoldersClicked)
                case .start: selector = #selector(menuStartClicked)
                case .stop: selector = #selector(menuStopClicked)
                case .uninstall: selector = #selector(menuUninstallClicked)
                case .quit: selector = #selector(menuQuitClicked)
                }
                let menuItem = NSMenuItem(title: title, action: selector, keyEquivalent: "")
                menuItem.target = self
                menuItem.isEnabled = enabled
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
