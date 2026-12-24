import AppKit

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var windowController: MainWindowController?
    private var statusItem: NSStatusItem?
    private let runner = ScriptRunner()

    private var setupPollTimer: Timer?
    private var menuPollTimer: Timer?
    private var lastStatus: VMStatus = VMStatus.example
    private var dashboardUnreachableSince: Date?
    private var currentMenuState: MenuBarState = .stopped
    private var cancelledByUser = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let renderReq = KarakosLogic.cliRenderOptions(from: CommandLine.arguments) {
            let wc = MainWindowController()
            let ok = wc.renderState(renderReq.stateName, to: renderReq.outputPath)
            exit(ok ? 0 : 1)
        }

        let wc = MainWindowController()
        windowController = wc
        wireCallbacks(wc)
        setupMenuBar()

        let os = ProcessInfo.processInfo.operatingSystemVersion
        let versionText = KarakosLogic.macOSVersionString(major: os.majorVersion, minor: os.minorVersion, patch: os.patchVersion)
        if !KarakosLogic.isSupportedMacOS(major: os.majorVersion) {
            wc.configure(from: VMStatus.example, macOSVersion: versionText)
            wc.showState(.unsupported, animate: false)
            wc.showWindow(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }

        refreshStatusAndRoute(macOSVersion: versionText)
        startMenuPolling()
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
        wc.onInstall = { [weak self] memory, disk, cpus, lan in
            self?.startInstall(memory: memory, disk: disk, cpus: cpus, lan: lan)
        }
        wc.onCancelInstall = { [weak self] in
            guard let self = self else { return }
            self.cancelledByUser = true
            self.runner.cancel()
            wc.showState(.size, animate: true)
        }
        wc.onOpenSetupAgain = { [weak self] in
            self?.openSetupURL()
        }
        wc.onOpenDashboard = { [weak self] in
            self?.openDashboardURL()
        }
        wc.onTryAgain = { [weak self] in
            guard let self = self else { return }
            wc.showState(.size, animate: true)
            self.refreshStatusAndRoute(macOSVersion: self.currentMacOSVersion())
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

    private func refreshStatusAndRoute(macOSVersion: String) {
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let res = ScriptRunner.runSync(arguments: ["status", "--json"])
            let parsed = KarakosLogic.parseStatusJSON(res.stdout) ?? VMStatus.example
            DispatchQueue.main.async {
                guard let self = self, let wc = self.windowController else { return }
                self.lastStatus = parsed
                wc.configure(from: parsed, macOSVersion: macOSVersion)

                let action = KarakosLogic.launchAction(from: parsed)
                switch action {
                case .showWindow(let state, let needsStart):
                    wc.showState(state, animate: false)
                    wc.showWindow(nil)
                    NSApp.activate(ignoringOtherApps: true)
                    if needsStart {
                        self.startVMInBackground {
                            self.openSetupURL()
                        }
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

    private func startInstall(memory: Int, disk: Int, cpus: Int, lan: Bool) {
        guard let wc = windowController else { return }
        cancelledByUser = false
        wc.beginProgress()

        let args = KarakosLogic.buildCreateArguments(memory: memory, disk: disk, cpus: cpus, lan: lan)
        var lastErrorText: String?

        runner.run(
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
                    self.openSetupURL()
                    self.startSetupPolling()
                    self.updateMenuBarState(from: self.lastStatus, dashboardReachable: false)
                } else if nextState == .unsupported {
                    wc.showState(.unsupported, animate: true)
                } else {
                    wc.showFailure(scriptMessage: lastErrorText)
                }
            }
        )
    }

    private func startUninstall() {
        guard let wc = windowController else { return }
        wc.showState(.removing, animate: true)
        runner.run(
            arguments: KarakosLogic.buildUninstallArguments(),
            onLine: { [weak wc] line in
                wc?.appendRawLine(line)
            },
            onExit: { [weak self] code in
                guard let self = self, let wc = self.windowController else { return }
                if code == 0 {
                    wc.showState(.gone, animate: true)
                } else {
                    wc.showFailure(scriptMessage: "Uninstall did not finish. Try again.")
                }
            }
        )
    }

    private func startSetupPolling() {
        setupPollTimer?.invalidate()
        setupPollTimer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            DispatchQueue.global(qos: .utility).async {
                let res = ScriptRunner.runSync(arguments: ["status", "--json"])
                guard let st = KarakosLogic.parseStatusJSON(res.stdout) else { return }
                DispatchQueue.main.async {
                    self.lastStatus = st
                    if st.setupDone {
                        self.setupPollTimer?.invalidate()
                        self.setupPollTimer = nil
                        self.windowController?.showState(.done, animate: true)
                        self.windowController?.showWindow(nil)
                        NSApp.activate(ignoringOtherApps: true)
                        self.updateMenuBarState(from: st, dashboardReachable: true)
                    }
                }
            }
        }
    }

    private func startVMInBackground(then done: @escaping () -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            _ = ScriptRunner.runSync(arguments: ["start"], timeout: 120)
            DispatchQueue.main.async { done() }
        }
    }

    private func openSetupURL() {
        DispatchQueue.global(qos: .userInitiated).async {
            let res = ScriptRunner.runSync(arguments: ["setup-url"], timeout: 30)
            let urlStr = res.stdout.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let url = KarakosLogic.safeWebURL(from: urlStr) else { return }
            DispatchQueue.main.async {
                NSWorkspace.shared.open(url)
            }
        }
    }

    private func openDashboardURL() {
        let candidate = lastStatus.dashboardURL
        if let url = KarakosLogic.safeWebURL(from: candidate) {
            NSWorkspace.shared.open(url)
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            let res = ScriptRunner.runSync(arguments: ["url"], timeout: 15)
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
        applyMenuBar(state: .stopped)
    }

    private func startMenuPolling() {
        menuPollTimer?.invalidate()
        menuPollTimer = Timer.scheduledTimer(withTimeInterval: 10.0, repeats: true) { [weak self] _ in
            self?.pollMenuStatus()
        }
    }

    private func pollMenuStatus() {
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self = self else { return }
            let res = ScriptRunner.runSync(arguments: ["status", "--json"], timeout: 10)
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

    private func updateMenuBarState(from status: VMStatus, dashboardReachable: Bool) {
        let next = KarakosLogic.menuBarState(from: status, dashboardReachable: dashboardReachable)
        if next != currentMenuState {
            applyMenuBar(state: next)
        }
    }

    private func applyMenuBar(state: MenuBarState) {
        currentMenuState = state
        guard let item = statusItem else { return }
        if let button = item.button {
            button.image = MenuBarIcon.image(for: state)
            button.toolTip = Copy.menuStatusLine(for: state)
            button.setAccessibilityLabel(Copy.menuStatusLine(for: state))
        }

        let menu = NSMenu()
        let statusEntry = NSMenuItem(title: Copy.menuStatusLine(for: state), action: nil, keyEquivalent: "")
        statusEntry.isEnabled = false
        menu.addItem(statusEntry)

        if let primary = Copy.menuPrimaryAction(for: state) {
            let entry = NSMenuItem(title: primary, action: #selector(menuPrimaryClicked), keyEquivalent: "")
            entry.target = self
            menu.addItem(entry)
        }

        menu.addItem(.separator())

        if state == .stopped {
            let startEntry = NSMenuItem(title: Copy.menuStart, action: #selector(menuStartClicked), keyEquivalent: "")
            startEntry.target = self
            menu.addItem(startEntry)
        } else {
            let stopEntry = NSMenuItem(title: Copy.menuStop, action: #selector(menuStopClicked), keyEquivalent: "")
            stopEntry.target = self
            menu.addItem(stopEntry)
        }

        menu.addItem(.separator())

        let uninstallEntry = NSMenuItem(title: Copy.menuUninstall, action: #selector(menuUninstallClicked), keyEquivalent: "")
        uninstallEntry.target = self
        menu.addItem(uninstallEntry)

        let quitEntry = NSMenuItem(title: Copy.menuQuitIcon, action: #selector(menuQuitClicked), keyEquivalent: "")
        quitEntry.target = self
        menu.addItem(quitEntry)

        item.menu = menu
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
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            _ = ScriptRunner.runSync(arguments: ["stop"], timeout: 60)
            DispatchQueue.main.async {
                self?.pollMenuStatus()
            }
        }
    }

    @objc private func menuUninstallClicked() {
        guard let wc = windowController else { return }
        wc.showState(.uninstall, animate: false)
        wc.showWindow(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func menuQuitClicked() {
        NSApp.terminate(nil)
    }
}
