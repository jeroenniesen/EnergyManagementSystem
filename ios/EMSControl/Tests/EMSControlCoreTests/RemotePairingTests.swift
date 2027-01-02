import CryptoKit
import Foundation
import Security
import Testing
import os
@testable import EMSControlCore

private let lan = URL(string: "http://192.168.10.20:8080")!
private let remote = URL(string: "https://mini.home.example.test")!
private let relay = URL(string: "https://relay.example.test")!
private let code = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
private let primary = Data(repeating: 255, count: 32).base64EncodedString()
private let backup = Data(repeating: 1, count: 32).base64EncodedString()
private let epoch = Date(timeIntervalSince1970: 1_796_922_000)

private func pairingURL(_ change: (inout [URLQueryItem]) -> Void = { _ in }) -> String {
    var url = URLComponents()
    url.scheme = "emscontrol"
    url.host = "pair"
    var items = [
        URLQueryItem(name: "v", value: "1"),
        URLQueryItem(name: "c", value: code),
        URLQueryItem(name: "lan", value: lan.absoluteString),
        URLQueryItem(name: "r", value: remote.absoluteString),
        URLQueryItem(name: "p", value: primary),
        URLQueryItem(name: "b", value: backup)
    ]
    change(&items)
    url.queryItems = items
    return url.string!
}

private func pairingURL(field: String, value: String?) -> String {
    pairingURL { items in items[items.firstIndex { $0.name == field }!].value = value }
}

@Test func parsesPairingLinkAndPreservesLegacyQR() throws {
    let escaped = pairingURL().replacingOccurrences(of: "/", with: "%2F")
    // Escape the query values, leaving the URL's scheme delimiter intact.
    let link = try RemotePairingLink(escaped.replacingOccurrences(of: ":%2F%2Fpair", with: "://pair")
        .replacingOccurrences(of: "==", with: "%3D%3D"))
    #expect(link.code == code)
    #expect(link.lanURL == lan)
    #expect(link.remoteURL == remote)
    #expect(link.pins == RemotePins(primary: primary, backup: backup))
    #expect(try RemotePairingLink(pairingURL(field: "lan", value: "https://[fd00::20]:8443")).lanURL.port == 8443)
    #expect(try RemotePairingLink(pairingURL(field: "lan", value: remote.absoluteString + ":8443")).lanURL.port == 8443)
    let prefixed = try RemotePairingLink(pairingURL(field: "lan", value: lan.absoluteString + "/mini"))
    #expect(prefixed.lanURL.appending(path: "health/live").path() == "/mini/health/live")
    #expect(throws: RemotePairingError.invalidLink) {
        try RemotePairingLink(pairingURL(field: "r", value: remote.absoluteString + "/mini"))
    }
    #expect(throws: RemotePairingError.invalidLink) {
        try RemotePairingLink(pairingURL(field: "lan", value: remote.absoluteString + ":443"))
    }
    #expect(try ServerDiscovery().parsePairingPayload(
        #"{"base_url":"http://192.168.10.20:8080","server_label":"Mini"}"#
    ) == PairingPayload(baseURL: lan, serverLabel: "Mini"))
}

@Test(arguments: ["v", "c", "lan", "r", "p", "b"])
func missingEmptyDuplicateAndValuelessLinkFields(field: String) {
    for raw in [
        pairingURL { $0.removeAll { $0.name == field } },
        pairingURL { items in items.append(items.first { $0.name == field }!) },
        pairingURL(field: field, value: ""),
        pairingURL(field: field, value: nil)
    ] {
        #expect(throws: RemotePairingError.invalidLink) { try RemotePairingLink(raw) }
    }
}

@Test func rejectsMalformedAndUnsupportedLinks() {
    #expect(throws: RemotePairingError.unsupportedVersion) {
        try RemotePairingLink(pairingURL(field: "v", value: "2"))
    }
    for raw in [
        "emscontrol://pair", "emscontrol:pair?v=1", "https://example.test", "not a URL",
        pairingURL().replacingOccurrences(of: "://pair?", with: "://other?"),
        pairingURL().replacingOccurrences(of: "://pair?", with: "://pair/path?"),
        pairingURL().replacingOccurrences(of: "://pair?", with: "://pair:1?"),
        pairingURL().replacingOccurrences(of: "://pair?", with: "://user@pair?"),
        pairingURL() + "#fragment",
        pairingURL() + "&extra=1",
        pairingURL() + "&broken=%GG"
    ] {
        #expect(throws: RemotePairingError.invalidLink) { try RemotePairingLink(raw) }
    }
    for invalid in [code.lowercased(), code + "A", String(code.dropLast()), "0" + code.dropFirst(),
                    "1" + code.dropFirst(), "Ü" + code.dropFirst()] {
        #expect(throws: RemotePairingError.invalidLink) {
            try RemotePairingLink(pairingURL(field: "c", value: invalid))
        }
    }
    for field in ["p", "b"] {
        for invalid in ["%%%", String(primary.dropLast()), Data(count: 31).base64EncodedString(),
                        primary.replacingOccurrences(of: "/", with: "_")] {
            #expect(throws: RemotePairingError.invalidLink) {
                try RemotePairingLink(pairingURL(field: field, value: invalid))
            }
        }
    }
    for field in ["lan", "r"] {
        for invalid in ["ftp://host.example.test", "https:///path", "host.example.test",
                        "https://user:password@host.example.test", "https://host.example.test/../api",
                        "http://192.168.10.999",
                        "https://host.example.test?x=1", "https://host.example.test#x",
                        "https://host.example.test:", "https://host.example.test:65536",
                        "https://-host.example.test", "https://host..example.test",
                        "https://host.example.test:99999999999999999999999999999"] {
            #expect(throws: RemotePairingError.invalidLink) {
                try RemotePairingLink(pairingURL(field: field, value: invalid))
            }
        }
    }
    for invalid in ["http://mini.home.example.test", "https://mini.home.example.test:443"] {
        #expect(throws: RemotePairingError.invalidLink) {
            try RemotePairingLink(pairingURL(field: "r", value: invalid))
        }
    }
}

private struct PairingVectors: Decodable {
    struct Device: Decodable {
        struct Example: Decodable {
            let deviceId: String
            let method: String
            let path: String
            let ts: Int64
            let nonce: String
            let bodySha256: String
            let message: String
            let signature: String
            let header: String
        }
        let publicKeyX963B64: Data
        let cases: [Example]
    }
    struct Pin: Decodable {
        let certificateDerB64: Data
        let pinSha256B64: String
    }
    let deviceSignatureV1: Device
    let spkiPin: Pin

    static func load() throws -> Self {
        var root = URL(fileURLWithPath: #filePath)
        for _ in 0..<5 { root.deleteLastPathComponent() }
        return try JSONDecoder.ems.decode(Self.self, from: Data(contentsOf: root.appending(
            path: "docs/test-vectors/remote-pairing-v1.json"
        )))
    }
}

private func decodeBase64URL(_ value: String) throws -> Data {
    let standard = value.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    let padding = String(repeating: "=", count: (4 - standard.utf8.count % 4) % 4)
    return try #require(Data(base64Encoded: standard + padding))
}

@Test func reproducesAndVerifiesSharedSignatureVectors() throws {
    let vector = try PairingVectors.load().deviceSignatureV1
    let publicKey = try P256.Signing.PublicKey(x963Representation: vector.publicKeyX963B64)
    for example in vector.cases {
        let message = DeviceSignature.message(
            deviceID: example.deviceId, method: example.method, pathAndQuery: example.path,
            timestamp: example.ts, nonce: example.nonce, body: Data()
        )
        #expect(message == Data(example.message.utf8))
        #expect(example.message.hasSuffix(example.bodySha256))
        let der = try decodeBase64URL(example.signature)
        #expect(publicKey.isValidSignature(try .init(derRepresentation: der), for: message))
        #expect(DeviceSignature.header(timestamp: example.ts, nonce: example.nonce, signature: der) == example.header)
    }
}

@Test func signsAndVerifiesWithSoftwareKey() throws {
    let signer = SoftwareDeviceSigner()
    let message = Data("request".utf8)
    let key = try P256.Signing.PublicKey(x963Representation: signer.publicKeyX963)
    let signature = try P256.Signing.ECDSASignature(derRepresentation: signer.sign(message: message))
    #expect(key.isValidSignature(signature, for: message))
    #expect(!key.isValidSignature(signature, for: Data("other request".utf8)))
}

@Test func computesSharedSPKIPinAndMatchesEitherSlot() throws {
    let vector = try PairingVectors.load().spkiPin
    let certificate = try #require(SecCertificateCreateWithData(nil, vector.certificateDerB64 as CFData))
    #expect(SPKIPin.sha256(of: certificate) == vector.pinSha256B64)
    #expect(SPKIPin.matches(certificate, pins: RemotePins(primary: vector.pinSha256B64, backup: backup)))
    #expect(SPKIPin.matches(certificate, pins: RemotePins(primary: primary, backup: vector.pinSha256B64)))
    #expect(!SPKIPin.matches(certificate, pins: RemotePins(primary: primary, backup: backup)))
}

private actor PairingTransport: HTTPTransport {
    typealias Reply = @Sendable (URLRequest) throws -> (Int, Data)
    private var reply: Reply
    private(set) var requests: [URLRequest] = []

    init(_ reply: @escaping Reply) { self.reply = reply }

    func setReply(_ reply: @escaping Reply) { self.reply = reply }

    func data(for request: URLRequest) throws -> (Data, HTTPURLResponse) {
        requests.append(request)
        let (status, data) = try reply(request)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        return (data, response)
    }
}

private func responseJSON(_ changes: [String: String] = [:]) throws -> Data {
    let fields = [
        "device_id": "d_test0001",
        "token": String(repeating: "test", count: 8),
        "remote_url": remote.absoluteString,
        "relay_url": relay.absoluteString,
        "expires_at": "2027-03-10T19:40:00+00:00"
    ].merging(changes) { _, new in new }
    var json: [String: Any] = fields
    json["pins"] = ["primary": changes["primary"] ?? primary, "backup": changes["backup"] ?? backup]
    json["idle_days"] = 14
    return try JSONSerialization.data(withJSONObject: json)
}

private func credentials(keyID: UUID = UUID()) -> RemoteCredentials {
    RemoteCredentials(deviceID: "d_test0001", token: String(repeating: "test", count: 8),
                      lanURL: lan, remoteURL: remote, relayURL: relay,
                      pins: RemotePins(primary: primary, backup: backup),
                      keyID: keyID, expiresAt: epoch, lastRenewalAttempt: epoch)
}

@Test func claimsWithoutBearerAndChecksResponseBeforeUse() async throws {
    let transport = PairingTransport { _ in (201, try responseJSON()) }
    let client = RemotePairingClient(transport: transport, now: { epoch })
    let link = try RemotePairingLink(pairingURL())
    let signer = SoftwareDeviceSigner()
    let keyID = UUID()
    let reply = try await client.claim(link: link, name: "iPhone", signer: signer, keyID: keyID)
    let requests = await transport.requests
    let request = try #require(requests.first)
    #expect(request.url?.absoluteString == lan.absoluteString + "/api/remote/devices")
    #expect(request.httpMethod == "POST")
    #expect(request.value(forHTTPHeaderField: "Content-Type") == "application/json")
    #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
    #expect(request.value(forHTTPHeaderField: "X-EMS-Signature") == nil)
    #expect(try JSONDecoder().decode([String: String].self, from: #require(request.httpBody)) ==
            ["code": code, "name": "iPhone", "public_key": signer.publicKeyX963.base64EncodedString()])
    #expect(reply.deviceID == "d_test0001")
    #expect(reply.keyID == keyID)
    #expect(reply.token.utf8.count == 32)
    #expect(reply.lanURL == lan && reply.remoteURL == remote && reply.relayURL == relay)
    #expect(reply.pins == link.pins)
    #expect(reply.expiresAt == ISOTimestamp.parse("2027-03-10T19:40:00+00:00"))

    for (field, value) in [("remote_url", "https://different.example.test"), ("primary", backup), ("backup", primary)] {
        await transport.setReply { _ in (201, try responseJSON([field: value])) }
        await #expect(throws: RemotePairingError.responseDoesNotMatchLink) {
            try await client.claim(link: link, name: "iPhone", signer: signer, keyID: keyID)
        }
    }
    for (field, value) in [("relay_url", "http://relay.example.test"), ("device_id", "x\ny"),
                           ("token", "short"), ("token", String(repeating: "/", count: 32)), ("expires_at", "today")] {
        await transport.setReply { _ in (201, try responseJSON([field: value])) }
        await #expect(throws: RemotePairingError.invalidResponse) {
            try await client.claim(link: link, name: "iPhone", signer: signer, keyID: keyID)
        }
    }
    for name in ["", String(repeating: "A", count: 65), "iPhone\n"] {
        await #expect(throws: RemotePairingError.invalidRequest) {
            try await client.claim(link: link, name: name, signer: signer, keyID: keyID)
        }
    }
}

@Test func mapsAllClaimErrors() async throws {
    let cases: [(Int, String, RemotePairingError)] = [
        (400, "invalid_request", .invalidRequest), (403, "invalid_code", .invalidCode),
        (409, "too_many_devices", .tooManyDevices), (429, "rate_limited", .rateLimited),
        (404, "Not Found", .notConfigured), (500, "server_error", .httpStatus(500))
    ]
    let link = try RemotePairingLink(pairingURL())
    let signer = SoftwareDeviceSigner()
    for (status, detail, failure) in cases {
        let transport = PairingTransport { _ in (status, Data(#"{"detail":"\#(detail)"}"#.utf8)) }
        await #expect(throws: failure) {
            try await RemotePairingClient(transport: transport)
                .claim(link: link, name: "iPhone", signer: signer, keyID: UUID())
        }
    }
}

@Test func claimNormalizesTheRemoteOriginOnBothSides() async throws {
    let variant = "HTTPS://MINI.Home.Example.Test/"
    let transport = PairingTransport { _ in (201, try responseJSON()) }
    let client = RemotePairingClient(transport: transport, now: { epoch })
    let signer = SoftwareDeviceSigner()
    let variantLink = try RemotePairingLink(pairingURL(field: "r", value: variant))
    let first = try await client.claim(link: variantLink, name: "iPhone", signer: signer, keyID: UUID())
    #expect(first.remoteURL == remote)

    await transport.setReply { _ in (201, try responseJSON(["remote_url": variant])) }
    let canonicalLink = try RemotePairingLink(pairingURL())
    let second = try await client.claim(link: canonicalLink, name: "iPhone", signer: signer, keyID: UUID())
    #expect(second.remoteURL == remote)
}

private func assertSigned(
    _ request: URLRequest, by signer: any DeviceSigner, forDevice device: RemoteCredentials = credentials()
) throws -> String {
    #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer " + device.token)
    let header = try #require(request.value(forHTTPHeaderField: "X-EMS-Signature"))
    let fields = header.components(separatedBy: ", ")
    try #require(fields.count == 3)
    #expect(fields[0] == "v1 ts=1796922000")
    #expect(fields[1].hasPrefix("nonce="))
    #expect(fields[2].hasPrefix("sig="))
    let nonce = String(fields[1].dropFirst(6))
    #expect(nonce.utf8.count == 22)
    #expect(try decodeBase64URL(nonce).count == 16)
    let der = try decodeBase64URL(String(fields[2].dropFirst(4)))
    let url = try #require(request.url)
    let target = url.path(percentEncoded: true) + (url.query(percentEncoded: true).map { "?" + $0 } ?? "")
    let message = DeviceSignature.message(deviceID: device.deviceID, method: request.httpMethod!,
                                          pathAndQuery: target, timestamp: 1_796_922_000,
                                          nonce: nonce, body: request.httpBody ?? Data())
    let publicKey = try P256.Signing.PublicKey(x963Representation: signer.publicKeyX963)
    #expect(publicKey.isValidSignature(try .init(derRepresentation: der), for: message))
    return nonce
}

@Test func renewsAndUnpairsWithSignedLANRequests() async throws {
    let signer = SoftwareDeviceSigner()
    let transport = PairingTransport { request in
        if request.httpMethod == "DELETE" { return (204, Data()) }
        return (200, Data(#"{"expires_at":"2027-03-10T19:40:00.110+00:00"}"#.utf8))
    }
    let client = RemotePairingClient(transport: transport, now: { epoch })
    #expect(try await client.renew(credentials(), signer: signer) ==
            ISOTimestamp.parse("2027-03-10T19:40:00.110+00:00"))
    try await client.unpair(credentials(), signer: signer)
    let requests = await transport.requests
    #expect(requests.map(\.httpMethod) == ["POST", "DELETE"])
    #expect(requests.map { $0.url?.absoluteString } ==
            [lan.absoluteString + "/api/remote/devices/self/renew", lan.absoluteString + "/api/remote/devices/self"])
    #expect(requests.allSatisfy { $0.httpBody == nil })
    let nonces = try requests.map { try assertSigned($0, by: signer) }
    #expect(Set(nonces).count == 2)

    await transport.setReply { _ in (401, Data(#"{"detail":"device_revoked"}"#.utf8)) }
    await #expect(throws: RemoteAccessFailure.pairAgain) {
        try await client.renew(credentials(), signer: signer)
    }
    await transport.setReply { _ in (404, Data()) }
    await #expect(throws: RemotePairingError.notConfigured) {
        try await client.unpair(credentials(), signer: signer)
    }
}

@Test(arguments: [APNSEnvironment.sandbox, .production])
func signsRelayPushBodyAndKeepsDeviceBodyGuard(environment: APNSEnvironment) async throws {
    let signer = SoftwareDeviceSigner()
    let device = credentials()
    let transport = PairingTransport { _ in (204, Data()) }
    let authentication = DeviceRequestAuthentication(
        deviceID: device.deviceID, token: device.token, signer: signer, now: { epoch }
    )
    let home = APIClient(baseURL: lan, transport: transport, authentication: authentication)
    let away = APIClient(baseURL: remote, transport: transport, authentication: authentication,
                         remoteFailures: .init(relayURL: relay, probe: transport))
    let lanLogin = APIClient(baseURL: lan, token: "lan-login", transport: transport)
    let token = String(repeating: "ab", count: 32)
    let topic = environment == .sandbox ? "com.jeroenniesen.emscontrol.dev" : "com.jeroenniesen.emscontrol"
    let registration = RelayPushRegistration(token: token, environment: environment, topic: topic,
                                             alerts: false, tips: true)
    let key = Data(repeating: 0xff, count: 32)
    try await home.registerRelayPush(registration, publicKey: key)
    let post = try #require(await transport.requests.first)
    #expect(post.httpMethod == "POST")
    #expect(post.url?.absoluteString == lan.absoluteString + "/api/remote/devices/self/push")
    #expect(post.value(forHTTPHeaderField: "Content-Type") == "application/json")
    let body = try #require(post.httpBody)
    let fields = try #require(JSONSerialization.jsonObject(with: body) as? [String: Any])
    #expect(fields.count == 6)
    #expect(fields["apns_token"] as? String == token)
    #expect(fields["env"] as? String == environment.rawValue)
    #expect(fields["topic"] as? String == topic)
    #expect(fields["push_key"] as? String == key.base64EncodedString())
    // The phone's own categories travel with the registration, as JSON booleans.
    #expect((fields["alerts"] as? NSNumber).map { CFGetTypeID($0) == CFBooleanGetTypeID() } == true)
    #expect(fields["alerts"] as? Bool == false)
    #expect(fields["tips"] as? Bool == true)
    let nonce = try assertSigned(post, by: signer, forDevice: device)
    let signature = try #require(post.value(forHTTPHeaderField: "X-EMS-Signature")?.components(separatedBy: "sig=").last)
    let der = try decodeBase64URL(signature)
    let publicKey = try P256.Signing.PublicKey(x963Representation: signer.publicKeyX963)
    let unsignedBodyMessage = DeviceSignature.message(
        deviceID: device.deviceID, method: "POST", pathAndQuery: "/api/remote/devices/self/push",
        timestamp: 1_796_922_000, nonce: nonce, body: Data()
    )
    #expect(try !publicKey.isValidSignature(.init(derRepresentation: der), for: unsignedBodyMessage))

    await #expect(throws: RemoteAccessFailure.notAvailableAway) {
        try await away.registerRelayPush(registration, publicKey: key)
    }
    await #expect(throws: RemoteAccessFailure.pairAgainAtHome) {
        try await lanLogin.registerRelayPush(registration, publicKey: key)
    }
    await #expect(throws: RemoteAccessFailure.homeLoginRequired) {
        try await home.registerPushDevice(token: token, env: environment.rawValue, topic: topic)
    }
    await #expect(throws: RemoteAccessFailure.notAvailableAway) {
        try await away.sendChat(question: "What is my battery status?")
    }
    #expect(await transport.requests.count == 1)
}

private final class PairingClock: @unchecked Sendable {
    private let lock = NSLock()
    private var date = epoch
    func now() -> Date { lock.withLock { date } }
    func advance(_ seconds: TimeInterval) { lock.withLock { date.addTimeInterval(seconds) } }
}

@Test func cachesBothRoutesAndInvalidatesWithinTTL() async throws {
    let clock = PairingClock()
    let transport = PairingTransport { _ in (200, Data()) }
    let router = HomeAwayRouter(lanURL: lan, transport: transport, now: clock.now)
    #expect(await router.route() == .home)
    let probe = try #require(await transport.requests.first)
    #expect(probe.url?.absoluteString == lan.absoluteString + "/health/live")
    #expect(probe.httpMethod == "GET")
    #expect(probe.timeoutInterval == 1.5)
    #expect(probe.value(forHTTPHeaderField: "Authorization") == nil)
    await transport.setReply { _ in throw URLError(.timedOut) }
    clock.advance(59)
    #expect(await router.route() == .home)
    #expect(await transport.requests.count == 1)
    clock.advance(1)
    #expect(await router.route() == .away)
    await transport.setReply { _ in (200, Data()) }
    #expect(await router.route() == .away)
    await router.invalidate()
    #expect(await router.route() == .home)
    #expect(await transport.requests.count == 3)
    await transport.setReply { _ in (404, Data()) }
    await router.invalidate()
    #expect(await router.route() == .away)
}

@Test func signedAPIUsesWirePathAndQueryAndLeavesLANBearerAsIs() async throws {
    let signer = SoftwareDeviceSigner()
    let saved = credentials()
    let transport = PairingTransport { _ in (404, Data()) }
    let authentication = DeviceRequestAuthentication(deviceID: saved.deviceID, token: saved.token,
                                                      signer: signer, now: { epoch })
    let client = APIClient(baseURL: remote, transport: transport, authentication: authentication,
                           remoteFailures: .init(relayURL: relay, probe: transport))
    await #expect(throws: RemoteAccessFailure.notAvailableAway) {
        try await client.previewCarNextTrip(CarNextTrip(readyBy: "2027-01-02T03:04:00+01:00", minPct: 60))
    }
    await #expect(throws: RemoteAccessFailure.notAvailableAway) {
        try await client.clearCarNextTrip()
    }
    let requests = await transport.requests
    #expect(requests[0].url?.host == remote.host)
    #expect(requests[0].url?.query(percentEncoded: true)?.contains("ready_by=") == true)
    #expect(requests[1].httpMethod == "DELETE")
    #expect(requests[1].httpBody == nil)
    #expect(try assertSigned(requests[0], by: signer) != assertSigned(requests[1], by: signer))

    let lanClient = APIClient(baseURL: lan, token: "lan-session", transport: transport)
    await #expect(throws: APIClientError.httpStatus(404)) { try await lanClient.unregisterPushDevice(token: "abc") }
    let request = try #require(await transport.requests.last)
    #expect(request.httpBody?.isEmpty == false)
    #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer lan-session")
    #expect(request.value(forHTTPHeaderField: "X-EMS-Signature") == nil)
}

@Test func deviceAuthenticationBlocksPOSTAndDELETEWithBodiesBeforeTransport() async throws {
    let saved = credentials()
    let transport = PairingTransport { _ in (401, Data(#"{"detail":"bad_signature"}"#.utf8)) }
    let authentication = DeviceRequestAuthentication(deviceID: saved.deviceID, token: saved.token,
                                                      signer: SoftwareDeviceSigner(), now: { epoch })
    let home = APIClient(baseURL: lan, transport: transport, authentication: authentication)
    let away = APIClient(baseURL: remote, transport: transport, authentication: authentication,
                         remoteFailures: .init(relayURL: relay, probe: transport))
    for (client, failure) in [(home, RemoteAccessFailure.homeLoginRequired), (away, .notAvailableAway)] {
        await #expect(throws: failure) { try await client.sendChat(question: "What is my battery status?") }
        await #expect(throws: failure) { try await client.unregisterPushDevice(token: "abc") }
        await #expect(throws: failure) { try await client.provisionWidgetToken(name: "iOS widget") }
    }
    #expect(await transport.requests.isEmpty)
}

@Test func classifiesEveryDevice401AndClockSkewAtTheBoundary() async throws {
    let saved = credentials()
    let transport = PairingTransport { _ in (401, Data()) }
    let authentication = DeviceRequestAuthentication(deviceID: saved.deviceID, token: saved.token,
                                                     signer: SoftwareDeviceSigner(), now: { epoch })
    let home = APIClient(baseURL: lan, transport: transport, authentication: authentication)
    let away = APIClient(baseURL: remote, transport: transport, authentication: authentication,
                         remoteFailures: .init(relayURL: relay, probe: transport))
    for detail in ["unauthorized", "device_revoked", "device_expired", "bad_signature"] {
        await transport.setReply { _ in (401, Data(#"{"detail":"\#(detail)"}"#.utf8)) }
        let homeFailure: RemoteAccessFailure = detail == "device_expired" ? .pairAgainAtHome : .pairAgain
        await #expect(throws: homeFailure) { try await home.fetchStatus() }
        await #expect(throws: RemoteAccessFailure.pairAgainAtHome) { try await away.fetchStatus() }
    }
    for skew in [-301, -300, 0, 300, 301] {
        let serverTime = 1_796_922_000 + skew
        await transport.setReply { _ in
            (401, Data(#"{"detail":"bad_signature","server_time":\#(serverTime)}"#.utf8))
        }
        let failure: RemoteAccessFailure = abs(skew) > 300 ? .clockOff : .pairAgainAtHome
        await #expect(throws: failure) { try await away.fetchStatus() }
    }
}

@Test func classifiesRelayAndMiniFailuresWithoutProbingForOfflineOrPinMismatch() async throws {
    let saved = credentials()
    let relayTransport = PairingTransport { _ in (200, Data()) }
    let awayTransport = PairingTransport { _ in throw URLError(.notConnectedToInternet) }
    let client = APIClient(baseURL: remote, transport: awayTransport,
                           authentication: .init(deviceID: saved.deviceID, token: saved.token,
                                                 signer: SoftwareDeviceSigner(), now: { epoch }),
                           remoteFailures: .init(relayURL: relay, probe: relayTransport))
    await #expect(throws: RemoteAccessFailure.noInternet) { try await client.fetchDashboard() }
    await awayTransport.setReply { _ in throw RemoteAccessFailure.pinMismatch }
    await #expect(throws: RemoteAccessFailure.pinMismatch) { try await client.fetchDashboard() }
    #expect(await relayTransport.requests.isEmpty)
    await awayTransport.setReply { _ in throw URLError(.secureConnectionFailed) }
    await #expect(throws: RemoteAccessFailure.miniOffline) { try await client.fetchDashboard() }
    let relayProbe = try #require(await relayTransport.requests.first)
    #expect(relayProbe.httpMethod == "GET")
    #expect(relayProbe.url?.absoluteString == relay.absoluteString + "/health")
    #expect(relayProbe.value(forHTTPHeaderField: "Authorization") == nil)
    #expect(relayProbe.value(forHTTPHeaderField: "X-EMS-Signature") == nil)
    await relayTransport.setReply { _ in throw URLError(.timedOut) }
    await #expect(throws: RemoteAccessFailure.relayUnreachable) { try await client.fetchDashboard() }

    await awayTransport.setReply { _ in (404, Data()) }
    await #expect(throws: RemoteAccessFailure.remoteAccessOff) { try await client.fetchDashboard() }
    await #expect(throws: RemoteAccessFailure.notAvailableAway) { try await client.fetchStatus() }
    #expect(await awayTransport.requests.last?.url?.path() == "/api/status")
    #expect(await relayTransport.requests.count == 2)
}

@Test(arguments: [URLError.Code.timedOut, .networkConnectionLost, .cannotFindHost, .dnsLookupFailed])
func matchingNetworkFailuresOnTheMiniAndRelayMeanNoInternet(code: URLError.Code) async {
    let relayTransport = PairingTransport { _ in throw URLError(code) }
    let classifier = RemoteFailureClassifier(relayURL: relay, probe: relayTransport)
    let error = URLError(code)
    #expect(await classifier.failure(for: error) as? RemoteAccessFailure == .noInternet)
    await relayTransport.setReply { _ in (200, Data()) }
    #expect(await classifier.failure(for: error) as? RemoteAccessFailure == .miniOffline)
    await relayTransport.setReply { _ in (503, Data()) }
    #expect(await classifier.failure(for: error) as? RemoteAccessFailure == .relayUnreachable)
    #expect(await relayTransport.requests.count == 3)
}

private struct TestSigningKeys: DeviceSigningKeyStore {
    let signer = SoftwareDeviceSigner()
    let storedSigner: SoftwareDeviceSigner?
    let onDelete: @Sendable (UUID) throws -> Void
    init(storedSigner: SoftwareDeviceSigner? = nil, onDelete: @escaping @Sendable (UUID) throws -> Void = { _ in }) {
        self.storedSigner = storedSigner
        self.onDelete = onDelete
    }
    func create(id: UUID) throws -> any DeviceSigner { signer }
    func load(id: UUID) throws -> any DeviceSigner { storedSigner ?? signer }
    func delete(id: UUID) throws { try onDelete(id) }
}

@Test @MainActor func relayPushUsesAFreshProbeAndRotatesOnlyForANewPairing() async throws {
    let saved = credentials()
    let credentialsStore = InMemoryRemoteCredentialStore()
    credentialsStore.save(saved)
    let pushStore = RelayPushStore(storage: TestRelayPushStorage())
    let probe = PairingTransport { _ in (200, Data()) }
    let lanTransport = PairingTransport { request in
        if request.url?.path() == "/api/remote/devices" {
            return (201, try responseJSON(["device_id": "d_new"]))
        }
        return (204, Data())
    }
    let session = RemoteAccessSession(
        store: credentialsStore, keys: TestSigningKeys(), relayPush: pushStore,
        lan: lanTransport, probe: probe, now: { epoch }
    )
    let registration = RelayPushRegistration(token: "aa", environment: .sandbox, topic: "com.jeroenniesen.emscontrol.dev")
    try session.restore()
    #expect(await session.route() == .home)
    await probe.setReply { _ in throw URLError(.timedOut) }
    await session.syncRelayPush(registration, pairingID: saved.keyID)
    #expect(await lanTransport.requests.isEmpty)
    #expect(try pushStore.load() == nil)

    await probe.setReply { _ in (200, Data()) }
    await session.syncRelayPush(registration, pairingID: saved.keyID)
    let first = try #require(try pushStore.load())
    #expect(first.pairingID == saved.keyID)
    #expect(first.miniID == "mini")
    #expect(try pushStore.accept(12, for: first))
    let rotation = RelayPushRegistration(token: "bb", environment: .sandbox, topic: "com.jeroenniesen.emscontrol.dev")
    await session.syncRelayPush(rotation, pairingID: saved.keyID)
    #expect(try pushStore.load()?.privateKey == first.privateKey)
    #expect(try pushStore.load()?.counter == 12)

    let replacement = try session.preparePairing(pairingURL())
    try await session.claim(replacement, name: "iPhone")
    let replacementID = try #require(session.credentials?.keyID)
    #expect(try pushStore.load() == nil)
    await session.syncRelayPush(rotation, pairingID: replacementID)
    let second = try #require(try pushStore.load())
    #expect(second.privateKey != first.privateKey)
    #expect(second.pairingID == replacementID)
    #expect(second.counter == nil)
    #expect(try !pushStore.accept(13, for: first))

    await lanTransport.setReply { _ in (500, Data()) }
    try await session.unpair()
    #expect(try pushStore.load() == nil)
    #expect(credentialsStore.load() == nil)
    let requests = await lanTransport.requests
    let pushRequests = requests.filter { $0.url?.path() == "/api/remote/devices/self/push" }
    #expect(pushRequests.map(\.httpMethod) == ["POST", "POST", "DELETE", "POST", "DELETE"])
    let registrations = try pushRequests.filter { $0.httpMethod == "POST" }.map { request in
        let body = try #require(request.httpBody)
        return try #require(JSONSerialization.jsonObject(with: body) as? [String: Any])
    }
    #expect(registrations.compactMap { $0["apns_token"] as? String } == ["aa", "bb", "bb"])
    let oldPublicKey = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: first.privateKey).publicKey
    let newPublicKey = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: second.privateKey).publicKey
    #expect(registrations.compactMap { $0["push_key"] as? String } == [
        oldPublicKey.rawRepresentation.base64EncodedString(), oldPublicKey.rawRepresentation.base64EncodedString(),
        newPublicKey.rawRepresentation.base64EncodedString()
    ])
    #expect(requests.suffix(2).map { $0.url?.path() } ==
            ["/api/remote/devices/self/push", "/api/remote/devices/self"])
}

@Test @MainActor func unavailableRelayRetriesTheSameRegistrationAfterRestore() async throws {
    let saved = credentials()
    let store = InMemoryRemoteCredentialStore()
    store.save(saved)
    let pushStore = RelayPushStore(storage: TestRelayPushStorage())
    let probe = PairingTransport { _ in (200, Data()) }
    let transport = PairingTransport { _ in (409, Data(#"{"detail":"relay_unavailable"}"#.utf8)) }
    func restore() throws -> RemoteAccessSession {
        let session = RemoteAccessSession(store: store, keys: TestSigningKeys(), relayPush: pushStore,
                                          lan: transport, probe: probe, now: { epoch })
        try session.restore()
        return session
    }
    let registration = RelayPushRegistration(token: "aa", environment: .sandbox, topic: "com.jeroenniesen.emscontrol.dev")
    let session = try restore()
    await session.syncRelayPush(registration, pairingID: saved.keyID)
    await session.syncRelayPush(registration, pairingID: saved.keyID)
    #expect(await transport.requests.count == 1)
    let key = try #require(pushStore.load()?.privateKey)

    await transport.setReply { _ in (204, Data()) }
    let restored = try restore()
    await restored.syncRelayPush(registration, pairingID: saved.keyID)
    #expect(await transport.requests.count == 2)
    #expect(try pushStore.load()?.privateKey == key)
}

@Test @MainActor func renewsAtMostOncePerDayAtHomeAcrossRestoresAndClearsAfterFailedUnpair() async throws {
    let clock = PairingClock()
    let store = InMemoryRemoteCredentialStore()
    let saved = credentials()
    let keys = TestSigningKeys { id in
        #expect(id == saved.keyID)
        #expect(store.load() == nil)
    }
    let probe = PairingTransport { _ in (200, Data()) }
    let transport = PairingTransport { _ in (500, Data()) }
    func makeSession() -> RemoteAccessSession {
        RemoteAccessSession(store: store, keys: keys, lan: transport, probe: probe, now: clock.now)
    }
    store.save(saved)
    #expect(store.load() == saved)
    let session = makeSession()
    try session.restore()
    clock.advance(86_400)
    await session.renewIfDue(route: .away)
    #expect(await transport.requests.isEmpty)
    await session.renewIfDue(route: .home)
    #expect(await transport.requests.count == 1)
    #expect(store.load()?.lastRenewalAttempt == clock.now())

    let restored = makeSession()
    try restored.restore()
    await restored.renewIfDue(route: .home)
    #expect(await transport.requests.count == 1)
    clock.advance(86_400)
    await transport.setReply { _ in (200, Data(#"{"expires_at":"2027-03-10T19:40:00Z"}"#.utf8)) }
    await restored.renewIfDue(route: .home)
    #expect(await transport.requests.count == 2)
    #expect(store.load()?.expiresAt == ISOTimestamp.parse("2027-03-10T19:40:00Z"))

    await transport.setReply { _ in throw URLError(.timedOut) }
    try await restored.unpair()
    #expect(store.load() == nil)
    #expect(restored.credentials == nil)
    #expect(await transport.requests.last?.httpMethod == "DELETE")
}

@Test @MainActor func failedClaimPreservesExistingPairingAndAwayUnpairSkipsDelete() async throws {
    let store = InMemoryRemoteCredentialStore()
    let saved = credentials()
    store.save(saved)
    let probe = PairingTransport { _ in throw URLError(.timedOut) }
    let transport = PairingTransport { _ in (201, try responseJSON(["primary": backup])) }
    let session = RemoteAccessSession(store: store, keys: TestSigningKeys(), lan: transport, probe: probe)
    try session.restore()
    let request = try session.preparePairing(pairingURL())
    await #expect(throws: RemotePairingError.responseDoesNotMatchLink) {
        try await session.claim(request, name: "iPhone")
    }
    #expect(store.load() == saved)
    try await session.unpair()
    #expect(store.load() == nil)
    #expect(await transport.requests.map(\.httpMethod) == ["POST"])
}

@Test @MainActor func renewAndUnpairReprobeAfterLeavingHomeWithACachedHomeRoute() async throws {
    let clock = PairingClock()
    let store = InMemoryRemoteCredentialStore()
    let saved = credentials()
    store.save(saved)
    let probe = PairingTransport { _ in (200, Data()) }
    let transport = PairingTransport { _ in (500, Data()) }
    let session = RemoteAccessSession(store: store, keys: TestSigningKeys(), lan: transport,
                                      probe: probe, now: clock.now)
    try session.restore()
    clock.advance(86_400)
    #expect(await session.route() == .home)
    await probe.setReply { _ in throw URLError(.timedOut) }
    await session.renewIfDue(route: .home)
    #expect(await session.route() == .away)
    #expect(store.load() == saved)

    await probe.setReply { _ in (200, Data()) }
    await session.invalidateRoute()
    #expect(await session.route() == .home)
    await probe.setReply { _ in throw URLError(.timedOut) }
    try await session.unpair()
    #expect(await probe.requests.count == 4)
    #expect(await transport.requests.isEmpty)
    #expect(store.load() == nil)
}

@Test @MainActor func preparedPairingCannotReplaceADifferentPairing() async throws {
    let store = InMemoryRemoteCredentialStore()
    let transport = PairingTransport { _ in (201, try responseJSON()) }
    let session = RemoteAccessSession(store: store, keys: TestSigningKeys(), lan: transport, probe: transport)
    let first = try session.preparePairing(pairingURL())
    #expect(!first.replacesExistingPairing)

    let saved = credentials()
    store.save(saved)
    let replacement = try session.preparePairing(pairingURL())
    #expect(replacement.replacesExistingPairing)
    #expect(replacement.link.lanURL == lan)
    #expect(replacement.link.remoteURL == remote)
    #expect(await transport.requests.isEmpty)

    await #expect(throws: RemotePairingError.pairingChanged) {
        try await session.claim(first, name: "iPhone")
    }
    let other = credentials()
    store.save(other)
    await #expect(throws: RemotePairingError.pairingChanged) {
        try await session.claim(replacement, name: "iPhone")
    }
    #expect(await transport.requests.isEmpty)
    #expect(store.load() == other)
}

@Test(arguments: [true, false]) @MainActor
func replacementRevokesThePreviousDeviceWithItsOldKeyOnlyAfterAFreshHomeProbe(atHome: Bool) async throws {
    let oldLAN = URL(string: "http://192.168.10.21:8080")!
    let saved = RemoteCredentials(deviceID: "d_previous", token: String(repeating: "old_token", count: 4),
                                  lanURL: oldLAN, remoteURL: remote, relayURL: relay,
                                  pins: .init(primary: primary, backup: backup), keyID: UUID(),
                                  expiresAt: epoch, lastRenewalAttempt: epoch)
    let store = InMemoryRemoteCredentialStore()
    store.save(saved)
    let oldSigner = SoftwareDeviceSigner()
    let sentDelete = OSAllocatedUnfairLock(initialState: false)
    let deletedOldKey = OSAllocatedUnfairLock(initialState: false)
    let keys = TestSigningKeys(storedSigner: oldSigner) { id in
        #expect(id == saved.keyID)
        #expect(sentDelete.withLock { $0 } == atHome)
        #expect(store.load()?.deviceID == "d_new")
        deletedOldKey.withLock { $0 = true }
    }
    let probe = PairingTransport { _ in (200, Data()) }
    let transport = PairingTransport { request in
        if request.httpMethod == "POST" { return (201, try responseJSON(["device_id": "d_new"])) }
        sentDelete.withLock { $0 = true }
        #expect(!deletedOldKey.withLock { $0 })
        _ = try assertSigned(request, by: oldSigner, forDevice: saved)
        return (500, Data())
    }
    let session = RemoteAccessSession(store: store, keys: keys, lan: transport, probe: probe, now: { epoch })
    try session.restore()
    #expect(await session.route() == .home)
    if !atHome { await probe.setReply { _ in throw URLError(.timedOut) } }
    let request = try session.preparePairing(pairingURL())
    try await session.claim(request, name: "iPhone")
    #expect(session.credentials?.deviceID == "d_new")
    #expect(store.load() == session.credentials)
    #expect(deletedOldKey.withLock { $0 })
    #expect(await probe.requests.map { $0.url?.absoluteString } ==
            Array(repeating: oldLAN.absoluteString + "/health/live", count: 2))
    let requests = await transport.requests
    #expect(requests.map(\.httpMethod) == (atHome ? ["POST", "DELETE", "DELETE"] : ["POST"]))
    if atHome {
        #expect(requests[1].url?.absoluteString == oldLAN.absoluteString + "/api/remote/devices/self/push")
        #expect(requests.last?.url?.absoluteString == oldLAN.absoluteString + "/api/remote/devices/self")
    }
}

private final class TestLANCredentials: CredentialStore {
    var token: String?
    func saveToken(_ token: String, for baseURL: URL) { self.token = token }
    func token(for baseURL: URL) -> String? { token }
    func deleteToken(for baseURL: URL) { token = nil }
    func saveWidgetToken(_ token: String, for baseURL: URL) {}
    func widgetToken(for baseURL: URL) -> String? { nil }
    func deleteWidgetToken(for baseURL: URL) {}
    func saveLastBaseURL(_ baseURL: URL) {}
    func lastBaseURL() -> URL? { nil }
    func deleteLastBaseURL() {}
}

@Test @MainActor func pairedInstallationReadsOnlyAtHomeAndRechecksCachedAwayRoute() async throws {
    let saved = credentials()
    let store = InMemoryRemoteCredentialStore()
    store.save(saved)
    let keys = TestSigningKeys()
    let probe = PairingTransport { _ in throw URLError(.timedOut) }
    let away = PairingTransport { _ in (404, Data()) }
    let local = PairingTransport { request in
        guard request.url?.path == "/api/settings" else { return (404, Data()) }
        return (200, Data(#"{"values":{"battery.usable_kwh":10.8,"meters.p1_ip":"192.0.2.10","site.lat":52.1}}"#.utf8))
    }
    let dashboard = DashboardStore(client: nil, credentialStore: TestLANCredentials())
    dashboard.remoteAccess = RemoteAccessSession(
        store: store, keys: keys, lan: local, probe: probe, remoteTransport: { _, _ in away }, now: { epoch }
    )
    dashboard.restoreSavedServer()
    await dashboard.refresh()
    #expect(dashboard.installationReadClient == nil)
    let remoteClient = try #require(dashboard.client)
    await #expect(throws: RemoteAccessFailure.notAvailableAway) {
        _ = try await remoteClient.fetchInstallation()
    }
    #expect(await away.requests.allSatisfy { $0.url?.path != "/api/settings" })

    let revision = dashboard.connectionRevision
    await probe.setReply { _ in (200, Data()) }
    await dashboard.recheckHomeConnection()
    #expect(dashboard.connectionRevision != revision)
    #expect(dashboard.connectionRoute == .home)
    #expect(dashboard.lanClient == nil)
    let client = try #require(dashboard.installationReadClient)
    let model = try await client.fetchInstallation()
    #expect(model.access == .readOnly)
    #expect(model.numbers[.capacity] == 10.8)
    #expect(model.addresses["meters.p1_ip"] == "192.0.2.10")
    #expect(model.latitude == 52.1)
    #expect(!model.canEdit(.capacity, winter: false))
    var draft = InstallationSettings.demo
    draft.edit(.capacity, text: "12", winter: false)
    await #expect(throws: RemoteAccessFailure.homeLoginRequired) {
        _ = try await client.saveInstallation(draft, page: .battery, winter: false)
    }
    let requests = await local.requests.filter { $0.url?.path == "/api/settings" }
    #expect(requests.count == 1)
    let request = try #require(requests.first)
    #expect(request.httpMethod == "GET")
    #expect(request.url?.host == saved.lanURL.host)
    _ = try assertSigned(request, by: keys.signer)
}

@Test @MainActor func dashboardSwitchesClientsAndKeepsRemoteFailureDuringColdStart() async throws {
    let saved = credentials()
    let store = InMemoryRemoteCredentialStore()
    store.save(saved)
    let keys = TestSigningKeys()
    let probe = PairingTransport { _ in (200, Data()) }
    let lanTransport = PairingTransport { _ in (404, Data()) }
    let awayTransport = PairingTransport { _ in (404, Data()) }
    let session = RemoteAccessSession(
        store: store, keys: keys, lan: lanTransport, probe: probe,
        remoteTransport: { url, pins in
            #expect(url == saved.remoteURL)
            #expect(pins == saved.pins)
            return awayTransport
        },
        now: { epoch }
    )
    let lanCredentials = TestLANCredentials()
    lanCredentials.token = "lan-session"
    let dashboard = DashboardStore(client: nil, credentialStore: lanCredentials)
    dashboard.remoteAccess = session
    dashboard.restoreSavedServer()
    await dashboard.refresh()
    #expect(dashboard.connectionRoute == .home)
    #expect(dashboard.client?.token == "lan-session")
    #expect(await lanTransport.requests.allSatisfy {
        $0.value(forHTTPHeaderField: "Authorization") == "Bearer lan-session"
        && $0.value(forHTTPHeaderField: "X-EMS-Signature") == nil
    })

    // A blocked write on the device client must leave the saved LAN login usable on return.
    await probe.setReply { _ in throw URLError(.timedOut) }
    await session.invalidateRoute()
    await dashboard.refresh()
    let deviceClient = try #require(dashboard.client)
    #expect(deviceClient.usesDeviceAuthentication)
    let awayRequestCount = await awayTransport.requests.count
    await #expect(throws: RemoteAccessFailure.notAvailableAway) {
        try await deviceClient.sendChat(question: "What is my battery status?")
    }
    #expect(await awayTransport.requests.count == awayRequestCount)
    await probe.setReply { _ in (200, Data()) }
    await session.invalidateRoute()
    await dashboard.refresh()
    #expect(lanCredentials.token == "lan-session")
    #expect(dashboard.client?.token == "lan-session")

    // Expired LAN login falls back to the device without moving off the LAN.
    await lanTransport.setReply { request in
        if request.value(forHTTPHeaderField: "X-EMS-Signature") == nil { return (401, Data()) }
        return (404, Data())
    }
    await dashboard.refresh()
    #expect(lanCredentials.token == nil)
    #expect(dashboard.client?.usesDeviceAuthentication == true)
    #expect(dashboard.installationReadClient?.usesDeviceAuthentication == true)
    #expect(dashboard.lanClient == nil)
    #expect(dashboard.authFailed == false)
    let signedLAN = try #require(await lanTransport.requests.last)
    _ = try assertSigned(signedLAN, by: keys.signer)

    await probe.setReply { _ in throw URLError(.timedOut) }
    await session.invalidateRoute()
    await dashboard.refresh()
    #expect(dashboard.connectionRoute == .away)
    #expect(dashboard.client?.baseURL == remote)
    #expect(dashboard.isRemotelyPaired)
    #expect(dashboard.failureState.remoteFailure == .remoteAccessOff)
    #expect(dashboard.failureState.showUnreachableBanner)
    #expect(dashboard.failureState.hideLiveStatusCard)
    #expect(dashboard.failureState.lastContactAt == nil)
    #expect(dashboard.authFailed == false)
    let signedAway = try #require(await awayTransport.requests.first)
    _ = try assertSigned(signedAway, by: keys.signer)
}

@Test func matchingPinDoesNotBypassSystemTrust() throws {
    let vector = try PairingVectors.load().spkiPin
    let certificate = try #require(SecCertificateCreateWithData(nil, vector.certificateDerB64 as CFData))
    let host = "abcdefghjkmn.home.example.test"
    var candidate: SecTrust?
    #expect(SecTrustCreateWithCertificates(certificate, SecPolicyCreateSSL(true, host as CFString),
                                           &candidate) == errSecSuccess)
    let trust = try #require(candidate)
    #expect(SecTrustSetNetworkFetchAllowed(trust, false) == errSecSuccess)
    #expect(SecTrustSetVerifyDate(trust, epoch as CFDate) == errSecSuccess)
    let matching = RemoteTrust(host: host, pins: RemotePins(primary: vector.pinSha256B64, backup: backup))
    #expect(matching.validate(trust) == .untrustedCertificate)
    let mismatched = RemoteTrust(host: host, pins: RemotePins(primary: primary, backup: backup))
    #expect(mismatched.validate(trust) == .pinMismatch)
}

@Test func remoteFailureCopyIsAvailableInBothLanguages() throws {
    struct Catalog: Decodable {
        struct Entry: Decodable {
            struct Translation: Decodable {
                struct Unit: Decodable { let value: String }
                let stringUnit: Unit
            }
            let localizations: [String: Translation]?
        }
        let strings: [String: Entry]
    }
    var package = URL(fileURLWithPath: #filePath)
    for _ in 0..<3 { package.deleteLastPathComponent() }
    let file = package.appending(path: "Sources/EMSControlApp/Localizable.xcstrings")
    let catalog = try JSONDecoder().decode(Catalog.self, from: Data(contentsOf: file))
    let labels: [(RemoteAccessFailure, String)] = [
        (.noInternet, "Geen internetverbinding"),
        (.relayUnreachable, "De EMS-relay is niet bereikbaar"),
        (.miniOffline, "Je Mini is offline of niet verbonden met de relay"),
        (.remoteAccessOff, "Toegang op afstand staat uit op je Mini"),
        (.pinMismatch, "Koppel opnieuw thuis"),
        (.notAvailableAway, "Niet beschikbaar onderweg"),
        (.homeLoginRequired, "Log in op je thuisnetwerk om dit te doen."),
        (.pairAgainAtHome, "Koppel opnieuw thuis"),
        (.clockOff, "De klok van je telefoon loopt verkeerd")
    ]
    for (failure, dutch) in labels {
        let translations = catalog.strings[failure.messageKey]?.localizations
        #expect(translations?["en"]?.stringUnit.value == failure.messageKey)
        #expect(translations?["nl"]?.stringUnit.value == dutch)
    }
    #expect(catalog.strings[ConnectionRoute.home.messageKey]?.localizations?["nl"]?.stringUnit.value == "Thuis")
    #expect(catalog.strings[ConnectionRoute.away.messageKey]?.localizations?["nl"]?.stringUnit.value == "Onderweg")
}

@Test @MainActor func pairingKeepsTheExistingWidgetOnItsLANCredentials() async throws {
    let store = InMemoryRemoteCredentialStore()
    let keys = TestSigningKeys()
    let probe = PairingTransport { _ in (200, Data()) }
    let transport = PairingTransport { request in
        if request.url?.path() == "/api/remote/devices", request.httpMethod == "POST" {
            return (201, try responseJSON())
        }
        return (404, Data())
    }
    let suiteName = "EMSControlRemotePairingTests." + UUID().uuidString
    let defaults = try #require(UserDefaults(suiteName: suiteName))
    defer { defaults.removePersistentDomain(forName: suiteName) }
    let widget = AppGroupConfigStore(defaults: defaults)
    let widgetConfig = WidgetServerConfig(baseURL: URL(string: "http://192.168.10.21:8080")!, token: "widget-only")
    widget.save(widgetConfig)
    let dashboard = DashboardStore(client: nil, credentialStore: TestLANCredentials(), widgetConfig: widget,
                                   widgetSnapshotCache: WidgetSnapshotCache(defaults: defaults))
    dashboard.remoteAccess = RemoteAccessSession(store: store, keys: keys, lan: transport, probe: probe, now: { epoch })
    let request = try #require(dashboard.prepareRemotePairing(pairingURL()))
    await dashboard.pairRemote(request, deviceName: "iPhone")
    #expect(dashboard.remotePairingError == nil)
    #expect(dashboard.isRemotelyPaired)
    #expect(dashboard.connectionRoute == .home)
    #expect(dashboard.client?.usesDeviceAuthentication == true)
    #expect(store.load()?.remoteURL == remote)
    #expect(widget.load() == widgetConfig)
}

@Test @MainActor func awayReadsStillWorkWhenSettingsAndMarkReadAreDenied() async throws {
    let sessionList = CarSession.demoSessions
    let feed = NotificationsResponse(items: NotificationItem.demoItems, unread: 1)
    let transport = PairingTransport { request in
        switch request.url?.path() {
        case "/api/car/sessions":
            return (200, try JSONEncoder.ems.encode(CarSessionsResponse(sessions: sessionList, days: 14)))
        case "/api/notifications":
            return (200, try JSONEncoder.ems.encode(feed))
        default: return (404, Data())
        }
    }
    let saved = credentials()
    let client = APIClient(baseURL: remote, transport: transport,
                           authentication: .init(deviceID: saved.deviceID, token: saved.token,
                                                 signer: SoftwareDeviceSigner(), now: { epoch }),
                           remoteFailures: .init(relayURL: relay, probe: transport))
    let car = CarStore(client: client)
    await car.refresh()
    #expect(car.loaded)
    #expect(car.sessions == sessionList)
    #expect(car.errorMessage == RemoteAccessFailure.notAvailableAway.errorDescription)

    let notifications = NotificationsStore(client: client)
    await notifications.refresh()
    #expect(notifications.items == feed.items)
    #expect(await notifications.markAllRead() == .notAvailableAway)
    #expect(notifications.unread == 1)
    #expect(notifications.items == feed.items)
}

@Test
func relayPushTestIsASignedBodylessHomeOnlyPost() async throws {
    let signer = SoftwareDeviceSigner()
    let device = credentials()
    let transport = PairingTransport { _ in (200, Data(#"{"sent":true}"#.utf8)) }
    let authentication = DeviceRequestAuthentication(
        deviceID: device.deviceID, token: device.token, signer: signer, now: { epoch }
    )
    let home = APIClient(baseURL: lan, transport: transport, authentication: authentication)
    let away = APIClient(baseURL: remote, transport: transport, authentication: authentication,
                         remoteFailures: .init(relayURL: relay, probe: transport))
    try await home.testRelayPush()
    let post = try #require(await transport.requests.first)
    #expect(post.httpMethod == "POST")
    #expect(post.url?.absoluteString == lan.absoluteString + "/api/remote/devices/self/push/test")
    #expect(post.httpBody?.isEmpty != false)
    _ = try assertSigned(post, by: signer, forDevice: device)
    await #expect(throws: RemoteAccessFailure.notAvailableAway) {
        try await away.testRelayPush()
    }
}

@Test @MainActor func signedPlanPreferencesUseOnlyAllowedKeysAtHomeAndAway() async throws {
    let saved = credentials()
    let store = InMemoryRemoteCredentialStore()
    store.save(saved)
    let keys = TestSigningKeys()
    let transport = PairingTransport { request in
        if request.httpMethod == "POST" {
            return (200, Data(#"{"values":{"strategy.nightly_full":true}}"#.utf8))
        }
        return (200, Data(#"""
        {"values":{"strategy.nightly_full":false,"control.operational":false,"battery.usable_kwh":10.8},
         "editable":["strategy.nightly_full","control.operational","battery.usable_kwh"]}
        """#.utf8))
    }
    let session = RemoteAccessSession(
        store: store, keys: keys, lan: transport, probe: PairingTransport { _ in (200, Data()) },
        remoteTransport: { _, _ in transport }, now: { epoch }
    )
    try session.restore()
    for route in [ConnectionRoute.home, .away] {
        let client = try session.client(for: route, lanToken: nil)
        var draft: InstallationSettings
        if route == .home {
            draft = try await client.fetchInstallation()
            #expect(draft.value(.capacity) == 10.8)
        } else {
            draft = try await client.fetchPlanPreferences()
            #expect(draft.value(.capacity) == nil)
        }
        #expect(draft.editable(.nightlyFull))
        #expect(!draft.editable(.operate))
        #expect(!draft.canEdit(.capacity, winter: false))
        draft.select(.nightlyFull, .bool(true))
        let savedValues = try await client.saveInstallation(draft, page: .battery, winter: false)
        #expect(savedValues == ["strategy.nightly_full": .bool(true)])
        let request = try #require(await transport.requests.last)
        #expect(request.url?.path == "/api/plan-preferences")
        #expect(request.httpMethod == "POST")
        _ = try assertSigned(request, by: keys.signer, forDevice: saved)
        if route == .away {
            // Access can be revoked while the settings page is open.
            await transport.setReply { _ in (403, Data()) }
            await #expect(throws: APIClientError.httpStatus(403)) {
                _ = try await client.saveInstallation(draft, page: .battery, winter: false)
            }
            await transport.setReply { _ in (200, Data(#"{"values":{"strategy.nightly_full":false}}"#.utf8)) }
            await #expect(throws: APIClientError.invalidResponse) {
                _ = try await client.saveInstallation(draft, page: .battery, winter: false)
            }
            #expect(draft.dirty(.battery))
        }
    }
}

@Test @MainActor func signedBatteryOptionsCompareAndSaveAtHomeAndAway() async throws {
    let saved = credentials()
    let store = InMemoryRemoteCredentialStore()
    store.save(saved)
    let keys = TestSigningKeys()
    let transport = PairingTransport { request in
        let result = #"""
        {"revision":"v1","saved":{"mode":"cheap","value":17,"advice":false,"reserve":2},
         "active":{"mode":"auto","value":0},"history":[
            {"at":"2026-12-20T23:00:00Z","mode":"full","value":0,"reserve":3,"advice":true}
         ],"watch":false,"trial":true,
         "editable":true,"current":{"state":"pending"},"preview":{"state":"limited",
         "pct":63,"points":[{"time":"02:00","pct":55,"buy":true,"price":0.12},
         {"time":"02:15","pct":63,"buy":false}]}}
        """#
        return (200, Data(result.utf8))
    }
    let session = RemoteAccessSession(
        store: store, keys: keys, lan: transport, probe: PairingTransport { _ in (200, Data()) },
        remoteTransport: { _, _ in transport }, now: { epoch }
    )
    try session.restore()
    for route in [ConnectionRoute.home, .away] {
        let client = try session.client(for: route, lanToken: nil)
        let result = try await client.batteryOptions()
        #expect(result.preview.windows == ["02:00–02:15"])
        #expect(result.trial && result.saved.mode == .cheap)
        let previous = try #require(result.history.first)
        #expect(previous.at == "2026-12-20T23:00:00Z")
        #expect(previous.choice.mode == .full && previous.choice.reserve == 3 && previous.choice.advice)
        let preview = try await client.batteryOptions(result.saved)
        let query = try #require(await transport.requests.last)
        #expect(query.url?.query == "mode=cheap&value=17")
        try await client.saveBatteryChoice(preview.saved, revision: preview.revision)
        let post = try #require(await transport.requests.last)
        #expect(post.url?.path == "/api/battery-options")
        let bytes = try #require(post.httpBody)
        let payload = try #require(JSONSerialization.jsonObject(with: bytes) as? [String: Any])
        #expect(Set(payload.keys) == ["mode", "value", "revision", "reserve", "advice"])
        #expect(payload["revision"] as? String == "v1")
        #expect(payload["mode"] as? String == "cheap")
        #expect(String(decoding: bytes, as: UTF8.self).contains(#""value":17"#))
        #expect(!String(decoding: bytes, as: UTF8.self).contains(#""value":17."#))
        #expect(post.httpMethod == "POST")
        _ = try assertSigned(post, by: keys.signer, forDevice: saved)
    }
}


@Test @MainActor func signedReminderIsAvailableToPairedPhonesAtHomeAndAway() async throws {
    let store = InMemoryRemoteCredentialStore()
    store.save(credentials())
    let transport = PairingTransport { request in
        #expect(request.url?.path == "/api/push/reminder")
        #expect(request.value(forHTTPHeaderField: "X-EMS-Signature") != nil)
        #expect(request.httpMethod == "POST")
        return (200, Data(#"{"scheduled":true}"#.utf8))
    }
    let session = RemoteAccessSession(
        store: store, keys: TestSigningKeys(), lan: transport,
        probe: PairingTransport { _ in (200, Data()) },
        remoteTransport: { _, _ in transport }, now: { epoch }
    )
    try session.restore()
    for route in [ConnectionRoute.home, .away] {
        let client = try session.client(for: route, lanToken: nil)
        let scheduled = try await client.setCableReminder("example", cancel: false, token: "phone")
        #expect(scheduled)
    }
}

@Test @MainActor func managementFollowsOneSignedPhoneAtHomeAndAway() async throws {
    let saved = credentials()
    let store = InMemoryRemoteCredentialStore()
    store.save(saved)
    let keys = TestSigningKeys()
    for route in [ConnectionRoute.home, .away] {
        let transport = PairingTransport { request in
            if request.url?.path == "/api/auth" {
                return (200, Data(#"""
                {"required":true,"authenticated":true,"phone_management":true,"user":{"username":"owner","role":"admin"}}
                """#.utf8))
            }
            if request.httpMethod == "POST" {
                return (200, Data(#"{"values":{"ev.circuit_a":16}}"#.utf8))
            }
            return (200, Data(#"""
            {"installation_admin":true,"configured_limits":["control.grid_limit_w"],
             "values":{"control.dry_run":true,"control.operational":false,"ev.circuit_a":0,"control.grid_fuse":"3x25","control.grid_limit_w":17250}}
            """#.utf8))
        }
        let session = RemoteAccessSession(
            store: store, keys: keys, lan: transport, probe: PairingTransport { _ in (200, Data()) },
            remoteTransport: { _, _ in transport }, now: { epoch }
        )
        try session.restore()
        let paired = try session.client(for: route, lanToken: nil)
        #expect(paired.restrictedPhone)
        let client = await paired.refreshingPhoneAccess()
        #expect(client.phoneManagement)
        #expect(client.isAway == (route == .away))
        var draft = try await client.fetchInstallation()
        #expect(draft.access == .admin)
        draft.edit(.circuit, text: "16", winter: true)
        let values = try await client.saveInstallation(draft, page: .meters, winter: true)
        #expect(values["ev.circuit_a"] == .number(16))
        let request = try #require(await transport.requests.last)
        #expect(request.url?.path == "/api/settings")
        #expect(request.value(forHTTPHeaderField: "X-EMS-Expected-Limits") == nil)
        let data = try #require(request.httpBody)
        let payload = try JSONDecoder().decode([String:JSONValue].self, from: data)
        #expect(payload["_expected_limits"] == .object([
            "ev.circuit_a": .null, "control.grid_fuse": .null, "control.grid_limit_w": .number(17250)
        ]))
        _ = try assertSigned(request, by: keys.signer, forDevice: saved)
        draft.select(.watch, .bool(false))
        await #expect(throws: APIClientError.invalidResponse) {
            _ = try await client.saveInstallation(draft, page: .battery, winter: true)
        }
        await transport.setReply { _ in (200, Data(#"{"values":{"control.dry_run":false}}"#.utf8)) }
        _ = try await client.saveInstallation(draft, page: .battery, winter: true, confirmedControl: true)
        let control = try #require(await transport.requests.last)
        let signedBody = try #require(control.httpBody)
        let settings = try JSONDecoder().decode([String:JSONValue].self, from: signedBody)
        #expect(settings["_confirm_control"] == .bool(true))
        #expect(settings["control.dry_run"] == .bool(false))
        _ = try assertSigned(control, by: keys.signer, forDevice: saved)
        await transport.setReply { _ in (200, Data(#"{"removed":true}"#.utf8)) }
        _ = try await client.unregisterPushDevice(token: "mock")
        let push = try #require(await transport.requests.last)
        #expect(push.url?.path == "/api/push/devices")
        #expect(push.httpMethod == "DELETE")
        _ = try assertSigned(push, by: keys.signer, forDevice: saved)
        await transport.setReply { _ in
            (200, Data(#"{"required":true,"authenticated":true,"user":{"username":"owner","role":"admin"}}"#.utf8))
        }
        let revoked = await client.refreshingPhoneAccess()
        #expect(revoked.restrictedPhone)
        await #expect(throws: RemoteAccessFailure.homeLoginRequired) {
            _ = try await revoked.saveInstallation(draft, page: .meters, winter: true)
        }
    }
}
