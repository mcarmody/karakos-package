import CryptoKit
import Foundation

// Passkey (WebAuthn) checks, after "Web Authentication Level 3",
// https://www.w3.org/TR/webauthn-3/. The step numbers below are those of
// section 7.1 (registering) and 7.2 (verifying an assertion). Only ES256 and
// attestation "none" are taken. Every input comes from a stranger.

public enum Base64URL {
    public static func encode(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    /// Without padding, and only the characters of base64url.
    public static func decode(_ text: String) -> Data? {
        let bytes = text.utf8
        guard bytes.count % 4 != 1, bytes.allSatisfy({ byte in
            (48...57).contains(byte) || (65...90).contains(byte) || (97...122).contains(byte)
                || byte == 45 || byte == 95
        }) else { return nil }
        var standard = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        while standard.utf8.count % 4 != 0 { standard += "=" }
        return Data(base64Encoded: standard)
    }
}

public enum CBORKey: Hashable {
    case int(Int)
    case text(String)
}

public indirect enum CBORValue: Equatable {
    case int(Int)
    case bytes(Data)
    case text(String)
    case array([CBORValue])
    case map([CBORKey: CBORValue])
    case bool(Bool)
    case null
}

/// As much of CBOR (RFC 8949) as a passkey needs: no tags, no floating point,
/// no indefinite lengths. Each length is compared with what is there before it
/// is used.
public enum CBOR {
    public static let maxDepth = 4
    public static let maxBytes = 4 * 1024

    /// Exactly one item that fills `data`.
    public static func decode(_ data: Data) -> CBORValue? {
        guard data.count <= maxBytes else { return nil }
        let bytes = [UInt8](data)
        var offset = 0
        guard let value = item(bytes, &offset), offset == bytes.count else { return nil }
        return value
    }

    /// One item at `offset`, which then stands behind it.
    static func item(_ bytes: [UInt8], _ offset: inout Int, depth: Int = 1) -> CBORValue? {
        guard depth <= maxDepth, offset >= 0, offset < bytes.count else { return nil }
        let head = bytes[offset]
        offset += 1
        let major = head >> 5
        let info = head & 0x1F
        if major == 7 {
            switch info {
            case 20: return .bool(false)
            case 21: return .bool(true)
            case 22: return .null
            default: return nil
            }
        }
        var argument: UInt64 = 0
        switch info {
        case 0...23:
            argument = UInt64(info)
        case 24...27:
            let count = 1 << Int(info - 24)
            guard count <= bytes.count - offset else { return nil }
            for byte in bytes[offset..<(offset + count)] { argument = argument << 8 | UInt64(byte) }
            offset += count
        default:
            return nil
        }
        guard argument <= UInt64(Int32.max) else { return nil }
        let number = Int(argument)
        switch major {
        case 0:
            return .int(number)
        case 1:
            return .int(-1 - number)
        case 2, 3:
            guard number <= bytes.count - offset else { return nil }
            let slice = bytes[offset..<(offset + number)]
            offset += number
            if major == 2 { return .bytes(Data(slice)) }
            return String(bytes: slice, encoding: .utf8).map(CBORValue.text)
        case 4:
            guard number <= bytes.count - offset else { return nil }
            var items: [CBORValue] = []
            for _ in 0..<number {
                guard let value = item(bytes, &offset, depth: depth + 1) else { return nil }
                items.append(value)
            }
            return .array(items)
        case 5:
            guard number <= (bytes.count - offset) / 2 else { return nil }
            var map: [CBORKey: CBORValue] = [:]
            for _ in 0..<number {
                let key: CBORKey
                switch item(bytes, &offset, depth: depth + 1) {
                case .int(let value): key = .int(value)
                case .text(let value): key = .text(value)
                default: return nil
                }
                guard map[key] == nil, let value = item(bytes, &offset, depth: depth + 1) else { return nil }
                map[key] = value
            }
            return .map(map)
        default:
            return nil
        }
    }
}

public enum PasskeyFailure: Error, Equatable {
    case clientData
    case type
    case challenge
    case origin
    case crossOrigin
    case authData
    case hostHash
    case userNotPresent
    case userNotVerified
    case backupState
    case attestation
    case credentialData
    case algorithm
    case key
    case signature
    case counter
}

public enum Passkey {
    /// What the ceremony was started with.
    public struct Expected {
        public let challenge: Data
        public let origin: String
        public let rpID: String

        public init(challenge: Data, origin: String, rpID: String) {
            self.challenge = challenge
            self.origin = origin
            self.rpID = rpID
        }
    }

    public struct Registration: Equatable {
        public let credentialID: Data
        /// The P-256 point, uncompressed (65 bytes).
        public let publicKey: Data
        public let signCount: UInt32
    }

    static let maxClientDataBytes = 4 * 1024
    static let maxCredentialIDBytes = 1023
    private static let userPresent: UInt8 = 0x01
    private static let userVerified: UInt8 = 0x04
    private static let backupEligible: UInt8 = 0x08
    private static let backedUp: UInt8 = 0x10
    private static let hasCredential: UInt8 = 0x40
    private static let hasExtensions: UInt8 = 0x80

    /// The challenge that a response says it answers. Nothing is checked yet:
    /// it only finds what was given out.
    public static func challenge(of clientDataJSON: Data) -> Data? {
        guard let client = clientData(clientDataJSON), let text = client["challenge"] as? String else { return nil }
        return Base64URL.decode(text)
    }

    /// Section 7.1. Steps 1 to 4 are the page's.
    public static func verifyRegistration(clientDataJSON: Data, attestationObject: Data,
                                          expected: Expected) -> Result<Registration, PasskeyFailure> {
        // Steps 5 and 6: decode the text and parse the JSON.
        guard let client = clientData(clientDataJSON) else { return .failure(.clientData) }
        // Steps 7 to 11: type, challenge, origin, and no frame of another origin.
        if let failure = checkClientData(client, type: "webauthn.create", expected: expected) {
            return .failure(failure)
        }
        // Step 12 (the hash of clientDataJSON) is only needed to check an
        // attestation signature, and "none" has none.
        // Step 13: decode the attestation object.
        guard case .map(let object)? = CBOR.decode(attestationObject),
              case .text(let format)? = object[.text("fmt")],
              case .map(let statement)? = object[.text("attStmt")],
              case .bytes(let authData)? = object[.text("authData")] else {
            return .failure(.attestation)
        }
        let bytes = [UInt8](authData)
        guard bytes.count >= 37 else { return .failure(.authData) }
        let flags = bytes[32]
        // Steps 14 to 17: the host, user present, user verified, backup flags.
        if let failure = checkAuthData(bytes, expected: expected) { return .failure(failure) }
        // Steps 18 and 19 (backup policy): none here.
        // The attested credential data, with the length that it states.
        guard flags & hasCredential != 0, bytes.count >= 55 else { return .failure(.credentialData) }
        let length = Int(bytes[53]) << 8 | Int(bytes[54])
        // Step 28: at most 1023 bytes.
        guard length >= 1, length <= maxCredentialIDBytes, length <= bytes.count - 55 else {
            return .failure(.credentialData)
        }
        let credentialID = Data(bytes[55..<(55 + length)])
        var offset = 55 + length
        guard case .map(let cose)? = CBOR.item(bytes, &offset) else { return .failure(.credentialData) }
        if flags & hasExtensions != 0 {
            guard case .map? = CBOR.item(bytes, &offset) else { return .failure(.authData) }
        }
        guard offset == bytes.count else { return .failure(.authData) }
        // Step 20: the algorithm is one that was asked for, ES256 only.
        guard cose[.int(3)] == .int(-7) else { return .failure(.algorithm) }
        // kty EC2, curve P-256, two coordinates of 32 bytes that are a point of it.
        guard cose[.int(1)] == .int(2), cose[.int(-1)] == .int(1),
              case .bytes(let x)? = cose[.int(-2)], x.count == 32,
              case .bytes(let y)? = cose[.int(-3)], y.count == 32 else {
            return .failure(.key)
        }
        var point = Data([0x04])
        point.append(x)
        point.append(y)
        guard (try? P256.Signing.PublicKey(x963Representation: point)) != nil else { return .failure(.key) }
        // Steps 21 to 27: attestation "none" was asked for; the client removes
        // any other statement, and nothing else is accepted.
        guard format == "none", statement.isEmpty else { return .failure(.attestation) }
        // Step 29 (not registered yet) and step 30 (keep the record) are the
        // caller's. Step 31: no extension was asked for.
        return .success(Registration(credentialID: credentialID, publicKey: point, signCount: counter(bytes)))
    }

    /// Section 7.2. Steps 1 to 6 (which credential and whose it is) are the
    /// caller's. Returns the new sign counter.
    public static func verifyAssertion(clientDataJSON: Data, authenticatorData: Data, signature: Data,
                                       publicKey: Data, signCount: UInt32,
                                       expected: Expected) -> Result<UInt32, PasskeyFailure> {
        // Steps 7 to 9: the three values; decode and parse the client data.
        guard let client = clientData(clientDataJSON) else { return .failure(.clientData) }
        // Steps 10 to 14: type, challenge, origin, and no frame of another origin.
        if let failure = checkClientData(client, type: "webauthn.get", expected: expected) {
            return .failure(failure)
        }
        let bytes = [UInt8](authenticatorData)
        guard bytes.count >= 37, bytes.count <= CBOR.maxBytes else { return .failure(.authData) }
        // Steps 15 to 18: the host, user present, user verified, backup flags.
        if let failure = checkAuthData(bytes, expected: expected) { return .failure(failure) }
        guard bytes[32] & hasCredential == 0 else { return .failure(.authData) }
        var offset = 37
        if bytes[32] & hasExtensions != 0 {
            guard case .map? = CBOR.item(bytes, &offset) else { return .failure(.authData) }
        }
        guard offset == bytes.count else { return .failure(.authData) }
        // Step 19 (backup state against the record): not kept.
        // Step 20: the hash of the client data.
        var signed = authenticatorData
        signed.append(Data(SHA256.hash(data: clientDataJSON)))
        // Step 21: the signature, ASN.1 DER, over authData || hash.
        guard let key = try? P256.Signing.PublicKey(x963Representation: publicKey) else { return .failure(.key) }
        guard let parsed = try? P256.Signing.ECDSASignature(derRepresentation: signature),
              key.isValidSignature(parsed, for: signed) else { return .failure(.signature) }
        // Step 22: a counter that does not grow may be a copy of the passkey.
        let new = counter(bytes)
        if (new != 0 || signCount != 0) && new <= signCount { return .failure(.counter) }
        // Step 23 (extensions): none asked for.
        return .success(new)
    }

    private static func clientData(_ json: Data) -> [String: Any]? {
        guard json.count <= maxClientDataBytes else { return nil }
        var text = json
        // Step 5 / step 8: a byte order mark is stripped.
        if text.starts(with: [0xEF, 0xBB, 0xBF]) { text = text.dropFirst(3) }
        return (try? JSONSerialization.jsonObject(with: Data(text))) as? [String: Any]
    }

    private static func checkClientData(_ client: [String: Any], type: String,
                                        expected: Expected) -> PasskeyFailure? {
        guard client["type"] as? String == type else { return .type }
        guard client["challenge"] as? String == Base64URL.encode(expected.challenge) else { return .challenge }
        guard client["origin"] as? String == expected.origin else { return .origin }
        if let cross = client["crossOrigin"], (cross as? Bool) != false { return .crossOrigin }
        // No page may hold this one in a frame.
        if client["topOrigin"] != nil { return .crossOrigin }
        return nil
    }

    private static func checkAuthData(_ bytes: [UInt8], expected: Expected) -> PasskeyFailure? {
        guard Data(bytes[0..<32]) == Data(SHA256.hash(data: Data(expected.rpID.utf8))) else { return .hostHash }
        let flags = bytes[32]
        guard flags & userPresent != 0 else { return .userNotPresent }
        guard flags & userVerified != 0 else { return .userNotVerified }
        if flags & backupEligible == 0 && flags & backedUp != 0 { return .backupState }
        return nil
    }

    private static func counter(_ bytes: [UInt8]) -> UInt32 {
        bytes[33..<37].reduce(0) { $0 << 8 | UInt32($1) }
    }
}
