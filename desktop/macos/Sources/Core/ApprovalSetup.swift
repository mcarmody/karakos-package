import Foundation

// The windows that set up approval from another device: what the address field
// takes, what the check of an address found, which window opens, and what the
// virtual machine is told. No AppKit, no sockets.

/// Why the text of the address field is not an address. One sentence each.
public enum AddressProblem: Equatable, CaseIterable {
    case http
    case path
    case userName
    case ipAddress
    case invalid

    public var sentence: String {
        switch self {
        case .http: return "A passkey needs HTTPS: the address cannot start with http://."
        case .path: return "Give the address without a path, for example https://approve.example."
        case .userName: return "Give the address without a user name."
        case .ipAddress: return "A passkey needs a name: an IP address does not work."
        case .invalid: return "This is not a web address. An example is https://approve.example."
        }
    }
}

public enum AddressInput: Equatable {
    case empty
    case problem(AddressProblem)
    /// As ApprovalStore.normalizedAddress writes it.
    case address(String)
}

/// What the check of an address found.
public enum AddressCheck: Equatable, CaseIterable {
    case reaches
    case noAnswer
    case noHTTPS
    case elsewhere

    public var sentence: String {
        switch self {
        case .reaches: return "The address reaches this Mac, and HTTPS works"
        case .noAnswer: return "The address does not answer"
        case .noHTTPS: return "HTTPS does not work at this address"
        case .elsewhere: return "The address leads to another computer or program"
        }
    }
}

public enum AddressState: Equatable {
    /// Not checked yet, or edited since.
    case none
    case checking
    case problem(AddressProblem)
    case result(AddressCheck)
}

/// One device in the list.
public struct DeviceRow: Equatable {
    public let id: String
    public let name: String
    public let added: String
    /// nil when the passkey was never used after it was added.
    public let used: String?

    public init(id: String, name: String, added: String, used: String? = nil) {
        self.id = id
        self.name = name
        self.added = added
        self.used = used
    }

    public var detail: String {
        "Added \(added) · " + (used.map { "Last used \($0)" } ?? "Not used yet")
    }
}

/// What the windows "phone", "qr" and "devices" show.
public struct ApprovalForm: Equatable {
    /// The text of the address field.
    public var field = ""
    public private(set) var state = AddressState.none
    /// The address that the result is about.
    public private(set) var checked: String?
    /// The number of the check that runs; an older one is ignored.
    public private(set) var run = 0
    /// Where this Mac listens.
    public var port: Int?
    /// Every port that may be used is taken.
    public var portFailed = false
    /// The link of the code that works now; nil when it has ended.
    public var invite: String?
    public var address: String?
    public var devices: [DeviceRow] = []

    public init() {}

    public var canCheck: Bool {
        state != .checking && KarakosLogic.readAddressField(field) != .empty
    }

    /// Only for the address that reached this Mac.
    public var canContinue: Bool {
        state == .result(.reaches) && checked != nil
    }

    public var canAddDevice: Bool {
        !portFailed && devices.count < ApprovalStore.maxDevices
    }

    public mutating func edit(_ text: String) {
        field = text
        state = .none
        checked = nil
        run += 1
    }

    /// The address to check and the number of this run; nil when the field
    /// holds no address, and then the sentence is shown.
    public mutating func startCheck() -> (address: String, run: Int)? {
        checked = nil
        run += 1
        switch KarakosLogic.readAddressField(field) {
        case .empty:
            state = .none
            return nil
        case .problem(let problem):
            state = .problem(problem)
            return nil
        case .address(let address):
            state = .checking
            return (address, run)
        }
    }

    public mutating func finishCheck(_ result: AddressCheck, of address: String, run number: Int) {
        // Also the address: a window that was opened again counts from the start.
        guard number == run, state == .checking,
              KarakosLogic.readAddressField(field) == .address(address) else { return }
        state = .result(result)
        checked = address
    }
}

extension KarakosLogic {
    public static let checkPath = "/.well-known/karakos-approve"
    public static let approveGuide =
        "https://github.com/mcarmody/karakos-package/blob/main/docs/APPROVE_ELSEWHERE.md#make-an-address"

    /// Takes "https://host" or "host", each with an optional port.
    public static func readAddressField(_ text: String) -> AddressInput {
        var rest = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if rest.isEmpty { return .empty }
        if let scheme = rest.range(of: "://") {
            switch rest[..<scheme.lowerBound] {
            case "https": rest = String(rest[scheme.upperBound...])
            case "http": return .problem(.http)
            default: return .problem(.invalid)
            }
        }
        if rest.hasSuffix("/") { rest.removeLast() }
        let authority = rest.prefix { $0 != "/" && $0 != "?" && $0 != "#" }
        if authority.contains("@") { return .problem(.userName) }
        if authority.count != rest.count { return .problem(.path) }
        // IPv6, with or without brackets; then a name that ends in a number.
        if rest.hasPrefix("[") || rest.filter({ $0 == ":" }).count > 1 { return .problem(.ipAddress) }
        let host = rest.prefix { $0 != ":" }
        let last = host.split(separator: ".", omittingEmptySubsequences: false).last ?? ""
        if !last.isEmpty && last.utf8.allSatisfy({ (48...57).contains($0) }) { return .problem(.ipAddress) }
        guard let address = ApprovalStore.normalizedAddress("https://" + rest) else { return .problem(.invalid) }
        return .address(address)
    }

    public static func checkURL(address: String, nonce: Data) -> URL? {
        URL(string: address + checkPath + "?n=" + Base64URL.encode(nonce))
    }

    /// `error` is the code of the URL loading system, when there was no response.
    public static func addressCheck(status: Int?, body: Data?, error: Int?, key: Data, nonce: Data) -> AddressCheck {
        if let code = error {
            switch code {
            case -1206 ... -1200, -1022: return .noHTTPS          // TLS and certificates
            case -1017, -1011: return .elsewhere                 // something that does not speak HTTP
            default: return .noAnswer
            }
        }
        guard let status = status else { return .noAnswer }
        // A program that passes requests on answers, and nothing is behind it.
        if (502...504).contains(status) { return .noAnswer }
        guard status == 200, let body = body,
              let object = try? JSONSerialization.jsonObject(with: body),
              let text = (object as? [String: Any])?["proof"] as? String,
              let proof = Base64URL.decode(text),
              proof == ApprovalService.checkProof(key: key, nonce: nonce) else { return .elsewhere }
        return .reaches
    }

    /// The window that "Answer from another device…" opens.
    public static func approvalWindow(hasAddress: Bool, devices: Int, portFailed: Bool) -> AppState {
        // Only the list says that no port is free.
        if devices > 0 || (hasAddress && portFailed) { return .devices }
        return hasAddress ? .qr : .phone
    }

    /// The server listens while an address is set, and while the window that
    /// sets one is open: the check of an address has to reach it.
    public static func approvalServerWanted(kind: InstallKind, machine: String, hasAddress: Bool,
                                            settingUp: Bool) -> Bool {
        kind == .vm && machine != "absent" && (hasAddress || settingUp)
    }

    /// The address that the card in Discord may link to: only with a device
    /// that could answer there.
    public static func cardAddress(_ address: String?, devices: Int) -> String? {
        devices > 0 ? address : nil
    }

    public static func folderApproveAddressArguments(_ address: String?) -> [String] {
        ["folders", "approve-address", address ?? "none"]
    }
}
