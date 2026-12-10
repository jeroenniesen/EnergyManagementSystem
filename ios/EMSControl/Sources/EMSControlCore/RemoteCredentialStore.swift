import Foundation
import Security

public struct RemoteCredentials: Codable, Equatable, Sendable {
    public let deviceID: String
    public let token: String
    public let lanURL: URL
    public let remoteURL: URL
    public let relayURL: URL
    public let pins: RemotePins
    public let keyID: UUID
    public internal(set) var expiresAt: Date
    public internal(set) var lastRenewalAttempt: Date
}

public protocol RemoteCredentialStore: Sendable {
    func save(_ credentials: RemoteCredentials) throws
    func load() throws -> RemoteCredentials?
    func delete() throws
}

public struct KeychainRemoteCredentialStore: RemoteCredentialStore {
    private let item: RemoteKeychainItem

    public init(service: String = "EMSControl.remote-access") {
        item = RemoteKeychainItem(service: service, account: "paired-device")
    }

    public func save(_ credentials: RemoteCredentials) throws {
        try item.save(JSONEncoder().encode(credentials))
    }

    public func load() throws -> RemoteCredentials? {
        try item.load().map { try JSONDecoder().decode(RemoteCredentials.self, from: $0) }
    }

    public func delete() throws { try item.delete() }
}

public final class InMemoryRemoteCredentialStore: RemoteCredentialStore, @unchecked Sendable {
    private let lock = NSLock()
    private var credentials: RemoteCredentials?

    public init() {}
    public func save(_ credentials: RemoteCredentials) { lock.withLock { self.credentials = credentials } }
    public func load() -> RemoteCredentials? { lock.withLock { credentials } }
    public func delete() { lock.withLock { credentials = nil } }
}

struct RemoteKeychainItem: Sendable {
    let service: String
    let account: String
    var accessGroup: String? = nil

    private var query: [String: Any] {
        var attributes: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecUseDataProtectionKeychain as String: true
        ]
        attributes[kSecAttrAccessGroup as String] = accessGroup
        return attributes
    }

    func save(_ data: Data) throws {
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]
        let status = SecItemAdd(query.merging(attributes) { _, value in value } as CFDictionary, nil)
        if status == errSecDuplicateItem {
            try check(SecItemUpdate(query as CFDictionary, attributes as CFDictionary))
        } else {
            try check(status)
        }
    }

    func load() throws -> Data? {
        var request = query
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        try check(status)
        guard let data = result as? Data else { throw KeychainCredentialError.unexpectedStatus(errSecDecode) }
        return data
    }

    func delete() throws {
        let status = SecItemDelete(query as CFDictionary)
        if status != errSecItemNotFound { try check(status) }
    }

    private func check(_ status: OSStatus) throws {
        guard status == errSecSuccess else { throw KeychainCredentialError.unexpectedStatus(status) }
    }
}
