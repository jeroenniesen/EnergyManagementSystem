import CryptoKit
import Darwin
import Foundation

struct RelayPushState: Codable, Equatable, Sendable {
    let pairingID: UUID
    let miniID: String
    let privateKey: Data
    var counter: UInt64?
}

protocol RelayPushStorage: Sendable {
    func load() throws -> RelayPushState?
    func update(wait: Bool, _ change: (inout RelayPushState?) -> Void) throws
    func clear() throws
}

struct RelayPushStore: Sendable {
    private let storage: any RelayPushStorage

    init(storage: any RelayPushStorage = KeychainRelayPushStorage()) {
        self.storage = storage
    }

    func load() throws -> RelayPushState? { try storage.load() }

    func publicKey(for credentials: RemoteCredentials) throws -> Data {
        guard let miniID = credentials.remoteURL.host()?.split(separator: ".").first.map(String.init) else {
            throw RelayPushError.storageUnavailable
        }
        var result: RelayPushState?
        try storage.update(wait: true) { state in
            if state?.pairingID != credentials.keyID || state?.miniID != miniID {
                state = RelayPushState(pairingID: credentials.keyID, miniID: miniID,
                                       privateKey: Curve25519.KeyAgreement.PrivateKey().rawRepresentation)
            }
            result = state
        }
        guard let result else { throw RelayPushError.storageUnavailable }
        return try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: result.privateKey).publicKey.rawRepresentation
    }

    func accept(_ counter: UInt64, for snapshot: RelayPushState) throws -> Bool {
        var accepted = false
        try storage.update(wait: false) { state in
            guard let current = state, current.pairingID == snapshot.pairingID,
                  current.privateKey == snapshot.privateKey, current.miniID == snapshot.miniID,
                  current.counter.map({ counter > $0 }) ?? true else { return }
            state?.counter = counter
            accepted = true
        }
        return accepted
    }

    func clear() throws { try storage.clear() }
}

struct KeychainRelayPushStorage: RelayPushStorage {
    private var item: RemoteKeychainItem? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "EMSRelayPushKeychainGroup") as? String,
              !group.isEmpty else { return nil }
        return RemoteKeychainItem(service: "EMSControl.relay-push", account: "paired-mini", accessGroup: group)
    }

    func load() throws -> RelayPushState? {
        try item?.load().map { try JSONDecoder().decode(RelayPushState.self, from: $0) }
    }

    func update(wait: Bool, _ change: (inout RelayPushState?) -> Void) throws {
        guard let item else { throw RelayPushError.storageUnavailable }
        try withLock(wait: wait) {
            let original = try load()
            var state = original
            change(&state)
            if let state, state != original { try item.save(JSONEncoder().encode(state)) }
        }
    }

    func clear() throws {
        guard let item else { return }
        try withLock(wait: true) { try item.delete() }
    }

    private func withLock(wait: Bool, _ operation: () throws -> Void) throws {
        guard let directory = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: AppGroupConfigStore.appGroupID
        ) else { throw RelayPushError.storageUnavailable }
        // The empty lock file serializes Keychain writes between the app and the extension.
        // Each read/modify/write rechecks the current pairing and counter under this lock.
        let fd = open(directory.appending(path: "relay-push.lock").path, O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw RelayPushError.storageUnavailable }
        defer { close(fd) }
        // The extension never blocks indefinitely: it tries for about a second (two pushes at
        // once, or the app rotating the key), then shows the neutral fallback.
        var locked = flock(fd, wait ? LOCK_EX : LOCK_EX | LOCK_NB) == 0
        var attempts = 0
        while !locked, !wait, attempts < 20 {
            usleep(50_000)
            attempts += 1
            locked = flock(fd, LOCK_EX | LOCK_NB) == 0
        }
        guard locked else { throw RelayPushError.storageUnavailable }
        try operation()
    }
}
