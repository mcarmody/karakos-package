import AppKit

/// Sets up approval from another device and keeps it running: the list of
/// devices, the web server, the windows and what the virtual machine is told.
/// All of it runs on the main queue. Virtual Machine only.
final class ApprovalSetupController {
    private weak var host: ApprovalHost?
    private weak var window: MainWindowController?
    private let present: () -> Void

    private var store: ApprovalStore?
    /// The list cannot be read. Tried again when the person opens the windows.
    private var damaged = false
    private var server: ApprovalServer?
    private var portFailed = false

    private var kind: InstallKind = .vm
    private var machine = "absent"
    private var setupDone = false
    private var removing = false
    private var addressWindowOpen = false

    private var codeTimer: Timer?
    private var devicesAtCode: Set<String> = []
    private let checker = AddressChecker()

    /// The address that the machine took last, which may be none; nil when it
    /// has to be told.
    private var told: String??
    private var telling = false
    private var starts = 0
    private var notBefore = Date.distantPast

    init(host: ApprovalHost, window: MainWindowController, present: @escaping () -> Void) {
        self.host = host
        self.window = window
        self.present = present
    }

    // MARK: What the app reports

    /// After every look at the installation.
    func installation(_ kind: InstallKind, _ status: VMStatus) {
        self.kind = kind
        machine = status.state
        setupDone = status.setupDone
        if status.state == "absent" { removing = false }
        if status.state != "running" { machineStarts() }
        sync()
        tell()
    }

    /// The machine starts, or started again: it is told the address once more.
    func machineStarts() {
        told = nil
        starts += 1
        notBefore = .distantPast
    }

    func uninstalling() {
        removing = true
        stopTimer()
        stopServer()
        store = nil
        damaged = false
        portFailed = false
        machineStarts()
    }

    func uninstallFailed() {
        removing = false
    }

    func quit() {
        stopTimer()
        stopServer()
    }

    /// The window left "phone" or "qr", or was closed there.
    func left(_ state: AppState) {
        switch state {
        case .phone:
            addressWindowOpen = false
            sync()
        case .qr:
            // The code shows only in the window: without it the code ends.
            stopTimer()
            server?.service.cancelInvite()
            window?.updateApproval { $0.invite = nil }
        default:
            break
        }
    }

    func act(_ action: ApprovalAction) {
        switch action {
        case .setUp: open()
        case .check: check()
        case .useAddress: useAddress()
        case .openGuide:
            if let url = URL(string: KarakosLogic.approveGuide) { NSWorkspace.shared.open(url) }
        case .cancelAddress:
            if store?.address != nil { showDevices() } else { window?.window?.close() }
        case .copyLink: copyLink()
        case .cancelCode: showDevices()
        case .newCode, .addDevice: showCode()
        case .changeAddress: showAddress()
        case .remove(let id): remove(id)
        case .done: window?.window?.close()
        }
    }

    /// "Answer from another device…" and "Set up…".
    func open() {
        guard kind == .vm else { return }
        damaged = false
        sync()
        loadStore()
        guard let store = store else { return showDamaged() }
        switch KarakosLogic.approvalWindow(hasAddress: store.address != nil, devices: store.devices.count,
                                           portFailed: portFailed) {
        case .devices: showDevices()
        case .qr: showCode()
        default: showAddress()
        }
    }

    // MARK: The server

    private func loadStore() {
        guard store == nil, !damaged else { return }
        do {
            store = try ApprovalStore(url: ApprovalServer.storeURL())
        } catch {
            damaged = true
            NSLog("Approval: the list of devices cannot be read")
        }
    }

    /// Starts or stops the server, as the address and the windows ask.
    private func sync() {
        guard kind == .vm, machine != "absent", !removing else { return stopServer() }
        loadStore()
        guard let store = store,
              KarakosLogic.approvalServerWanted(kind: kind, machine: machine, hasAddress: store.address != nil,
                                                settingUp: addressWindowOpen) else {
            return stopServer()
        }
        guard server == nil, let host = host else { return }
        var made: ApprovalServer?
        do {
            let new = ApprovalServer(store: store, actions: AppFolderActions(host: host),
                                     page: try ApprovalServer.bundledPage())
            made = new
            try new.start(settingUp: addressWindowOpen)
            server = new
            portFailed = false
        } catch {
            made?.stop()
            portFailed = true
            NSLog("Approval: the server did not start: %@", String(describing: error))
        }
    }

    private func stopServer() {
        server?.stop()
        server = nil
    }

    // MARK: The windows

    private func showDamaged() {
        let alert = NSAlert()
        alert.messageText = Copy.devicesDamagedHeading
        alert.informativeText = Copy.devicesDamagedText(ApprovalServer.storeURL().path)
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    private func showAddress() {
        guard let window = window, let store = store else { return }
        addressWindowOpen = true
        sync()
        var form = ApprovalForm()
        form.edit(store.address ?? "")
        form.address = store.address
        form.port = server == nil ? nil : store.port
        form.portFailed = portFailed
        window.showApproval(form, state: .phone)
        present()
    }

    private func check() {
        guard let window = window, let store = store else { return }
        sync()
        var form = window.approval
        form.port = server == nil ? nil : store.port
        form.portFailed = portFailed
        let started = portFailed ? nil : form.startCheck()
        window.updateApproval { $0 = form }
        guard let run = started else { return }
        let nonce = ApprovalStore.secureRandom(32)
        guard let url = KarakosLogic.checkURL(address: run.address, nonce: nonce) else { return }
        checker.check(url: url, key: store.checkKey, nonce: nonce) { [weak self] result in
            DispatchQueue.main.async {
                self?.window?.updateApproval { $0.finishCheck(result, of: run.address, run: run.run) }
            }
        }
    }

    private func useAddress() {
        guard let window = window, let store = store,
              window.approval.canContinue, let address = window.approval.checked else { return }
        guard store.wouldRemoveDevices(address: address) else { return keep(address) }
        window.ask(Copy.changeAddressHeading, text: Copy.changeAddressBody(store.devices.count),
                   confirm: Copy.changeAndRemoveButton, cancel: Copy.cancelButton, destructive: true) { [weak self] yes in
            // After the sheet is gone.
            if yes { DispatchQueue.main.async { self?.keep(address) } }
        }
    }

    private func keep(_ address: String) {
        guard let store = store else { return }
        do {
            try store.setAddress(address)
        } catch {
            window?.showNotice(Copy.deviceNotSaved)
            return
        }
        server?.service.cancelInvite()
        addressWindowOpen = false
        changed()
        sync()
        if store.devices.isEmpty { showCode() } else { showDevices() }
    }

    private func showCode() {
        guard let window = window, let store = store else { return }
        sync()
        // No port, so no code that would work: the list says why.
        guard let server = server, let link = server.service.newInvite() else { return showDevices() }
        devicesAtCode = Set(store.devices.map(\.id))
        var form = window.approval
        form.address = store.address
        form.invite = link
        window.showApproval(form, state: .qr)
        present()
        codeTimer?.invalidate()
        codeTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            self?.lookAtCode()
        }
    }

    private func stopTimer() {
        codeTimer?.invalidate()
        codeTimer = nil
    }

    /// A device was added, or the code has ended: after 10 minutes, or after too
    /// many wrong codes.
    private func lookAtCode() {
        guard let window = window, window.currentState == .qr, let store = store else { return stopTimer() }
        if store.devices.contains(where: { !devicesAtCode.contains($0.id) }) {
            stopTimer()
            changed()
            showDevices(front: false)
        } else if window.approval.invite != nil && server?.service.inviteActive != true {
            stopTimer()
            window.updateApproval { $0.invite = nil }
        }
    }

    private func copyLink() {
        guard let link = window?.approval.invite else { return }
        let board = NSPasteboard.general
        // Programs that keep a history of the clipboard leave this one out.
        let concealed = NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType")
        board.clearContents()
        board.declareTypes([.string, concealed], owner: nil)
        board.setString(link, forType: .string)
        board.setString("", forType: concealed)
    }

    private func showDevices(front: Bool = true) {
        guard let window = window, let store = store else { return }
        sync()
        var form = window.approval
        form.address = store.address
        form.devices = rows(store.devices)
        form.portFailed = portFailed
        form.invite = nil
        window.showApproval(form, state: .devices)
        if front { present() }
    }

    private func rows(_ devices: [ApprovalDevice]) -> [DeviceRow] {
        let day = DateFormatter()
        day.locale = Locale(identifier: "en_US")
        day.dateStyle = .medium
        day.timeStyle = .none
        let since = RelativeDateTimeFormatter()
        since.locale = Locale(identifier: "en_US")
        since.dateTimeStyle = .named
        since.unitsStyle = .full
        let now = Date()
        return devices.map { device in
            DeviceRow(id: device.id, name: device.name, added: day.string(from: device.added),
                      used: device.lastUsed.map { since.localizedString(for: min($0, now), relativeTo: now) })
        }
    }

    /// At once, without a question: it gives less access.
    private func remove(_ id: String) {
        guard let store = store else { return }
        do {
            try store.remove(id: id)
        } catch {
            window?.showNotice(Copy.deviceNotSaved)
            return
        }
        changed()
        let rows = self.rows(store.devices)
        window?.updateApproval { $0.devices = rows }
    }

    // MARK: The virtual machine

    /// The address or the devices changed.
    private func changed() {
        notBefore = .distantPast
        tell()
    }

    /// The card in Discord links to the address while a device could answer
    /// there. After a change, and once after each start of the machine; what did
    /// not arrive is sent again a minute later.
    private func tell() {
        guard kind == .vm, machine == "running", setupDone, !removing, !telling, Date() >= notBefore else { return }
        loadStore()
        // A list that cannot be read gives no link.
        let address = store.flatMap { KarakosLogic.cardAddress($0.address, devices: $0.devices.count) }
        if let last = told, last == address { return }
        telling = true
        let start = starts
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let result = ScriptRunner.runSync(kind: .vm,
                                              arguments: KarakosLogic.folderApproveAddressArguments(address),
                                              timeout: 60)
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.telling = false
                // The machine started again meanwhile: the next look tells it.
                guard start == self.starts else { return }
                if result.code == 0 {
                    self.told = .some(address)
                    self.tell()   // it may have changed meanwhile
                } else {
                    self.notBefore = Date().addingTimeInterval(60)
                }
            }
        }
    }
}
