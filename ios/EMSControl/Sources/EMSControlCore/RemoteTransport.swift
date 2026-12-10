import CryptoKit
import Foundation
import Security

public enum SPKIPin {
    // SEQUENCE { AlgorithmIdentifier { id-ecPublicKey, prime256v1 }, BIT STRING (65-byte point) }
    private static let p256Header = Data([
        0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01,
        0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x03, 0x01, 0x07, 0x03, 0x42, 0x00
    ])

    public static func sha256(of certificate: SecCertificate) -> String? {
        guard let key = SecCertificateCopyKey(certificate),
              let attributes = SecKeyCopyAttributes(key) as? [String: Any],
              attributes[kSecAttrKeyType as String] as? String == kSecAttrKeyTypeECSECPrimeRandom as String,
              attributes[kSecAttrKeySizeInBits as String] as? Int == 256,
              let point = SecKeyCopyExternalRepresentation(key, nil) as Data?,
              point.count == 65, point.first == 0x04 else { return nil }
        return Data(SHA256.hash(data: p256Header + point)).base64EncodedString()
    }

    static func matches(_ certificate: SecCertificate, pins: RemotePins) -> Bool {
        guard let pin = sha256(of: certificate) else { return false }
        return pin == pins.primary || pin == pins.backup
    }
}

struct RemoteTrust: Sendable {
    let host: String
    let pins: RemotePins

    func validate(_ challenge: URLAuthenticationChallenge) -> RemoteAccessFailure? {
        guard challenge.protectionSpace.host.caseInsensitiveCompare(host) == .orderedSame,
              let trust = challenge.protectionSpace.serverTrust else { return .untrustedCertificate }
        return validate(trust)
    }

    func validate(_ trust: SecTrust) -> RemoteAccessFailure? {
        guard SecTrustSetPolicies(trust, SecPolicyCreateSSL(true, host as CFString)) == errSecSuccess else {
            return .untrustedCertificate
        }
        let trusted = SecTrustEvaluateWithError(trust, nil)
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first else { return .untrustedCertificate }
        guard SPKIPin.matches(leaf, pins: pins) else { return .pinMismatch }
        return trusted ? nil : .untrustedCertificate
    }
}

// Implement the task-level challenge callback so an individual failed handshake can report its
// pin error to the request that triggered it. The session also installs a delegate with the same
// pin policy, so any challenge routed there is subject to the same checks.
private final class RemoteSessionDelegate: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    private let trust: RemoteTrust?
    private let lock = NSLock()
    private var failure: RemoteAccessFailure?

    init(trust: RemoteTrust?) { self.trust = trust }

    var trustFailure: RemoteAccessFailure? { lock.withLock { failure } }

    func urlSession(
        _ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
        completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
        // Never forward a claim code or a device token to a different request target.
        completionHandler(nil)
    }

    func urlSession(
        _ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        guard let trust,
              challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust else {
            completionHandler(.performDefaultHandling, nil)
            return
        }
        if let failure = trust.validate(challenge) {
            let recipient = (task.delegate as? RemoteSessionDelegate) ?? self
            recipient.lock.withLock { recipient.failure = failure }
            completionHandler(.cancelAuthenticationChallenge, nil)
        } else if let serverTrust = challenge.protectionSpace.serverTrust {
            completionHandler(.useCredential, URLCredential(trust: serverTrust))
        } else {
            completionHandler(.cancelAuthenticationChallenge, nil)
        }
    }
}

final class RemoteURLSessionTransport: HTTPTransport {
    private let session: URLSession
    private let trust: RemoteTrust?

    static let direct = RemoteURLSessionTransport(trust: nil, resourceTimeout: 30)
    static let probe = RemoteURLSessionTransport(trust: nil, resourceTimeout: 1.5)

    convenience init(url: URL, pins: RemotePins) {
        self.init(trust: RemoteTrust(host: url.host ?? "", pins: pins), resourceTimeout: 30)
    }

    private init(trust: RemoteTrust?, resourceTimeout: TimeInterval) {
        self.trust = trust
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForResource = resourceTimeout
        session = URLSession(configuration: config, delegate: RemoteSessionDelegate(trust: trust), delegateQueue: nil)
    }

    deinit { session.invalidateAndCancel() }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        if let trust {
            guard request.url?.scheme?.lowercased() == "https",
                  request.url?.host?.caseInsensitiveCompare(trust.host) == .orderedSame,
                  request.url?.port == nil else { throw RemoteAccessFailure.untrustedCertificate }
        }
        let delegate = RemoteSessionDelegate(trust: trust)
        do {
            let (data, response) = try await session.data(for: request, delegate: delegate)
            guard let http = response as? HTTPURLResponse else { throw APIClientError.invalidResponse }
            return (data, http)
        } catch {
            if let failure = delegate.trustFailure { throw failure }
            throw error
        }
    }
}
