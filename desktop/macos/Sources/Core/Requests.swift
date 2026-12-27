import Foundation

// Requests of an agent for a folder of this Mac. Everything that comes from the
// virtual machine is untrusted: it is cleaned here, shown only as plain text,
// or names a request id. It never becomes a path, an option, a mount name or a
// level that was not shown to the person.

public struct FolderRequest: Equatable {
    public let id: String
    public let agent: String
    /// nil when the agent does not know the name of the folder.
    public let folder: String?
    public let level: FolderLevel
    public let reason: String
    public let askedAt: Date?

    public init(id: String, agent: String, folder: String?, level: FolderLevel, reason: String, askedAt: Date? = nil) {
        self.id = id
        self.agent = agent
        self.folder = folder
        self.level = level
        self.reason = reason
        self.askedAt = askedAt
    }
}

/// "Stop sharing", pressed in the dashboard.
public struct FolderStop: Equatable {
    public let id: String
    public let mount: String

    public init(id: String, mount: String) {
        self.id = id
        self.mount = mount
    }
}

public struct FolderRequests: Equatable {
    /// Without those that are answered and not yet confirmed by the machine.
    public let requests: [FolderRequest]
    public let stops: [FolderStop]

    public init(requests: [FolderRequest] = [], stops: [FolderStop] = []) {
        self.requests = requests
        self.stops = stops
    }
}

/// The folder that the person chose for a request.
public struct ChosenFolder: Equatable {
    public let name: String
    public let path: String
    /// The entry of the Mac's list that is this folder already.
    public let listed: SharedFolder?

    public init(name: String, path: String, listed: SharedFolder? = nil) {
        self.name = name
        self.path = path
        self.listed = listed
    }
}

/// What "Allow" has to do.
public enum FolderGrant: Equatable {
    /// Shared already with enough access: nothing restarts.
    case shared(id: String)
    /// Listed with enough access, and the machine does not run with it yet.
    case apply(id: String)
    /// Listed to look only, and "Look and change" is chosen.
    case raise(id: String)
    case add

    public var restarts: Bool {
        if case .shared = self { return false }
        return true
    }
}

public enum FolderAnswer: Equatable {
    /// `later` only writes the answer down; it is sent when the folder runs.
    case allowed(folderID: String, later: Bool)
    case refused
    case failed
}

/// The window of one request.
public struct RequestForm: Equatable {
    public let request: FolderRequest
    public var chosen: ChosenFolder?
    public var level: FolderLevel
    public var ended = false
    /// An answer is on its way: no second press.
    public var busy = false

    public init(_ request: FolderRequest, chosen: ChosenFolder? = nil) {
        self.request = request
        self.chosen = chosen
        self.level = request.level
    }

    public var grant: FolderGrant? {
        chosen.map { KarakosLogic.folderGrant(listed: $0.listed, level: level) }
    }

    public var allowTitle: String {
        grant?.restarts == false ? Copy.allowButton : Copy.allowRestartButton
    }

    public var canAllow: Bool { chosen != nil && !ended && !busy }
    public var canRefuse: Bool { !ended && !busy }

    public var note: String {
        guard let grant = grant else { return Copy.cannotSeeNames(request.agent) }
        return grant.restarts ? Copy.restartsNote(request.agent) : Copy.sharedAlreadyNote
    }
}

extension KarakosLogic {
    public static let maxRequests = 3
    public static let maxStops = 40
    public static let maxAgentName = 60
    public static let maxFolderName = 80
    public static let maxReason = 300
    static let maxRequestsBytes = 128 * 1024

    /// One line without control characters, line breaks or marks that hide or
    /// reorder text. `limit` counts code points, not what looks like one letter,
    /// so that stacked marks cannot make a text long.
    public static func cleanText(_ text: String, limit: Int) -> String {
        var out = String.UnicodeScalarView()
        for scalar in text.unicodeScalars {
            switch scalar.value {
            case 0x061C, 0x200B...0x200F, 0x202A...0x202E, 0x2060...0x2069, 0xFEFF:
                continue
            case 0x00...0x1F, 0x7F...0x9F, 0x2028, 0x2029:
                out.append(" ")
            default:
                out.append(scalar)
            }
        }
        let clean = String(out).trimmingCharacters(in: .whitespaces)
        if clean.unicodeScalars.count <= limit { return clean }
        return String(String.UnicodeScalarView(clean.unicodeScalars.prefix(limit - 1))) + "…"
    }

    /// Exactly `count` characters of 0-9 and a-f.
    static func isHexID(_ text: String, count: Int) -> Bool {
        text.utf8.count == count && text.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    public static func isRequestID(_ text: String) -> Bool { isHexID(text, count: 10) }
    public static func isFolderID(_ text: String) -> Bool { isHexID(text, count: 8) }

    /// The two lines of `folders requests --json`: what the machine wrote, and
    /// the ids of the answers that wait to be sent. nil when it cannot be read.
    public static func parseFolderRequests(_ output: String) -> FolderRequests? {
        guard output.utf8.count <= maxRequestsBytes else { return nil }
        let lines = output.split(separator: "\n", omittingEmptySubsequences: false)
        guard let first = lines.first,
              let object = try? JSONSerialization.jsonObject(with: Data(first.utf8)),
              let root = object as? [String: Any],
              let requests = root["requests"] as? [Any],
              let stops = root["stops"] as? [Any] else {
            return nil
        }
        let answered = Set(lines.count > 1 ? lines[1].split(separator: " ").map(String.init) : [])
        var seen = answered
        var found: [FolderRequest] = []
        for entry in requests where found.count < maxRequests {
            guard let request = folderRequest(entry), seen.insert(request.id).inserted else { continue }
            found.append(request)
        }
        var stopped: [FolderStop] = []
        for entry in stops where stopped.count < maxStops {
            guard let values = entry as? [String: Any],
                  let id = values["id"] as? String, isRequestID(id),
                  let mount = values["mount"] as? String, !mount.isEmpty, mount.utf8.count <= 255 else {
                continue
            }
            stopped.append(FolderStop(id: id, mount: mount))
        }
        return FolderRequests(requests: found, stops: stopped)
    }

    private static func folderRequest(_ entry: Any) -> FolderRequest? {
        guard let values = entry as? [String: Any],
              let id = values["id"] as? String, isRequestID(id),
              let agent = values["agent"] as? String,
              let levelText = values["level"] as? String, let level = FolderLevel(rawValue: levelText),
              let reason = values["reason"] as? String else {
            return nil
        }
        var folder: String?
        if let value = values["folder"], !(value is NSNull) {
            guard let text = value as? String else { return nil }
            let clean = cleanText(text, limit: maxFolderName)
            folder = clean.isEmpty ? nil : clean
        }
        var askedAt: Date?
        if let value = values["asked_at"], !(value is NSNull) {
            guard let text = value as? String else { return nil }
            askedAt = ISO8601DateFormatter().date(from: text)
        }
        let name = cleanText(agent, limit: maxAgentName)
        return FolderRequest(id: id, agent: name.isEmpty ? Copy.assistant : name, folder: folder,
                             level: level, reason: cleanText(reason, limit: maxReason), askedAt: askedAt)
    }

    /// The script prints an empty answer also when the machine gave none, and
    /// says so. Such a fetch failed: it changes nothing on the screen.
    public static func folderRequestsUnanswered(_ stderr: String) -> Bool {
        stderr.contains("gave no answer about folder requests")
    }

    /// The listed folder that the chosen real path is. `same` compares two paths
    /// by the files they name.
    public static func listedFolder(at path: String, in list: [SharedFolder],
                                    same: (String, String) -> Bool) -> SharedFolder? {
        list.first { $0.state != "missing" && ($0.path == path || same($0.path, path)) }
    }

    public static func folderGrant(listed: SharedFolder?, level: FolderLevel) -> FolderGrant {
        guard let folder = listed else { return .add }
        if level == .change && folder.level == .look { return .raise(id: folder.id) }
        return folder.state == "ok" ? .shared(id: folder.id) : .apply(id: folder.id)
    }

    public static func folderRequestsArguments() -> [String] {
        ["folders", "requests", "--json"]
    }

    public static func folderSettleArguments(id: String, answer: FolderAnswer) -> [String] {
        let base = ["folders", "settle", id]
        switch answer {
        case .allowed(let folderID, let later):
            return base + ["allowed", folderID] + (later ? ["--later"] : [])
        case .refused:
            return base + ["refused"]
        case .failed:
            return base + ["failed"]
        }
    }

    public static func folderStopsArguments() -> [String] {
        ["folders", "stops", "--progress-json"]
    }

    /// "<agent> asks for <folder>", for the line in "Shared folders".
    public static func askTitle(_ request: FolderRequest) -> String {
        "\(request.agent) asks for \(request.folder ?? "a folder")"
    }
}

/// One waiting request in "Shared folders".
public struct AskRow: Equatable {
    public let id: String
    public let title: String
    public let since: String

    public init(id: String, title: String, since: String) {
        self.id = id
        self.title = title
        self.since = since
    }
}
