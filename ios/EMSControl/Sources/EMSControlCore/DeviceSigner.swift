import CryptoKit
import Foundation
import Security

public protocol DeviceSigner: Sendable {
    var publicKeyX963: Data { get }
    func sign(message: Data) throws -> Data
}

public struct SoftwareDeviceSigner: DeviceSigner {
    private let key: P256.Signing.PrivateKey

    public init() { key = P256.Signing.PrivateKey() }

    fileprivate init(rawRepresentation: Data) throws {
        key = try P256.Signing.PrivateKey(rawRepresentation: rawRepresentation)
    }

    fileprivate var rawRepresentation: Data { key.rawRepresentation }
    public var publicKeyX963: Data { key.publicKey.x963Representation }

    public func sign(message: Data) throws -> Data {
        try key.signature(for: message).derRepresentation
    }
}

public enum DeviceSigningError: Error, Equatable {
    case keyUnavailable
    case signingFailed
    case invalidRequest
    case randomFailure(OSStatus)
}

// Security does not annotate SecKey as Sendable. Serialize access to the private key handle.
public final class SecureEnclaveDeviceSigner: DeviceSigner, @unchecked Sendable {
    private let lock = NSLock()
    private let key: SecKey
    public let publicKeyX963: Data

    fileprivate init(key: SecKey) throws {
        guard let publicKey = SecKeyCopyPublicKey(key),
              let data = SecKeyCopyExternalRepresentation(publicKey, nil) as Data? else {
            throw DeviceSigningError.keyUnavailable
        }
        self.key = key
        self.publicKeyX963 = data
    }

    public func sign(message: Data) throws -> Data {
        try lock.withLock {
            guard let signature = SecKeyCreateSignature(
                key, .ecdsaSignatureMessageX962SHA256, message as CFData, nil
            ) as Data? else { throw DeviceSigningError.signingFailed }
            return signature
        }
    }
}

public protocol DeviceSigningKeyStore: Sendable {
    func create(id: UUID) throws -> any DeviceSigner
    func load(id: UUID) throws -> any DeviceSigner
    func delete(id: UUID) throws
}

public struct KeychainDeviceSigningKeyStore: DeviceSigningKeyStore {
    private let service: String

    public init(service: String = "EMSControl.remote-signing") { self.service = service }

    public func create(id: UUID) throws -> any DeviceSigner {
        guard SecureEnclave.isAvailable else {
            let signer = SoftwareDeviceSigner()
            try softwareItem(id).save(signer.rawRepresentation)
            return signer
        }
        guard let access = SecAccessControlCreateWithFlags(
            nil, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly, .privateKeyUsage, nil
        ), let key = SecKeyCreateRandomKey([
            kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
            kSecAttrKeySizeInBits as String: 256,
            kSecAttrTokenID as String: kSecAttrTokenIDSecureEnclave,
            kSecUseDataProtectionKeychain as String: true,
            kSecPrivateKeyAttrs as String: [
                kSecAttrIsPermanent as String: true,
                kSecAttrApplicationTag as String: tag(id),
                kSecAttrAccessControl as String: access
            ]
        ] as CFDictionary, nil) else { throw DeviceSigningError.keyUnavailable }
        return try SecureEnclaveDeviceSigner(key: key)
    }

    public func load(id: UUID) throws -> any DeviceSigner {
        guard SecureEnclave.isAvailable else {
            guard let data = try softwareItem(id).load() else { throw DeviceSigningError.keyUnavailable }
            return try SoftwareDeviceSigner(rawRepresentation: data)
        }
        var query = hardwareQuery(id)
        query[kSecReturnRef as String] = true
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess else { throw KeychainCredentialError.unexpectedStatus(status) }
        guard let item, CFGetTypeID(item) == SecKeyGetTypeID() else { throw DeviceSigningError.keyUnavailable }
        return try SecureEnclaveDeviceSigner(key: item as! SecKey)
    }

    public func delete(id: UUID) throws {
        if SecureEnclave.isAvailable {
            let status = SecItemDelete(hardwareQuery(id) as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else {
                throw KeychainCredentialError.unexpectedStatus(status)
            }
        }
        try softwareItem(id).delete()
    }

    private func tag(_ id: UUID) -> Data { Data("\(service).\(id.uuidString)".utf8) }

    private func hardwareQuery(_ id: UUID) -> [String: Any] {
        [
            kSecClass as String: kSecClassKey,
            kSecAttrKeyType as String: kSecAttrKeyTypeECSECPrimeRandom,
            kSecAttrKeyClass as String: kSecAttrKeyClassPrivate,
            kSecUseDataProtectionKeychain as String: true,
            kSecAttrApplicationTag as String: tag(id)
        ]
    }

    private func softwareItem(_ id: UUID) -> RemoteKeychainItem {
        RemoteKeychainItem(service: service, account: id.uuidString)
    }
}

public enum DeviceSignature {
    public static func message(
        deviceID: String, method: String, pathAndQuery: String,
        timestamp: Int64, nonce: String, body: Data
    ) -> Data {
        let hash = SHA256.hash(data: body).map { String(format: "%02x", $0) }.joined()
        return Data([
            "ems-device/v1", deviceID, method.uppercased(), pathAndQuery, String(timestamp), nonce, hash
        ].joined(separator: "\n").utf8)
    }

    public static func header(timestamp: Int64, nonce: String, signature: Data) -> String {
        "v1 ts=\(timestamp), nonce=\(nonce), sig=\(base64URL(signature))"
    }

    static func base64URL(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}

struct DeviceRequestAuthentication: Sendable {
    let deviceID: String
    let token: String
    let signer: any DeviceSigner
    let now: @Sendable () -> Date

    func sign(_ request: inout URLRequest) throws {
        guard let url = request.url, let method = request.httpMethod,
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              request.httpBodyStream == nil else { throw DeviceSigningError.invalidRequest }
        let path = components.percentEncodedPath.isEmpty ? "/" : components.percentEncodedPath
        let target = path + (components.percentEncodedQuery.map { "?" + $0 } ?? "")
        var bytes = [UInt8](repeating: 0, count: 16)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        guard status == errSecSuccess else { throw DeviceSigningError.randomFailure(status) }
        let nonce = DeviceSignature.base64URL(Data(bytes))
        let timestamp = Int64(now().timeIntervalSince1970.rounded(.down))
        let message = DeviceSignature.message(
            deviceID: deviceID, method: method, pathAndQuery: target,
            timestamp: timestamp, nonce: nonce, body: request.httpBody ?? Data()
        )
        let signature = try signer.sign(message: message)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue(DeviceSignature.header(timestamp: timestamp, nonce: nonce, signature: signature),
                         forHTTPHeaderField: "X-EMS-Signature")
    }
}
