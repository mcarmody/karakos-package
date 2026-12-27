import CryptoKit
import Foundation

// The approval page: its routes and its rules. No sockets here.
//
// No rule may depend on where a request comes from. The server listens on the
// loopback address, and the virtual machine reaches that address too (Lima
// passes connections on), as does every program that runs on this Mac. So a
// local connection proves nothing: what a request may do follows only from the
// code, the passkey or the session that it brings.

public enum ApprovalPaths {
    /// The real path of an existing place, or nil.
    public static func real(_ path: String) -> String? {
        var buffer = [CChar](repeating: 0, count: 4096)
        return realpath(path, &buffer) == nil ? nil : String(cString: buffer)
    }

    /// Whether two paths name the same folder on the disk.
    public static func sameFile(_ first: String, _ second: String) -> Bool {
        func key(_ path: String) -> [Int]? {
            guard let attributes = try? FileManager.default.attributesOfItem(atPath: path),
                  let disk = (attributes[.systemNumber] as? NSNumber)?.intValue,
                  let file = (attributes[.systemFileNumber] as? NSNumber)?.intValue else { return nil }
            return [disk, file]
        }
        guard let a = key(first), let b = key(second) else { return false }
        return a == b
    }
}

// MARK: - One answer at a time

/// An answer that was given, or is being given.
public struct AnsweredRequest: Equatable {
    public let id: String
    /// The name of the device; nil for an answer given at the Mac.
    public let by: String?
    public let at: Date
    public let allowed: Bool
    public let level: FolderLevel

    public init(id: String, by: String?, at: Date, allowed: Bool, level: FolderLevel) {
        self.id = id
        self.by = by
        self.at = at
        self.allowed = allowed
        self.level = level
    }
}

public enum AnswerPhase: String, Equatable {
    /// Claimed; the current work of the agent is not finished yet.
    case working
    case restarting
    case done
    case failed
    case ended
}

/// How the answer that runs, or ran last, stands.
public struct AnswerStatus: Equatable {
    public let request: String
    public let agent: String
    public let folder: String
    public let level: FolderLevel
    public var phase: AnswerPhase

    public init(request: String, agent: String, folder: String, level: FolderLevel, phase: AnswerPhase) {
        self.request = request
        self.agent = agent
        self.folder = folder
        self.level = level
        self.phase = phase
    }
}

public enum AnswerStart: Equatable {
    case started
    /// Answered, or another answer runs. With who and when, if known.
    case conflict(AnsweredRequest?)
    case failed(String)
}

/// The buttons of the app and the page on another device both claim here before
/// they do anything, so that of two answers exactly one wins.
public final class AnswerGate {
    private let queue = DispatchQueue(label: "io.karakos.app.answers")
    private var claimed: AnsweredRequest?
    private var answered: [AnsweredRequest] = []
    private var current: AnswerStatus?

    public init() {}

    public func claim(_ answer: AnsweredRequest) -> AnswerStart {
        queue.sync {
            if let earlier = answered.last(where: { $0.id == answer.id }) { return .conflict(earlier) }
            if let other = claimed { return .conflict(other.id == answer.id ? other : nil) }
            claimed = answer
            return .started
        }
    }

    /// The claim ends with the request answered.
    public func settle(_ id: String) {
        queue.sync {
            guard let answer = claimed, answer.id == id else { return }
            claimed = nil
            answered.append(answer)
            if answered.count > 50 { answered.removeFirst() }
        }
    }

    /// The claim ends and nothing was changed: the request may be answered.
    public func release(_ id: String) {
        queue.sync {
            if claimed?.id == id { claimed = nil }
        }
    }

    public var busy: Bool { queue.sync { claimed != nil } }

    public func answeredRequest(_ id: String) -> AnsweredRequest? {
        queue.sync { answered.last { $0.id == id } }
    }

    public func report(_ status: AnswerStatus) {
        queue.sync { current = status }
    }

    public func move(_ id: String, to phase: AnswerPhase) {
        queue.sync {
            if current?.request == id { current?.phase = phase }
        }
    }

    public var status: AnswerStatus? { queue.sync { current } }
}

// MARK: - Reading folders

public struct FolderEntry: Equatable {
    public let name: String
    /// The real path.
    public let path: String

    public init(name: String, path: String) {
        self.name = name
        self.path = path
    }
}

public enum FolderRead: Equatable {
    case folders([FolderEntry])
    /// macOS asks at the Mac, and has no answer yet.
    case needsMac
    case unreadable
}

/// Runs a read on another thread and gives it a limited time. While one read of
/// a folder hangs, no second one is started.
public final class BoundedReader<Value> {
    private final class Read {
        let group = DispatchGroup()
        let deadline: DispatchTime
        var value: Value?
        init(deadline: DispatchTime) { self.deadline = deadline }
    }

    private let limit: TimeInterval
    private let lock = NSLock()
    private var running: [String: Read] = [:]

    public init(limit: TimeInterval = 5) {
        self.limit = limit
    }

    /// nil when the read did not end in time.
    public func read(_ key: String, _ work: @escaping () -> Value) -> Value? {
        lock.lock()
        let current: Read
        if let found = running[key] {
            current = found
        } else {
            current = Read(deadline: .now() + limit)
            running[key] = current
            current.group.enter()
            Thread.detachNewThread {
                let value = work()
                self.lock.lock()
                current.value = value
                self.running[key] = nil
                self.lock.unlock()
                current.group.leave()
            }
        }
        lock.unlock()
        guard current.group.wait(timeout: current.deadline) == .success else { return nil }
        lock.lock()
        defer { lock.unlock() }
        return current.value
    }
}

public enum FolderBrowser {
    public static let maxFolders = 500
    static let packageExtensions: Set<String> = [
        "app", "appex", "bundle", "framework", "plugin", "kext", "pkg", "mpkg", "xpc", "photoslibrary",
        "musiclibrary", "tvlibrary", "imovielibrary", "fcpbundle", "logicx", "band", "rtfd", "pages",
        "numbers", "key", "playground", "xcodeproj", "xcworkspace", "saver", "prefpane", "vmwarevm",
        "sparsebundle", "aplibrary", "theater",
    ]

    /// The folders in a folder that may be shown: no hidden ones, no packages
    /// and no links. An agent that may change a shared folder can put a link in it
    /// whose name says something else than where it leads, and the person would
    /// sign for the name. nil when it cannot be read. `home` is a real path.
    public static func subfolders(of path: String, home: String) -> [FolderEntry]? {
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: path) else { return nil }
        let inside = home.hasSuffix("/") ? home : home + "/"
        var found: [FolderEntry] = []
        for name in names.sorted(by: { $0.localizedStandardCompare($1) == .orderedAscending }) {
            if found.count == maxFolders { break }
            guard !name.hasPrefix("."), !name.unicodeScalars.contains(where: { $0.value < 32 || $0.value == 127 }) else {
                continue
            }
            let full = path + "/" + name
            var directory: ObjCBool = false
            guard FileManager.default.fileExists(atPath: full, isDirectory: &directory), directory.boolValue,
                  let real = ApprovalPaths.real(full), real == full, real.hasPrefix(inside) else { continue }
            if isPackage(real) || isHidden(real) { continue }
            found.append(FolderEntry(name: name, path: real))
        }
        return found
    }

    private static func isPackage(_ path: String) -> Bool {
        if packageExtensions.contains((path as NSString).pathExtension.lowercased()) { return true }
        let values = try? URL(fileURLWithPath: path).resourceValues(forKeys: [.isPackageKey])
        return values?.isPackage == true
    }

    private static func isHidden(_ path: String) -> Bool {
        let values = try? URL(fileURLWithPath: path).resourceValues(forKeys: [.isHiddenKey])
        return values?.isHidden == true
    }
}

// MARK: - The service

/// What the app can do for the page. All paths are of this Mac and never come
/// from the page.
public protocol FolderActions: AnyObject {
    var computerName: String { get }
    /// The real path of the home folder.
    var homeFolder: String { get }
    /// As the app's last fetch found them.
    func waitingRequests() -> [FolderRequest]
    func answerStatus() -> AnswerStatus?
    func answeredRequest(_ id: String) -> AnsweredRequest?
    func sharedFolders() -> [SharedFolder]
    func subfolders(of path: String) -> FolderRead
    /// False while macOS asks at the Mac before this folder can be opened.
    func opensWithoutAsking(_ path: String) -> Bool
    /// `folders check`: nil when the folder may be shared, else its sentence.
    func refusal(ofSharing path: String) -> String?
    func realPath(_ path: String) -> String?
    /// "Allow and restart", the same as the button. Returns once it has started.
    func allow(_ request: FolderRequest, folder: ChosenFolder, level: FolderLevel, by device: String) -> AnswerStart
    func refuse(_ request: FolderRequest, by device: String) -> AnswerStart
}

extension FolderActions {
    public func realPath(_ path: String) -> String? { ApprovalPaths.real(path) }
}

/// What may be written to a log: the kind of event and nothing about it.
public enum ApprovalEvent: String, Equatable {
    case deviceAdded = "device added"
    case signIn = "sign-in"
    case allowed = "allowed"
    case refused = "refused"
    case wrongPasskey = "wrong passkey"
}

/// The three files of the page.
public struct ApprovalPage {
    public let html: Data
    public let css: Data
    public let script: Data

    public init(html: Data, css: Data, script: Data) {
        self.html = html
        self.css = css
        self.script = script
    }
}

public final class ApprovalService {
    static let inviteSeconds: TimeInterval = 10 * 60
    static let challengeSeconds: TimeInterval = 2 * 60
    static let sessionSeconds: TimeInterval = 15 * 60
    static let maxWrongCodes = 10
    static let maxSessions = 20
    static let maxChallenges = 1024
    static let maxTokens = 5000
    static let cookieName = "__Host-karakos-approve"

    private struct Invite {
        let code: String
        let expires: Date
        var wrong = 0
    }

    private enum Purpose: Equatable {
        case add(code: String)
        case signIn
        case allow(request: String, session: String, path: String, name: String, level: FolderLevel)
    }

    private struct Pending {
        let purpose: Purpose
        let expires: Date
    }

    private struct Session {
        let device: String
        let expires: Date
        /// Folder tokens, valid for this session only.
        var paths: [String: String] = [:]
        var tokens: [String: String] = [:]
    }

    private let store: ApprovalStore
    private let actions: FolderActions
    private let page: ApprovalPage
    private let clock: () -> Date
    private let random: (Int) -> Data
    private let onEvent: (ApprovalEvent) -> Void
    /// Called when too many wrong codes ended the invite, so the window can say so.
    public var inviteEnded: (() -> Void)?

    /// Guards the three below. Never held while `actions` is called: the app's
    /// main thread calls in here too.
    private let lock = NSLock()
    private var invite: Invite?
    private var challenges: [Data: Pending] = [:]
    private var sessions: [String: Session] = [:]

    public init(store: ApprovalStore, actions: FolderActions, page: ApprovalPage,
                clock: @escaping () -> Date = Date.init,
                random: @escaping (Int) -> Data = ApprovalStore.secureRandom,
                onEvent: @escaping (ApprovalEvent) -> Void = { _ in }) {
        self.store = store
        self.actions = actions
        self.page = page
        self.clock = clock
        self.random = random
        self.onEvent = onEvent
    }

    // MARK: Adding a device. Only the app's own window calls these.

    /// "<address>/add#<code>". The code is behind "#", so that a program that
    /// passes the request on does not log it. One invite at a time.
    public func newInvite() -> String? {
        guard let address = store.address else { return nil }
        let code = Base64URL.encode(random(32))
        locked {
            dropInvite()
            invite = Invite(code: code, expires: clock().addingTimeInterval(Self.inviteSeconds))
        }
        return address + "/add#" + code
    }

    public func cancelInvite() {
        locked { dropInvite() }
    }

    public var inviteActive: Bool {
        locked { invite.map { clock() < $0.expires } ?? false }
    }

    private func dropInvite() {
        invite = nil
        challenges = challenges.filter { entry in
            if case .add = entry.value.purpose { return false }
            return true
        }
    }

    // MARK: Routes

    public func handle(_ request: HTTPRequest) -> HTTPResponse {
        // The one route for any "Host": it proves that an address leads to this
        // app, and tells nothing else.
        if request.method == "GET" && request.path == KarakosLogic.checkPath { return check(request) }
        guard let address = store.address,
              let host = request.headers["host"],
              ApprovalStore.normalizedAddress("https://" + host)
                  == address else { return HTTPResponse(status: 403) }
        if request.method == "POST" {
            guard request.headers["origin"] == address,
                  request.headers["content-type"]?.lowercased() == "application/json" else {
                return HTTPResponse(status: 403)
            }
        }
        switch (request.method, request.path) {
        case ("GET", "/"), ("GET", "/add"):
            return HTTPResponse(status: 200, contentType: "text/html; charset=utf-8", body: page.html)
        case ("GET", "/approve.css"):
            return HTTPResponse(status: 200, contentType: "text/css; charset=utf-8", body: page.css)
        case ("GET", "/approve.js"):
            return HTTPResponse(status: 200, contentType: "text/javascript; charset=utf-8", body: page.script)
        case ("POST", "/api/add/start"):
            return addStart(body(request), address: address)
        case ("POST", "/api/add/finish"):
            return addFinish(body(request), address: address)
        case ("POST", "/api/session/start"):
            return sessionStart(address: address)
        case ("POST", "/api/session/finish"):
            return sessionFinish(body(request), address: address)
        default:
            break
        }

        // Everything below needs a session.
        let parts = request.path.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        let answer = request.method == "POST" && parts.count == 5 && parts[1] == "api" && parts[2] == "requests"
            && ["prepare", "allow", "refuse"].contains(parts[4])
        let listing = request.method == "GET" && ["/api/requests", "/api/folders"].contains(request.path)
        guard answer || listing else { return HTTPResponse(status: 404) }
        guard let session = session(of: request) else { return HTTPResponse(status: 401) }

        if request.path == "/api/requests" { return requests() }
        if request.path == "/api/folders" { return folders(at: request.query["at"], session: session.key) }
        let id = parts[3]
        guard KarakosLogic.isRequestID(id) else { return HTTPResponse(status: 404) }
        switch parts[4] {
        case "prepare": return prepare(id, body(request), session: session.key, device: session.device, address: address)
        case "allow": return allow(id, body(request), session: session.key, device: session.device, address: address)
        default: return refuse(id, device: session.device)
        }
    }

    // MARK: The check route

    private func check(_ request: HTTPRequest) -> HTTPResponse {
        guard let text = request.query["n"], let nonce = Base64URL.decode(text), nonce.count == 32 else {
            return HTTPResponse(status: 404)
        }
        return json(200, ["proof": Base64URL.encode(Self.checkProof(key: store.checkKey, nonce: nonce))])
    }

    /// What the app expects back when it asks the address whether it arrives here:
    /// HMAC-SHA256 with the check key over a fixed label and the nonce. The label
    /// keeps a stranger from asking for anything else that is made with this key.
    public static func checkProof(key: Data, nonce: Data) -> Data {
        var message = Data("karakos-approve-check\0".utf8)
        message.append(nonce)
        return Data(HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: key)))
    }

    // MARK: Adding a device

    private enum CodeCheck {
        case good
        case bad(ended: Bool)
    }

    private func addStart(_ values: [String: Any], address: String) -> HTTPResponse {
        let given = values["code"] as? String ?? ""
        let challenge = random(32)
        let result: CodeCheck = locked {
            guard var current = invite, clock() < current.expires else {
                dropInvite()
                return .bad(ended: false)
            }
            guard Self.same(given, current.code) else {
                current.wrong += 1
                if current.wrong >= Self.maxWrongCodes {
                    dropInvite()
                    return .bad(ended: true)
                }
                invite = current
                return .bad(ended: false)
            }
            keep(challenge, Pending(purpose: .add(code: current.code),
                                    expires: clock().addingTimeInterval(Self.challengeSeconds)))
            return .good
        }
        if case .bad(let ended) = result {
            if ended { inviteEnded?() }
            return failure(403, "invite")
        }
        let userID = Base64URL.encode(store.userID)
        return json(200, [
            "challenge": Base64URL.encode(challenge),
            "rp": ["id": ApprovalStore.host(of: address), "name": "Karakos"],
            "user": ["id": userID, "name": "Karakos", "displayName": "Karakos"],
            "pubKeyCredParams": [["type": "public-key", "alg": -7]],
            "authenticatorSelection": ["residentKey": "required", "requireResidentKey": true,
                                       "userVerification": "required"],
            "attestation": "none",
            "excludeCredentials": store.devices.map {
                ["type": "public-key", "id": Base64URL.encode($0.credentialID)]
            },
            "timeout": Int(Self.challengeSeconds * 1000),
        ] as [String: Any])
    }

    private func addFinish(_ values: [String: Any], address: String) -> HTTPResponse {
        guard let client = bytes(values["clientDataJSON"]),
              let attestation = bytes(values["attestationObject"]),
              let challenge = Passkey.challenge(of: client) else { return wrongPasskey() }
        // The invite ends and the device is stored under one lock: one use.
        let outcome: HTTPResponse? = locked {
            guard let pending = take(challenge), case .add(let code) = pending.purpose,
                  let current = invite, current.code == code, clock() < current.expires else { return nil }
            let expected = Passkey.Expected(challenge: challenge, origin: address,
                                            rpID: ApprovalStore.host(of: address))
            guard case .success(let registration) = Passkey.verifyRegistration(
                clientDataJSON: client, attestationObject: attestation, expected: expected) else { return nil }
            // Section 7.1, step 29: not registered yet.
            guard store.device(credentialID: registration.credentialID) == nil else { return nil }
            let clean = KarakosLogic.cleanText(values["name"] as? String ?? "", limit: 40)
            let device = ApprovalDevice(
                id: Base64URL.encode(random(9)), credentialID: registration.credentialID,
                publicKey: registration.publicKey, name: clean.isEmpty ? "Device" : clean,
                added: clock(), signCount: registration.signCount)
            do {
                try store.add(device)
            } catch ApprovalStoreFailure.full {
                return failure(409, "full")
            } catch {
                return failure(422, "store")
            }
            dropInvite()
            return json(200, ["name": device.name])
        }
        guard let response = outcome else { return wrongPasskey() }
        if response.status == 200 { onEvent(.deviceAdded) }
        return response
    }

    // MARK: Signing in

    private func sessionStart(address: String) -> HTTPResponse {
        let challenge = random(32)
        locked {
            keep(challenge, Pending(purpose: .signIn, expires: clock().addingTimeInterval(Self.challengeSeconds)))
        }
        // No list of credentials: an unknown device learns nothing.
        return json(200, [
            "challenge": Base64URL.encode(challenge),
            "rpId": ApprovalStore.host(of: address),
            "userVerification": "required",
            "allowCredentials": [Any](),
            "timeout": Int(Self.challengeSeconds * 1000),
        ] as [String: Any])
    }

    private func sessionFinish(_ values: [String: Any], address: String) -> HTTPResponse {
        guard let client = bytes(values["clientDataJSON"]),
              let challenge = Passkey.challenge(of: client),
              let pending = locked({ take(challenge) }), pending.purpose == .signIn,
              let credential = bytes(values["credentialId"]),
              // Section 7.2, step 6: the credential is known, and the user
              // handle (required here, as nobody was named before) is this Mac's.
              let device = store.device(credentialID: credential),
              bytes(values["userHandle"]) == store.userID,
              verify(values, client: client, challenge: challenge, device: device, address: address) else {
            return wrongPasskey()
        }
        let token = Base64URL.encode(random(32))
        locked {
            let now = clock()
            sessions = sessions.filter { $0.value.expires > now }
            while sessions.count >= Self.maxSessions,
                  let oldest = sessions.min(by: { $0.value.expires < $1.value.expires }) {
                sessions[oldest.key] = nil
            }
            sessions[token] = Session(device: device.id, expires: now.addingTimeInterval(Self.sessionSeconds))
        }
        onEvent(.signIn)
        var response = json(200, [String: Any]())
        response.setCookie = "\(Self.cookieName)=\(token); Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=\(Int(Self.sessionSeconds))"
        return response
    }

    /// The assertion against the device's key, and its sign counter.
    private func verify(_ values: [String: Any], client: Data, challenge: Data, device: ApprovalDevice,
                        address: String) -> Bool {
        guard let authData = bytes(values["authenticatorData"]),
              let signature = bytes(values["signature"]) else { return false }
        let expected = Passkey.Expected(challenge: challenge, origin: address, rpID: ApprovalStore.host(of: address))
        guard case .success(let count) = Passkey.verifyAssertion(
            clientDataJSON: client, authenticatorData: authData, signature: signature,
            publicKey: device.publicKey, signCount: device.signCount, expected: expected) else { return false }
        return (try? store.used(id: device.id, signCount: count, at: clock())) == true
    }

    private func session(of request: HTTPRequest) -> (key: String, device: ApprovalDevice)? {
        let prefix = Self.cookieName + "="
        guard let cookie = request.headers["cookie"]?.split(separator: ";")
            .map({ $0.trimmingCharacters(in: .whitespaces) })
            .first(where: { $0.hasPrefix(prefix) }) else { return nil }
        let key = String(cookie.dropFirst(prefix.count))
        guard let found = locked({ sessions[key] }), clock() < found.expires,
              // A removed device has no sessions.
              let device = store.device(id: found.device) else { return nil }
        return (key, device)
    }

    // MARK: Answering

    private func requests() -> HTTPResponse {
        let dates = ISO8601DateFormatter()
        var out: [String: Any] = [
            "mac": actions.computerName,
            "requests": actions.waitingRequests().map { request -> [String: Any] in
                [
                    "id": request.id,
                    "agent": request.agent,
                    "reason": request.reason,
                    "folder": request.folder as Any? ?? NSNull(),
                    "level": request.level.rawValue,
                    "asked_at": request.askedAt.map(dates.string) as Any? ?? NSNull(),
                ]
            },
            "answer": NSNull(),
        ]
        if let status = actions.answerStatus() {
            var answer: [String: Any] = [
                "request": status.request, "agent": status.agent, "folder": status.folder,
                "level": status.level.rawValue, "phase": status.phase.rawValue,
            ]
            if let answered = actions.answeredRequest(status.request) {
                answer.merge(who(answered)) { first, _ in first }
            }
            out["answer"] = answer
        }
        return json(200, out)
    }

    private func who(_ answered: AnsweredRequest) -> [String: Any] {
        [
            "by": answered.by as Any? ?? NSNull(),
            "at": ISO8601DateFormatter().string(from: answered.at),
            "allowed": answered.allowed,
            "answered_level": answered.level.rawValue,
        ]
    }

    private func conflict(_ answered: AnsweredRequest?) -> HTTPResponse {
        var out: [String: Any] = ["error": "conflict"]
        if let answered = answered { out.merge(who(answered)) { first, _ in first } }
        return json(409, out)
    }

    /// The token of a folder for this session; the same folder keeps its token.
    private func token(for path: String, session key: String) -> String {
        let fresh = Base64URL.encode(random(16))
        return locked {
            guard var session = sessions[key] else { return fresh }
            if let known = session.tokens[path] { return known }
            if session.paths.count >= Self.maxTokens {
                session.paths = [:]
                session.tokens = [:]
            }
            session.paths[fresh] = path
            session.tokens[path] = fresh
            sessions[key] = session
            return fresh
        }
    }

    private func path(for token: String, session key: String) -> String? {
        locked { sessions[key]?.paths[token] }
    }

    /// The home folder or a folder inside it, as a real path.
    private func insideHome(_ path: String) -> Bool {
        path == actions.homeFolder || path.hasPrefix(actions.homeFolder + "/")
    }

    private func folders(at given: String?, session key: String) -> HTTPResponse {
        let home = actions.homeFolder
        var here = home
        if let given = given {
            guard let found = path(for: given, session: key) else { return HTTPResponse(status: 404) }
            here = found
        }
        // It may have become a link since it was listed.
        guard actions.realPath(here) == here, insideHome(here) else { return HTTPResponse(status: 404) }
        let entries: [FolderEntry]
        switch actions.subfolders(of: here) {
        case .needsMac: return failure(409, "needs_mac")
        case .unreadable: return refused("This account cannot open the folder.")
        case .folders(let found): entries = found
        }
        let shared = actions.sharedFolders()
        func level(_ path: String) -> Any {
            KarakosLogic.listedFolder(at: path, in: shared, same: ApprovalPaths.sameFile)?.level.rawValue as Any?
                ?? NSNull()
        }
        var parent: Any = NSNull()
        var trail: [String] = []
        if here != home {
            let above = (here as NSString).deletingLastPathComponent
            parent = token(for: above, session: key)
            trail = above.dropFirst(home.count).split(separator: "/").map {
                KarakosLogic.cleanText(String($0), limit: 255)
            }
        }
        return json(200, [
            "here": [
                "token": token(for: here, session: key),
                "name": here == home ? "Home folder" : KarakosLogic.cleanText((here as NSString).lastPathComponent, limit: 255),
                "home": here == home,
                "shared": level(here),
            ] as [String: Any],
            "parent": parent,
            "trail": trail,
            "folders": entries.prefix(FolderBrowser.maxFolders).map { entry -> [String: Any] in
                [
                    "token": token(for: entry.path, session: key),
                    "name": KarakosLogic.cleanText(entry.name, limit: 255),
                    "shared": level(entry.path),
                ]
            },
        ] as [String: Any])
    }

    private func waiting(_ id: String) -> FolderRequest? {
        guard actions.answeredRequest(id) == nil else { return nil }
        return actions.waitingRequests().first { $0.id == id }
    }

    private func prepare(_ id: String, _ values: [String: Any], session key: String, device: ApprovalDevice,
                         address: String) -> HTTPResponse {
        guard waiting(id) != nil else { return conflict(actions.answeredRequest(id)) }
        guard let levelText = values["level"] as? String, let level = FolderLevel(rawValue: levelText),
              let token = values["folder"] as? String else { return HTTPResponse(status: 400) }
        guard let chosen = path(for: token, session: key) else { return HTTPResponse(status: 404) }
        guard let real = actions.realPath(chosen), real == chosen, insideHome(real) else {
            return failure(409, "changed")
        }
        // The home folder can be opened, but not chosen.
        guard real != actions.homeFolder else { return refused("Choose a folder inside the home folder.") }
        // A folder that is listed already is taken as it is, as in the app.
        let listed = KarakosLogic.listedFolder(at: real, in: actions.sharedFolders(), same: ApprovalPaths.sameFile)
        if listed == nil, let sentence = actions.refusal(ofSharing: real) { return refused(sentence) }
        // macOS may ask at the Mac before this folder can be opened.
        if !actions.opensWithoutAsking(real) { return failure(409, "needs_mac") }

        // Rule 8: the signature names the request, the folder and the level.
        var message = random(32)
        message.append(Data(id.utf8))
        message.append(0)
        message.append(Data(real.utf8))
        message.append(0)
        message.append(Data(level.rawValue.utf8))
        let challenge = Data(SHA256.hash(data: message))
        let name = listed?.name ?? (real as NSString).lastPathComponent
        locked {
            keep(challenge, Pending(purpose: .allow(request: id, session: key, path: real, name: name, level: level),
                                    expires: clock().addingTimeInterval(Self.challengeSeconds)))
        }
        return json(200, [
            "challenge": Base64URL.encode(challenge),
            "rpId": ApprovalStore.host(of: address),
            "credentialId": Base64URL.encode(device.credentialID),
            "name": KarakosLogic.cleanText(name, limit: 255),
            "level": level.rawValue,
            "restarts": KarakosLogic.folderGrant(listed: listed, level: level).restarts,
            "expires_in": Int(Self.challengeSeconds),
        ] as [String: Any])
    }

    private func allow(_ id: String, _ values: [String: Any], session key: String, device: ApprovalDevice,
                       address: String) -> HTTPResponse {
        guard let client = bytes(values["clientDataJSON"]),
              let challenge = Passkey.challenge(of: client),
              // Used up now, whether or not the rest passes.
              let pending = locked({ take(challenge) }),
              case .allow(let request, let session, let path, let name, let level) = pending.purpose,
              request == id, session == key,
              bytes(values["credentialId"]) == device.credentialID,
              // Section 7.2, step 6: a user handle, when sent, is this Mac's.
              values["userHandle"] == nil || values["userHandle"] is NSNull || bytes(values["userHandle"]) == store.userID,
              verify(values, client: client, challenge: challenge, device: device, address: address) else {
            return wrongPasskey()
        }
        // The path again: it must still lead to the same place.
        guard actions.realPath(path) == path, insideHome(path) else { return failure(409, "changed") }
        guard let found = waiting(id) else { return conflict(actions.answeredRequest(id)) }
        let listed = KarakosLogic.listedFolder(at: path, in: actions.sharedFolders(), same: ApprovalPaths.sameFile)
        let folder = ChosenFolder(name: name, path: listed?.path ?? path, listed: listed)
        switch actions.allow(found, folder: folder, level: level, by: device.name) {
        case .started:
            onEvent(.allowed)
            return json(200, [String: Any]())
        case .conflict(let answered):
            return conflict(answered)
        case .failed(let sentence):
            return refused(sentence)
        }
    }

    /// Less access: the session is enough, one press.
    private func refuse(_ id: String, device: ApprovalDevice) -> HTTPResponse {
        guard let found = waiting(id) else { return conflict(actions.answeredRequest(id)) }
        switch actions.refuse(found, by: device.name) {
        case .started:
            onEvent(.refused)
            return json(200, [String: Any]())
        case .conflict(let answered):
            return conflict(answered)
        case .failed(let sentence):
            return refused(sentence)
        }
    }

    // MARK: Small things

    /// Called with the lock held.
    private func keep(_ challenge: Data, _ pending: Pending) {
        let now = clock()
        challenges = challenges.filter { $0.value.expires > now }
        // A stranger can only make challenges to sign in: those go first, so that
        // a flood of them does not push out an answer that waits.
        if challenges.count >= Self.maxChallenges,
           let oldest = challenges.filter({ $0.value.purpose == .signIn })
               .min(by: { $0.value.expires < $1.value.expires }) {
            challenges[oldest.key] = nil
        }
        challenges[challenge] = pending
    }

    /// Called with the lock held. A challenge is given back once.
    private func take(_ challenge: Data) -> Pending? {
        guard let pending = challenges.removeValue(forKey: challenge), clock() < pending.expires else { return nil }
        return pending
    }

    private func locked<T>(_ work: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return work()
    }

    /// Compared in a time that does not depend on where they differ.
    private static func same(_ first: String, _ second: String) -> Bool {
        let a = Array(SHA256.hash(data: Data(first.utf8)))
        let b = Array(SHA256.hash(data: Data(second.utf8)))
        return zip(a, b).reduce(0) { $0 | ($1.0 ^ $1.1) } == 0
    }

    private func body(_ request: HTTPRequest) -> [String: Any] {
        (try? JSONSerialization.jsonObject(with: request.body)) as? [String: Any] ?? [:]
    }

    private func bytes(_ value: Any?) -> Data? {
        (value as? String).flatMap(Base64URL.decode)
    }

    private func json(_ status: Int, _ object: Any) -> HTTPResponse {
        let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{}".utf8)
        return HTTPResponse(status: status, contentType: "application/json", body: data)
    }

    private func failure(_ status: Int, _ error: String) -> HTTPResponse {
        json(status, ["error": error])
    }

    private func refused(_ sentence: String) -> HTTPResponse {
        json(422, ["error": "refused", "text": sentence])
    }

    private func wrongPasskey() -> HTTPResponse {
        onEvent(.wrongPasskey)
        return failure(403, "passkey")
    }
}
