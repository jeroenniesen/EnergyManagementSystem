import Foundation

public enum RemoteAccessFailure: Error, Equatable, Sendable {
    case noInternet
    case relayUnreachable
    case miniOffline
    case remoteAccessOff
    case pinMismatch
    case notAvailableAway
    case homeLoginRequired
    case pairAgain
    case pairAgainAtHome
    case clockOff
    case untrustedCertificate
}

public enum RemotePairingError: Error, Equatable, Sendable {
    case invalidLink
    case unsupportedVersion
    case invalidRequest
    case invalidCode
    case tooManyDevices
    case rateLimited
    case notConfigured
    case responseDoesNotMatchLink
    case pairingChanged
    case invalidResponse
    case httpStatus(Int)
    case connectionFailed
    case credentialStoreFailed
}

struct RemoteErrorResponse: Decodable {
    let detail: String
    let serverTime: Double?

    static func deviceFailure(data: Data, now: Date, route: ConnectionRoute) -> RemoteAccessFailure {
        let error = try? JSONDecoder.ems.decode(Self.self, from: data)
        if error?.detail == "bad_signature", let serverTime = error?.serverTime,
           abs(serverTime - now.timeIntervalSince1970) > 300 {
            return .clockOff
        }
        return route == .away || error?.detail == "device_expired" ? .pairAgainAtHome : .pairAgain
    }
}

actor RemoteFailureClassifier {
    let relayURL: URL
    let probe: any HTTPTransport
    private var relayCheck: Task<Result<Int, Error>, Never>?

    init(relayURL: URL, probe: any HTTPTransport) {
        self.relayURL = relayURL
        self.probe = probe
    }

    func failure(for error: Error) async -> Error {
        if error is RemoteAccessFailure || error is CancellationError || Task.isCancelled { return error }
        guard let networkError = error as? URLError else { return error }
        switch networkError.code {
        case .cancelled:
            return error
        case .notConnectedToInternet, .dataNotAllowed, .internationalRoamingOff:
            return RemoteAccessFailure.noInternet
        case .serverCertificateHasBadDate, .serverCertificateUntrusted, .serverCertificateHasUnknownRoot,
             .serverCertificateNotYetValid, .clientCertificateRejected, .clientCertificateRequired:
            return RemoteAccessFailure.untrustedCertificate
        default:
            break
        }
        switch await checkRelay() {
        case .success(200):
            return RemoteAccessFailure.miniOffline
        case .failure(let relayError as URLError) where relayError.code == networkError.code:
            switch networkError.code {
            case .timedOut, .networkConnectionLost, .cannotFindHost, .dnsLookupFailed:
                return RemoteAccessFailure.noInternet
            default:
                break
            }
        default:
            break
        }
        return RemoteAccessFailure.relayUnreachable
    }

    private func checkRelay() async -> Result<Int, Error> {
        if let relayCheck { return await relayCheck.value }
        let check = Task<Result<Int, Error>, Never> { [relayURL, probe] in
            do {
                return .success(try await RemoteHealth.status(baseURL: relayURL, path: "health", transport: probe))
            } catch {
                return .failure(error)
            }
        }
        relayCheck = check
        defer { relayCheck = nil }
        return await check.value
    }
}

enum RemoteHealth {
    static func status(baseURL: URL, path: String, transport: any HTTPTransport) async throws -> Int {
        var request = URLRequest(url: baseURL.appending(path: path), cachePolicy: .reloadIgnoringLocalCacheData,
                                 timeoutInterval: 1.5)
        request.httpMethod = "GET"
        return try await transport.data(for: request).1.statusCode
    }
}
