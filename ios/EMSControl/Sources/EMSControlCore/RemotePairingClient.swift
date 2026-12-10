import Foundation

public struct RemotePairingClient: Sendable {
    private let transport: any HTTPTransport
    private let now: @Sendable () -> Date

    public init() { self.init(transport: RemoteURLSessionTransport.direct) }

    public init(transport: any HTTPTransport, now: @escaping @Sendable () -> Date = Date.init) {
        self.transport = transport
        self.now = now
    }

    public func claim(
        link: RemotePairingLink, name: String, signer: any DeviceSigner, keyID: UUID
    ) async throws -> RemoteCredentials {
        struct Claim: Encodable {
            let code: String
            let name: String
            let publicKey: String
        }
        let key = signer.publicKeyX963
        guard (1...64).contains(name.count),
              name.rangeOfCharacter(from: CharacterSet.controlCharacters.union(.newlines)) == nil,
              key.count == 65, key.first == 0x04 else { throw RemotePairingError.invalidRequest }
        var request = URLRequest(url: link.lanURL.appending(path: "api/remote/devices"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder.ems.encode(Claim(code: link.code, name: name,
                                                           publicKey: key.base64EncodedString()))
        let (data, response) = try await transport.data(for: request)
        guard response.statusCode == 201 else { throw Self.claimFailure(response.statusCode, data) }
        guard let reply = try? JSONDecoder.ems.decode(ClaimResponse.self, from: data) else {
            throw RemotePairingError.invalidResponse
        }
        guard RemotePairingLink.remoteOrigin(reply.remoteUrl) == link.remoteURL, reply.pins == link.pins else {
            throw RemotePairingError.responseDoesNotMatchLink
        }
        guard let relayURL = RemotePairingLink.baseURL(reply.relayUrl, httpsOnly: true, allowsPort: true),
              let expiration = ISOTimestamp.parse(reply.expiresAt), reply.idleDays > 0,
              !reply.deviceId.isEmpty, reply.deviceId.utf8.allSatisfy({ (33...126).contains($0) }),
              reply.token.utf8.count >= 32, reply.token.utf8.allSatisfy(Self.isURLSafe) else {
            throw RemotePairingError.invalidResponse
        }
        return RemoteCredentials(
            deviceID: reply.deviceId, token: reply.token, lanURL: link.lanURL, remoteURL: link.remoteURL,
            relayURL: relayURL, pins: link.pins, keyID: keyID, expiresAt: expiration, lastRenewalAttempt: now()
        )
    }

    public func renew(_ credentials: RemoteCredentials, signer: any DeviceSigner) async throws -> Date {
        struct Renewal: Decodable { let expiresAt: String }
        let data = try await signedRequest("api/remote/devices/self/renew", method: "POST", expected: 200,
                                           credentials: credentials, signer: signer)
        guard let reply = try? JSONDecoder.ems.decode(Renewal.self, from: data),
              let expires = ISOTimestamp.parse(reply.expiresAt) else { throw RemotePairingError.invalidResponse }
        return expires
    }

    public func unpair(_ credentials: RemoteCredentials, signer: any DeviceSigner) async throws {
        _ = try await signedRequest("api/remote/devices/self", method: "DELETE", expected: 204,
                                    credentials: credentials, signer: signer)
    }

    private func signedRequest(
        _ path: String, method: String, expected: Int, credentials: RemoteCredentials, signer: any DeviceSigner
    ) async throws -> Data {
        var request = URLRequest(url: credentials.lanURL.appending(path: path))
        request.httpMethod = method
        try DeviceRequestAuthentication(deviceID: credentials.deviceID, token: credentials.token,
                                        signer: signer, now: now).sign(&request)
        let (data, response) = try await transport.data(for: request)
        switch response.statusCode {
        case expected: return data
        case 401: throw RemoteErrorResponse.deviceFailure(data: data, now: now(), route: .home)
        case 404: throw RemotePairingError.notConfigured
        case 429: throw RemotePairingError.rateLimited
        default: throw RemotePairingError.httpStatus(response.statusCode)
        }
    }

    private static func claimFailure(_ status: Int, _ data: Data) -> RemotePairingError {
        let detail = (try? JSONDecoder.ems.decode(RemoteErrorResponse.self, from: data))?.detail
        switch (status, detail) {
        case (400, "invalid_request"): return .invalidRequest
        case (403, "invalid_code"): return .invalidCode
        case (409, "too_many_devices"): return .tooManyDevices
        case (429, "rate_limited"): return .rateLimited
        case (404, _): return .notConfigured
        default: return .httpStatus(status)
        }
    }

    private static func isURLSafe(_ byte: UInt8) -> Bool {
        (65...90).contains(byte) || (97...122).contains(byte) || (48...57).contains(byte)
            || [45, 46, 95, 126].contains(byte)
    }

    private struct ClaimResponse: Decodable {
        let deviceId: String
        let token: String
        let remoteUrl: String
        let relayUrl: String
        let pins: RemotePins
        let expiresAt: String
        let idleDays: Int
    }
}
