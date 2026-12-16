import Foundation

public struct PairingPayload: Equatable {
    public let baseURL: URL
    public let serverLabel: String?

    public init(baseURL: URL, serverLabel: String?) {
        self.baseURL = baseURL
        self.serverLabel = serverLabel
    }
}

public enum ServerDiscoveryError: Error, Equatable {
    case invalidPayload
    case invalidURL
    case tokenNotAllowed
}

extension ServerDiscoveryError: LocalizedError {
    public var errorDescription: String? {
        switch self {
        case .invalidPayload:
            "Use a valid EMS pairing payload."
        case .invalidURL:
            "Use a valid EMS server URL."
        case .tokenNotAllowed:
            "Pairing payloads cannot include tokens."
        }
    }
}

public struct ServerDiscovery {
    public init() {}

    public func normalizedManualURL(_ input: String) throws -> URL {
        let trimmed = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw ServerDiscoveryError.invalidURL
        }

        guard let components = URLComponents(string: trimmed) else {
            throw ServerDiscoveryError.invalidURL
        }

        try rejectEmbeddedToken(in: components)

        guard let validatedURL = try? ServerAddressValidator.validatedBaseURL(trimmed),
              var normalizedComponents = URLComponents(url: validatedURL, resolvingAgainstBaseURL: false)
        else {
            throw ServerDiscoveryError.invalidURL
        }

        if normalizedComponents.path == "/" {
            normalizedComponents.path = ""
        }

        if normalizedComponents.percentEncodedQuery?.isEmpty == true {
            normalizedComponents.percentEncodedQuery = nil
        }

        guard let url = normalizedComponents.url else {
            throw ServerDiscoveryError.invalidURL
        }

        return url
    }

    public func parsePairingPayload(_ raw: String) throws -> PairingPayload {
        let allowedKeys: Set<String> = ["base_url", "server_label", "token", "access_token", "api_key"]

        struct RawPayload: Decodable {
            let baseURL: String
            let serverLabel: String?
            let token: String?
            let accessToken: String?
            let apiKey: String?

            enum CodingKeys: String, CodingKey {
                case baseURL = "base_url"
                case serverLabel = "server_label"
                case token
                case accessToken = "access_token"
                case apiKey = "api_key"
            }
        }

        let data = Data(raw.utf8)
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw ServerDiscoveryError.invalidPayload
        }
        guard Set(object.keys).isSubset(of: allowedKeys) else {
            throw ServerDiscoveryError.invalidPayload
        }

        let payload: RawPayload
        do {
            payload = try JSONDecoder().decode(RawPayload.self, from: data)
        } catch {
            throw ServerDiscoveryError.invalidPayload
        }

        guard payload.token == nil, payload.accessToken == nil, payload.apiKey == nil else {
            throw ServerDiscoveryError.tokenNotAllowed
        }

        let url = try normalizedManualURL(payload.baseURL)
        guard url.query() == nil, url.fragment() == nil else {
            throw ServerDiscoveryError.invalidPayload
        }
        return PairingPayload(
            baseURL: url,
            serverLabel: payload.serverLabel?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty
        )
    }

    private func rejectEmbeddedToken(in components: URLComponents) throws {
        if components.user != nil || components.password != nil {
            throw ServerDiscoveryError.tokenNotAllowed
        }

        let forbiddenQueryNames: Set<String> = [
            "access_token",
            "api_key",
            "apikey",
            "token"
        ]

        let queryItems = components.queryItems ?? []
        if queryItems.contains(where: { forbiddenQueryNames.contains($0.name.lowercased()) }) {
            throw ServerDiscoveryError.tokenNotAllowed
        }
    }
}

private extension String {
    var nilIfEmpty: String? {
        isEmpty ? nil : self
    }
}

/// EMS announces itself on the home network as a DNS-SD service (server: `ems/advertise.py`).
/// The app browses for it only when the user taps "Find on home network".
public enum LanServerAddress {
    public static let serviceType = "_hems._tcp"

    /// Base URL for a resolved service, or nil when it isn't a usable LAN address.
    /// `host` is the resolved endpoint's description; an interface scope ("%en0") is dropped.
    /// Only IPv4 addresses and host names are accepted (the app's address rules allow no IPv6
    /// link-local), and the result passes the same validation as a typed address.
    public static func baseURL(host rawHost: String, port: UInt16) -> URL? {
        var host = rawHost.trimmingCharacters(in: .whitespacesAndNewlines)
        if let scope = host.firstIndex(of: "%") {
            host = String(host[..<scope])
        }
        guard port > 0, !host.isEmpty, !host.contains(":"), !host.contains("/") else {
            return nil
        }
        return try? ServerDiscovery().normalizedManualURL("http://\(host):\(port)")
    }
}
