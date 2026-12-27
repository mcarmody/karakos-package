import CryptoKit
import Foundation

// The devices that may answer from elsewhere, and the address that they use.
// The file belongs to the app outside the virtual machine
// ($APP_SUPPORT/approval.json, which no shared folder may hold).

public struct ApprovalDevice: Codable, Equatable {
    public let id: String
    public let credentialID: Data
    /// The P-256 point, uncompressed.
    public let publicKey: Data
    public let name: String
    public let added: Date
    public var lastUsed: Date?
    public var signCount: UInt32

    enum CodingKeys: String, CodingKey {
        case id
        case credentialID = "credential_id"
        case publicKey = "public_key"
        case name
        case added
        case lastUsed = "last_used"
        case signCount = "sign_count"
    }

    public init(id: String, credentialID: Data, publicKey: Data, name: String, added: Date,
                lastUsed: Date? = nil, signCount: UInt32 = 0) {
        self.id = id
        self.credentialID = credentialID
        self.publicKey = publicKey
        self.name = name
        self.added = added
        self.lastUsed = lastUsed
        self.signCount = signCount
    }
}

private struct ApprovalData: Codable {
    var address: String?
    var port: Int?
    var checkKey: Data
    var devices: [ApprovalDevice]

    enum CodingKeys: String, CodingKey {
        case address
        case port
        case checkKey = "check_key"
        case devices
    }
}

public enum ApprovalStoreFailure: Error, Equatable {
    case damaged
    case address
    case full
}

public final class ApprovalStore {
    public static let maxDevices = 10
    static let keyBytes = 32

    private let url: URL
    private let lock = NSLock()
    private var data: ApprovalData

    /// Where a damaged file is kept for a person to look at.
    public static func damagedURL(for url: URL) -> URL {
        url.appendingPathExtension("damaged")
    }

    /// No file is an empty store. A file that cannot be read is never an empty
    /// store: it stays where it is, a copy is kept beside it, and this throws.
    public init(url: URL, random: (Int) -> Data = ApprovalStore.secureRandom) throws {
        self.url = url
        if !FileManager.default.fileExists(atPath: url.path) {
            data = ApprovalData(address: nil, port: nil, checkKey: random(Self.keyBytes), devices: [])
            return
        }
        guard let raw = try? Data(contentsOf: url), let read = Self.parse(raw) else {
            let copy = Self.damagedURL(for: url)
            try? FileManager.default.removeItem(at: copy)
            try? FileManager.default.copyItem(at: url, to: copy)
            throw ApprovalStoreFailure.damaged
        }
        data = read
    }

    public static func secureRandom(_ count: Int) -> Data {
        var generator = SystemRandomNumberGenerator()
        return Data((0..<count).map { _ in UInt8.random(in: 0...255, using: &generator) })
    }

    private static func parse(_ raw: Data) -> ApprovalData? {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        guard let read = try? decoder.decode(ApprovalData.self, from: raw),
              read.checkKey.count == keyBytes,
              read.devices.count <= maxDevices,
              read.address.map({ normalizedAddress($0) == $0 }) ?? true else { return nil }
        return read
    }

    // MARK: The address

    /// "https://host" or "https://host:port" in lower case, or nil. A passkey
    /// belongs to a host name, so an IP address is not one.
    public static func normalizedAddress(_ text: String) -> String? {
        var rest = text.trimmingCharacters(in: .whitespaces).lowercased()
        guard rest.hasPrefix("https://") else { return nil }
        rest.removeFirst("https://".count)
        if rest.hasSuffix("/") { rest.removeLast() }
        let pieces = rest.split(separator: ":", omittingEmptySubsequences: false).map(String.init)
        guard pieces.count <= 2 else { return nil }
        let labels = pieces[0].split(separator: ".", omittingEmptySubsequences: false)
        guard pieces[0].utf8.count <= 253, labels.allSatisfy({ label in
            !label.isEmpty && label.utf8.count <= 63 && label.first != "-" && label.last != "-"
                && label.utf8.allSatisfy { (97...122).contains($0) || (48...57).contains($0) || $0 == 45 }
        }), let last = labels.last, !last.utf8.allSatisfy({ (48...57).contains($0) }) else { return nil }
        var port = ""
        if pieces.count == 2 {
            guard let number = Int(pieces[1]), (1...65535).contains(number), pieces[1] == String(number) else { return nil }
            if number != 443 { port = ":\(number)" }
        }
        return "https://" + pieces[0] + port
    }

    /// The host of a normalized address with its port: what a "Host" header holds.
    public static func authority(of address: String) -> String {
        String(address.dropFirst("https://".count))
    }

    /// The host without the port: the relying party of the passkeys.
    public static func host(of address: String) -> String {
        String(authority(of: address).prefix { $0 != ":" })
    }

    public var address: String? { locked { data.address } }
    public var port: Int? { locked { data.port } }
    public var checkKey: Data { locked { data.checkKey } }
    public var devices: [ApprovalDevice] { locked { data.devices } }

    /// One random user id for this Mac, made from the key that stays on it.
    public var userID: Data {
        let code = HMAC<SHA256>.authenticationCode(for: Data("karakos-approve-user".utf8),
                                                   using: SymmetricKey(data: checkKey))
        return Data(Data(code).prefix(16))
    }

    /// Whether `setAddress` would remove devices, so that a window can ask first.
    public func wouldRemoveDevices(address: String) -> Bool {
        guard let new = Self.normalizedAddress(address) else { return false }
        return locked { !data.devices.isEmpty && data.address.map(Self.host) != Self.host(of: new) }
    }

    /// Another host removes all devices: a passkey belongs to its host.
    public func setAddress(_ address: String) throws {
        guard let new = Self.normalizedAddress(address) else { throw ApprovalStoreFailure.address }
        try change { data in
            if data.address.map(Self.host) != Self.host(of: new) { data.devices = [] }
            data.address = new
        }
    }

    public func setPort(_ port: Int) throws {
        try change { $0.port = port }
    }

    public func device(credentialID: Data) -> ApprovalDevice? {
        devices.first { $0.credentialID == credentialID }
    }

    public func device(id: String) -> ApprovalDevice? {
        devices.first { $0.id == id }
    }

    public func add(_ device: ApprovalDevice) throws {
        try change { data in
            guard data.devices.count < Self.maxDevices else { throw ApprovalStoreFailure.full }
            data.devices.append(device)
        }
    }

    public func remove(id: String) throws {
        try change { $0.devices.removeAll { $0.id == id } }
    }

    /// The counter after a passkey was used. It is compared again here, under
    /// the lock: two answers with the same counter must not both pass.
    public func used(id: String, signCount: UInt32, at date: Date) throws -> Bool {
        var accepted = false
        try change { data in
            guard let index = data.devices.firstIndex(where: { $0.id == id }) else { return }
            let old = data.devices[index].signCount
            if (signCount != 0 || old != 0) && signCount <= old { return }
            data.devices[index].signCount = signCount
            data.devices[index].lastUsed = date
            accepted = true
        }
        return accepted
    }

    private func locked<T>(_ read: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return read()
    }

    /// The memory changes only when the file did.
    private func change(_ edit: (inout ApprovalData) throws -> Void) throws {
        lock.lock()
        defer { lock.unlock() }
        var next = data
        try edit(&next)
        try write(next)
        data = next
    }

    /// Written to a new file that only this account can read, then moved.
    private func write(_ next: ApprovalData) throws {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        let raw = try encoder.encode(next)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let temporary = url.path + ".new"
        unlink(temporary)
        let descriptor = open(temporary, O_WRONLY | O_CREAT | O_EXCL, 0o600)
        guard descriptor >= 0 else { throw CocoaError(.fileWriteUnknown) }
        let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        try handle.write(contentsOf: raw)
        try handle.synchronize()
        try handle.close()
        guard rename(temporary, url.path) == 0 else { throw CocoaError(.fileWriteUnknown) }
    }
}
