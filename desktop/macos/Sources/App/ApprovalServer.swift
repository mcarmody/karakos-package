import Foundation
import Network

// The web server of the approval page: the listener with its limits, and what
// the page can do, on top of the script that the app runs for its own buttons.
// ApprovalSetup starts and stops it.
//
// It listens on 127.0.0.1 only, in plain HTTP. A program on this Mac that the
// owner sets up gives it an HTTPS address and passes requests on, so HTTPS ends
// outside the virtual machine.
//
// The virtual machine can reach this port: Lima passes connections to the
// loopback address of the host. A local connection therefore proves nothing, and
// every rule of ApprovalService holds for every client.

/// What the app itself does for the page. Called on the main queue, which is
/// also where the buttons of the app run.
protocol ApprovalHost: AnyObject {
    var approvalRequests: [FolderRequest] { get }
    var approvalGate: AnswerGate { get }
    /// "Allow and restart": `done` is called once, when the answer has started
    /// or cannot.
    func approvalAllow(_ request: FolderRequest, folder: ChosenFolder, level: FolderLevel, by device: String,
                       done: @escaping (AnswerStart) -> Void)
    func approvalRefuse(_ request: FolderRequest, by device: String, done: @escaping (AnswerStart) -> Void)
}

/// FolderActions of the running app. Its calls come from the threads of the
/// connections, never from the main thread.
final class AppFolderActions: FolderActions {
    private weak var host: ApprovalHost?
    private let reader = BoundedReader<[FolderEntry]?>()
    let homeFolder: String
    let computerName: String

    init(host: ApprovalHost, home: String = NSHomeDirectory(),
         computerName: String = Host.current().localizedName ?? "your Mac") {
        self.host = host
        self.homeFolder = ApprovalPaths.real(home) ?? home
        self.computerName = KarakosLogic.cleanText(computerName, limit: 60)
    }

    private func onMain<T>(_ work: (ApprovalHost) -> T, otherwise: T) -> T {
        DispatchQueue.main.sync {
            host.map(work) ?? otherwise
        }
    }

    func waitingRequests() -> [FolderRequest] {
        onMain({ $0.approvalRequests }, otherwise: [])
    }

    func answerStatus() -> AnswerStatus? {
        onMain({ $0.approvalGate.status }, otherwise: nil)
    }

    func answeredRequest(_ id: String) -> AnsweredRequest? {
        onMain({ $0.approvalGate.answeredRequest(id) }, otherwise: nil)
    }

    func sharedFolders() -> [SharedFolder] {
        let result = ScriptRunner.runSync(kind: .vm, arguments: KarakosLogic.folderListArguments(), timeout: 30)
        return KarakosLogic.parseFolderList(result.stdout) ?? []
    }

    /// macOS may ask at the Mac before this program opens Desktop, Documents or
    /// Downloads, and nobody may be there: the read gets 5 seconds.
    private func listing(of path: String) -> [FolderEntry]?? {
        let home = homeFolder
        return reader.read(path) { FolderBrowser.subfolders(of: path, home: home) }
    }

    func opensWithoutAsking(_ path: String) -> Bool {
        listing(of: path) != nil
    }

    func subfolders(of path: String) -> FolderRead {
        guard let read = listing(of: path) else { return .needsMac }
        guard let found = read else { return .unreadable }
        guard !found.isEmpty else { return .folders([]) }
        // The script holds the rules about places: leave out what it refuses.
        let result = ScriptRunner.runSync(kind: .vm,
                                          arguments: KarakosLogic.folderPlacesArguments(paths: found.map(\.path)),
                                          timeout: 60)
        guard result.code == 0,
              let allowed = KarakosLogic.parseFolderPlaces(result.stdout, count: found.count) else {
            return .unreadable
        }
        return .folders(zip(found, allowed).filter { $0.1 }.map { $0.0 })
    }

    func refusal(ofSharing path: String) -> String? {
        let result = ScriptRunner.runSync(kind: .vm, arguments: KarakosLogic.folderCheckArguments(path: path, others: []),
                                          timeout: 30)
        return result.code == 0 ? nil : KarakosLogic.refusalText(result.stderr)
    }

    func allow(_ request: FolderRequest, folder: ChosenFolder, level: FolderLevel, by device: String) -> AnswerStart {
        answer { host, done in host.approvalAllow(request, folder: folder, level: level, by: device, done: done) }
    }

    func refuse(_ request: FolderRequest, by device: String) -> AnswerStart {
        answer { host, done in host.approvalRefuse(request, by: device, done: done) }
    }

    /// Starts on the main queue and waits here for how it went.
    private func answer(_ start: @escaping (ApprovalHost, @escaping (AnswerStart) -> Void) -> Void) -> AnswerStart {
        let finished = DispatchSemaphore(value: 0)
        let result = Box(AnswerStart.failed(Copy.startFailed))
        DispatchQueue.main.async { [weak host = self.host] in
            guard let host = host else {
                finished.signal()
                return
            }
            start(host) {
                result.value = $0
                finished.signal()
            }
        }
        guard finished.wait(timeout: .now() + 90) == .success else { return .failed(Copy.startFailed) }
        return result.value
    }
}

/// A value that a callback on another thread sets.
private final class Box<Value> {
    var value: Value
    init(_ value: Value) { self.value = value }
}

struct ApprovalLimits {
    var connections = 16
    var requestSeconds: TimeInterval = 10
    /// For the work on a request and for sending the response.
    var answerSeconds: TimeInterval = 120
}

enum ApprovalServerFailure: Error {
    case noAddress
    case noPort
    case noPage
}

final class ApprovalServer {
    static let ports: ClosedRange<UInt16> = 18796...18805

    let service: ApprovalService
    private let store: ApprovalStore
    private let limits: ApprovalLimits
    private let queue = DispatchQueue(label: "io.karakos.app.approval")
    private let work = DispatchQueue(label: "io.karakos.app.approval.work", attributes: .concurrent)
    private var listener: NWListener?
    /// On `queue`.
    private var open: [ObjectIdentifier: NWConnection] = [:]

    init(store: ApprovalStore, actions: FolderActions, page: ApprovalPage, limits: ApprovalLimits = ApprovalLimits()) {
        self.store = store
        self.limits = limits
        self.service = ApprovalService(store: store, actions: actions, page: page, onEvent: { event in
            // The kind of event and nothing else: no path, body or origin.
            NSLog("Approval: %@", event.rawValue)
        })
    }

    /// $APP_SUPPORT/approval.json, where the script keeps its own files too.
    static func storeURL() -> URL {
        let environment = ProcessInfo.processInfo.environment
        let support = environment["KARAKOS_APP_SUPPORT"].flatMap { $0.isEmpty ? nil : $0 }
            ?? NSHomeDirectory() + "/Library/Application Support/Karakos"
        return URL(fileURLWithPath: support).appendingPathComponent("approval.json")
    }

    /// The three files that build.sh puts into the app.
    static func bundledPage(in resources: URL? = Bundle.main.resourceURL) throws -> ApprovalPage {
        guard let folder = resources?.appendingPathComponent("approve") else { throw ApprovalServerFailure.noPage }
        func file(_ name: String) throws -> Data {
            guard let data = try? Data(contentsOf: folder.appendingPathComponent(name)) else {
                throw ApprovalServerFailure.noPage
            }
            return data
        }
        return ApprovalPage(html: try file("index.html"), css: try file("approve.css"), script: try file("approve.js"))
    }

    /// Listens on the port of last time, or the next free one, and keeps it.
    /// A damaged store never gets here: ApprovalStore throws. Without an address
    /// it listens only for the window that sets one (`settingUp`): then the
    /// service answers the check of an address and refuses everything else.
    @discardableResult
    func start(settingUp: Bool = false) throws -> UInt16 {
        guard settingUp || store.address != nil else { throw ApprovalServerFailure.noAddress }
        let kept = store.port.flatMap { UInt16(exactly: $0) }.flatMap { Self.ports.contains($0) ? $0 : nil }
        for port in (kept.map { [$0] } ?? []) + Self.ports.filter({ $0 != kept }) {
            guard let made = listen(on: port) else { continue }
            listener = made
            try store.setPort(Int(port))
            return port
        }
        throw ApprovalServerFailure.noPort
    }

    func stop() {
        listener?.cancel()
        listener = nil
        queue.sync {
            open.values.forEach { $0.cancel() }
            open = [:]
        }
    }

    private func listen(on port: UInt16) -> NWListener? {
        guard let number = NWEndpoint.Port(rawValue: port) else { return nil }
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: number)
        guard let made = try? NWListener(using: parameters) else { return nil }
        let settled = DispatchSemaphore(value: 0)
        let lock = NSLock()
        let ready = Box(false)
        made.stateUpdateHandler = { state in
            switch state {
            case .ready:
                lock.lock()
                ready.value = true
                lock.unlock()
                settled.signal()
            case .failed, .waiting, .cancelled:
                settled.signal()
            default:
                break
            }
        }
        made.newConnectionHandler = { [weak self] connection in
            self?.accept(connection)
        }
        made.start(queue: queue)
        _ = settled.wait(timeout: .now() + 5)
        lock.lock()
        defer { lock.unlock() }
        if ready.value { return made }
        made.cancel()
        return nil
    }

    // MARK: One connection, one request. All of this runs on `queue`.

    private func accept(_ connection: NWConnection) {
        guard open.count < limits.connections else {
            connection.cancel()
            return
        }
        let key = ObjectIdentifier(connection)
        open[key] = connection
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .failed, .cancelled:
                self?.open[key] = nil
            default:
                break
            }
        }
        connection.start(queue: queue)
        // The whole request has to arrive in this time.
        let late = DispatchWorkItem { [weak self] in self?.close(connection) }
        queue.asyncAfter(deadline: .now() + limits.requestSeconds, execute: late)
        receive(connection, Data(), late)
    }

    private func close(_ connection: NWConnection) {
        open[ObjectIdentifier(connection)] = nil
        connection.cancel()
    }

    private func receive(_ connection: NWConnection, _ buffer: Data, _ late: DispatchWorkItem) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 4096) { [weak self] data, _, complete, error in
            guard let self = self else { return }
            var buffer = buffer
            if let data = data { buffer.append(data) }
            switch ApprovalHTTP.parse(buffer) {
            case .incomplete:
                if complete || error != nil {
                    late.cancel()
                    self.close(connection)
                } else {
                    self.receive(connection, buffer, late)
                }
            case .refused(let status):
                late.cancel()
                self.send(HTTPResponse(status: status), to: connection)
            case .request(let request):
                late.cancel()
                self.queue.asyncAfter(deadline: .now() + self.limits.answerSeconds) { [weak self] in
                    self?.close(connection)
                }
                // Off the queue: it may wait for the script or for the main thread.
                self.work.async {
                    let response = self.service.handle(request)
                    self.queue.async { self.send(response, to: connection) }
                }
            }
        }
    }

    private func send(_ response: HTTPResponse, to connection: NWConnection) {
        guard open[ObjectIdentifier(connection)] != nil else { return }
        connection.send(content: response.serialized(), contentContext: .finalMessage, isComplete: true,
                        completion: .contentProcessed { [weak self] _ in self?.close(connection) })
    }
}
