import Foundation
import Network

public struct RemotePins: Codable, Equatable, Sendable {
    public let primary: String
    public let backup: String

    static func isValid(_ pin: String) -> Bool {
        guard let data = Data(base64Encoded: pin), data.count == 32 else { return false }
        return data.base64EncodedString() == pin
    }
}

public struct RemotePairingLink: Equatable, Sendable {
    public let code: String
    public let lanURL: URL
    public let remoteURL: URL
    public let pins: RemotePins

    public static let scheme = "emscontrol"

    public static func recognizes(_ raw: String) -> Bool {
        raw.lowercased().hasPrefix(scheme + ":")
    }

    public init(_ raw: String) throws {
        guard let url = URL(string: raw, encodingInvalidCharacters: false),
              let link = URLComponents(url: url, resolvingAgainstBaseURL: false),
              link.scheme?.lowercased() == Self.scheme, link.percentEncodedHost?.lowercased() == "pair",
              link.user == nil, link.password == nil, link.rangeOfPort == nil,
              link.percentEncodedPath.isEmpty, link.fragment == nil,
              let items = link.queryItems else { throw RemotePairingError.invalidLink }

        var fields: [String: String] = [:]
        for item in items {
            guard let value = item.value, fields.updateValue(value, forKey: item.name) == nil else {
                throw RemotePairingError.invalidLink
            }
        }
        guard let version = fields["v"], !version.isEmpty else { throw RemotePairingError.invalidLink }
        guard version == "1" else { throw RemotePairingError.unsupportedVersion }
        guard Set(fields.keys) == ["v", "c", "lan", "r", "p", "b"],
              let code = fields["c"], code.utf8.count == 26,
              code.utf8.allSatisfy({ (65...90).contains($0) || (50...57).contains($0) }),
              let lan = fields["lan"], let lanURL = Self.baseURL(lan, httpsOnly: false),
              let remote = fields["r"], let remoteURL = Self.remoteOrigin(remote),
              !Self.isSameHTTPSOrigin(lanURL, remoteURL),
              let primary = fields["p"], RemotePins.isValid(primary),
              let backup = fields["b"], RemotePins.isValid(backup) else {
            throw RemotePairingError.invalidLink
        }

        self.code = code
        self.lanURL = lanURL
        self.remoteURL = remoteURL
        self.pins = RemotePins(primary: primary, backup: backup)
    }

    static func remoteOrigin(_ raw: String) -> URL? {
        guard let url = baseURL(raw, httpsOnly: true),
              var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        components.scheme = components.scheme?.lowercased()
        components.host = components.host?.lowercased()
        components.path = ""
        return components.url
    }

    static func baseURL(_ raw: String, httpsOnly: Bool, allowsPort: Bool = false) -> URL? {
        guard let url = URL(string: raw, encodingInvalidCharacters: false),
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let scheme = components.scheme?.lowercased(),
              scheme == "https" || (!httpsOnly && scheme == "http"),
              let host = components.host, isValidHost(host), components.percentEncodedHost == host,
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              isValidBasePath(components, originOnly: httpsOnly),
              let authority = raw.range(of: "://").map({ raw[$0.upperBound...].prefix { $0 != "/" } }),
              !authority.hasSuffix(":") else { return nil }

        // Test the authority too: URLComponents.port is nil for a port larger than Int.max.
        let afterBrackets = authority.split(separator: "]", maxSplits: 1, omittingEmptySubsequences: false)
        if afterBrackets.last?.contains(":") == true {
            guard !httpsOnly || allowsPort, let port = components.port,
                  (1...65535).contains(port) else { return nil }
        }
        return url
    }

    private static func isValidBasePath(_ components: URLComponents, originOnly: Bool) -> Bool {
        if originOnly {
            return components.percentEncodedPath.isEmpty || components.percentEncodedPath == "/"
        }
        let path = components.path
        return path.rangeOfCharacter(from: .controlCharacters) == nil
            && !path.split(separator: "/").contains(where: { $0 == "." || $0 == ".." })
    }

    private static func isSameHTTPSOrigin(_ lan: URL, _ remote: URL) -> Bool {
        lan.scheme?.lowercased() == "https" && (lan.port ?? 443) == 443
            && lan.host?.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
                == remote.host?.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
    }

    private static func isValidHost(_ host: String) -> Bool {
        if host.hasPrefix("["), host.hasSuffix("]") {
            return IPv6Address(String(host.dropFirst().dropLast())) != nil
        }
        let name = host.hasSuffix(".") ? host.dropLast() : host[...]
        let labels = name.split(separator: ".", omittingEmptySubsequences: false)
        if labels.count > 1, name.utf8.allSatisfy({ (48...57).contains($0) || $0 == 46 }) {
            return IPv4Address(String(name)) != nil
        }
        return !labels.isEmpty && name.utf8.count <= 253 && labels.allSatisfy { label in
            (1...63).contains(label.utf8.count) && label.first != "-" && label.last != "-"
                && label.utf8.allSatisfy {
                    (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 45
                }
        }
    }
}

public struct RemotePairingRequest: Identifiable, Sendable {
    public let id = UUID()
    public let link: RemotePairingLink
    let replacingKeyID: UUID?

    public var replacesExistingPairing: Bool { replacingKeyID != nil }
}
