import Foundation

// The small part of HTTP/1.1 that the approval page needs: one request for each
// connection, GET and POST, a body with a stated length. Everything else is
// refused. The server listens on the loopback address only, but that proves
// nothing about who connects: the virtual machine reaches the loopback address
// of this Mac too, because Lima passes connections on. So every byte here is
// read as the byte of a stranger.

public struct HTTPRequest: Equatable {
    public let method: String
    public let path: String
    public let query: [String: String]
    /// Names in lower case.
    public let headers: [String: String]
    public let body: Data

    public init(method: String, path: String, query: [String: String] = [:],
                headers: [String: String] = [:], body: Data = Data()) {
        self.method = method
        self.path = path
        self.query = query
        self.headers = headers
        self.body = body
    }
}

public struct HTTPResponse: Equatable {
    public var status: Int
    public var contentType: String?
    public var setCookie: String?
    public var body: Data

    public init(status: Int, contentType: String? = nil, setCookie: String? = nil, body: Data = Data()) {
        self.status = status
        self.contentType = contentType
        self.setCookie = setCookie
        self.body = body
    }

    public func serialized() -> Data {
        var head = "HTTP/1.1 \(status) \(ApprovalHTTP.reason(status))\r\n"
        if let type = contentType { head += "Content-Type: \(type)\r\n" }
        head += "Content-Length: \(body.count)\r\nConnection: close\r\n"
        for (name, value) in ApprovalHTTP.securityHeaders {
            head += "\(name): \(value)\r\n"
        }
        if let cookie = setCookie { head += "Set-Cookie: \(cookie)\r\n" }
        head += "\r\n"
        var out = Data(head.utf8)
        out.append(body)
        return out
    }
}

public enum HTTPParse: Equatable {
    /// More bytes are needed.
    case incomplete
    /// The request is refused with this status, and nothing of it is used.
    case refused(Int)
    case request(HTTPRequest)
}

public enum ApprovalHTTP {
    public static let maxHeaderBytes = 8 * 1024
    public static let maxBodyBytes = 16 * 1024

    /// On every response, also on a refusal.
    public static let securityHeaders: [(String, String)] = [
        ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
        ("Cache-Control", "no-store"),
    ]

    public static func reason(_ status: Int) -> String {
        switch status {
        case 200: return "OK"
        case 400: return "Bad Request"
        case 401: return "Unauthorized"
        case 403: return "Forbidden"
        case 404: return "Not Found"
        case 405: return "Method Not Allowed"
        case 409: return "Conflict"
        case 413: return "Content Too Large"
        case 422: return "Unprocessable Content"
        case 431: return "Request Header Fields Too Large"
        default: return "Error"
        }
    }

    /// Headers that may appear once: a second one could be read differently by
    /// the program in front of this server.
    private static let single: Set<String> = ["host", "origin", "content-type", "content-length", "cookie"]

    public static func parse(_ data: Data) -> HTTPParse {
        let bytes = [UInt8](data.prefix(maxHeaderBytes + maxBodyBytes + 1))
        guard let end = headerEnd(bytes) else {
            return bytes.count >= maxHeaderBytes ? .refused(431) : .incomplete
        }
        guard end + 4 <= maxHeaderBytes else { return .refused(431) }

        var lines: [[UInt8]] = []
        var line: [UInt8] = []
        var index = 0
        while index < end {
            if bytes[index] == 13 {
                // A lone CR is no line break.
                guard index + 1 < bytes.count, bytes[index + 1] == 10 else { return .refused(400) }
                lines.append(line)
                line = []
                index += 2
                continue
            }
            // A lone LF, or another control character.
            guard bytes[index] == 9 || (bytes[index] >= 32 && bytes[index] != 127) else { return .refused(400) }
            line.append(bytes[index])
            index += 1
        }
        lines.append(line)

        let parts = lines[0].split(separator: 32, omittingEmptySubsequences: false).map { Array($0) }
        guard parts.count == 3 else { return .refused(400) }
        let method = text(parts[0])
        guard method == "GET" || method == "POST" else { return .refused(405) }
        // 1.0 is what some programs that pass requests on speak by default.
        let version = text(parts[2])
        guard version == "HTTP/1.1" || version == "HTTP/1.0" else { return .refused(400) }
        guard let target = safeTarget(parts[1]) else { return .refused(400) }

        var headers: [String: String] = [:]
        for header in lines.dropFirst() {
            guard let colon = header.firstIndex(of: 58), colon > 0,
                  header[..<colon].allSatisfy(isTokenByte) else { return .refused(400) }
            let name = text(Array(header[..<colon])).lowercased()
            var value = header[(colon + 1)...]
            while let first = value.first, first == 32 || first == 9 { value = value.dropFirst() }
            while let last = value.last, last == 32 || last == 9 { value = value.dropLast() }
            if name == "transfer-encoding" { return .refused(400) }
            if let earlier = headers[name] {
                if single.contains(name) { return .refused(400) }
                headers[name] = earlier + ", " + text(Array(value))
            } else {
                headers[name] = text(Array(value))
            }
        }

        var length = 0
        if let stated = headers["content-length"] {
            let digits = [UInt8](stated.utf8)
            guard !digits.isEmpty, digits.count <= 9, digits.allSatisfy({ (48...57).contains($0) }),
                  let value = Int(stated) else { return .refused(400) }
            guard value <= maxBodyBytes else { return .refused(413) }
            length = value
        }
        let start = end + 4
        guard bytes.count - start >= length else { return .incomplete }

        let pieces = target.split(separator: "?", maxSplits: 1, omittingEmptySubsequences: false)
        var query: [String: String] = [:]
        if pieces.count == 2 {
            for pair in pieces[1].split(separator: "&") {
                let sides = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
                if sides.count == 2 { query[String(sides[0])] = String(sides[1]) }
            }
        }
        return .request(HTTPRequest(method: method, path: String(pieces[0]), query: query, headers: headers,
                                    body: Data(bytes[start..<(start + length)])))
    }

    private static func headerEnd(_ bytes: [UInt8]) -> Int? {
        guard bytes.count >= 4 else { return nil }
        for index in 0...(bytes.count - 4)
        where bytes[index] == 13 && bytes[index + 1] == 10 && bytes[index + 2] == 13 && bytes[index + 3] == 10 {
            return index
        }
        return nil
    }

    /// The target as text, or nil when it could name something else after a
    /// program in between has decoded it.
    private static func safeTarget(_ bytes: [UInt8]) -> String? {
        guard bytes.first == 47, bytes.allSatisfy({ (33...126).contains($0) && $0 != 92 }) else { return nil }
        let target = text(bytes)
        let lower = target.lowercased()
        for part in ["..", "%2f", "%5c", "%2e", "%7f", "%0", "%1"] where lower.contains(part) {
            return nil
        }
        return target
    }

    private static func isTokenByte(_ byte: UInt8) -> Bool {
        switch byte {
        case 48...57, 65...90, 97...122: return true
        default: return "!#$%&'*+-.^_`|~".utf8.contains(byte)
        }
    }

    private static func text(_ bytes: [UInt8]) -> String {
        String(bytes: bytes, encoding: .isoLatin1) ?? ""
    }
}
