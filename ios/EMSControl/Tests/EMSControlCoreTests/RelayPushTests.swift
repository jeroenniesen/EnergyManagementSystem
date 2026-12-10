import CryptoKit
import Foundation
import Testing
import os
@testable import EMSControlCore

final class TestRelayPushStorage: RelayPushStorage {
    private let state: OSAllocatedUnfairLock<RelayPushState?>

    init(_ initial: RelayPushState? = nil) {
        state = OSAllocatedUnfairLock(initialState: initial)
    }

    func load() -> RelayPushState? { state.withLock { $0 } }
    func update(wait: Bool, _ change: (inout RelayPushState?) -> Void) { state.withLockUnchecked(change) }
    func clear() { state.withLock { $0 = nil } }
}

private struct RelayPushVectors: Decodable {
    struct Example: Decodable {
        let plaintext: String
        let info: String
        let payload: String
    }
    let recipientPrivateKeyRawB64: Data
    let recipientPublicKeyRawB64: Data
    let miniId: String
    let handle: String
    let cases: [Example]

    static func load() throws -> Self {
        var root = URL(fileURLWithPath: #filePath)
        for _ in 0..<5 { root.deleteLastPathComponent() }
        let file = root.appending(path: "docs/test-vectors/relay-push-v1.json")
        return try JSONDecoder.ems.decode(Self.self, from: Data(contentsOf: file))
    }
}

@Test func relayPushVectorsDecryptByteForByte() throws {
    let vectors = try RelayPushVectors.load()
    let key = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: vectors.recipientPrivateKeyRawB64)
    #expect(key.publicKey.rawRepresentation == vectors.recipientPublicKeyRawB64)
    let store = RelayPushStore(storage: TestRelayPushStorage(.init(
        pairingID: UUID(), miniID: vectors.miniId, privateKey: key.rawRepresentation
    )))
    for (index, example) in vectors.cases.enumerated() {
        #expect(example.info == "ems-push/v1\n\(vectors.miniId)\n\(vectors.handle)")
        let bytes = try RelayPushNotification.open(example.payload, privateKey: key.rawRepresentation,
                                                   miniID: vectors.miniId, handle: vectors.handle)
        #expect(bytes == Data(example.plaintext.utf8))
        let message = try JSONDecoder().decode(RelayPushPlaintext.self, from: bytes)
        let now = Date(timeIntervalSince1970: Double(message.ts))
        let result = try #require(RelayPushNotification.decrypt(
            ["v": 1, "h": vectors.handle, "p": example.payload], store: store, now: now
        ))
        #expect(result.key == message.key)
        #expect(result.title == message.title)
        #expect(result.body == message.body)
        #expect(try store.load()?.counter == UInt64(index + 1))
    }
}

@Test func relayPushRejectsWrongInfoAndTampering() throws {
    let vectors = try RelayPushVectors.load()
    let example = try #require(vectors.cases.first)
    let key = vectors.recipientPrivateKeyRawB64
    let otherHandle = DeviceSignature.base64URL(Data(repeating: 0xff, count: 16))
    #expect(throws: (any Error).self) {
        try RelayPushNotification.open(example.payload, privateKey: key, miniID: "different", handle: vectors.handle)
    }
    #expect(throws: (any Error).self) {
        try RelayPushNotification.open(example.payload, privateKey: key, miniID: vectors.miniId, handle: otherHandle)
    }
    var tampered = Array(example.payload)
    tampered[60] = tampered[60] == "A" ? "B" : "A"
    #expect(throws: (any Error).self) {
        try RelayPushNotification.open(String(tampered), privateKey: key, miniID: vectors.miniId, handle: vectors.handle)
    }
}

@Test func relayPushValidatesAndCommitsOnlyFullyValidMessages() throws {
    let key = Curve25519.KeyAgreement.PrivateKey()
    let miniID = "abcdefghjkmn"
    let handle = DeviceSignature.base64URL(Data(repeating: 1, count: 16))
    let timestamp: Int64 = 1_796_922_000
    let now = Date(timeIntervalSince1970: Double(timestamp))
    let store = RelayPushStore(storage: TestRelayPushStorage(.init(
        pairingID: UUID(), miniID: miniID, privateKey: key.rawRepresentation
    )))
    func envelope(_ counter: UInt64, time: Int64 = 0, mini: String = miniID, v: Int = 1) throws -> [String: Any] {
        let json = [
            "v": v, "mini": mini, "n": counter, "ts": timestamp + time,
            "key": "battery_full", "title": "Batterij vol", "body": "De batterij is 100% geladen."
        ] as [String: Any]
        var sender = try HPKE.Sender(recipientKey: key.publicKey, ciphersuite: .Curve25519_SHA256_ChachaPoly,
                                     info: Data("ems-push/v1\n\(miniID)\n\(handle)".utf8))
        let ciphertext = try sender.seal(JSONSerialization.data(withJSONObject: json))
        return ["v": 1, "h": handle, "p": DeviceSignature.base64URL(sender.encapsulatedKey + ciphertext)]
    }
    func decrypt(_ envelope: [String: Any]) -> RelayPushNotification? {
        RelayPushNotification.decrypt(envelope, store: store, now: now)
    }

    #expect(try decrypt(envelope(2, time: -86_400))?.title == "Batterij vol")
    #expect(try store.load()?.counter == 2)
    #expect(try decrypt(envelope(2)) == nil)
    #expect(try decrypt(envelope(1)) == nil)
    #expect(try decrypt(envelope(100, time: -86_401)) == nil)
    #expect(try decrypt(envelope(100, time: 301)) == nil)
    #expect(try decrypt(envelope(100, mini: "wrongmini")) == nil)
    #expect(try decrypt(envelope(100, v: 2)) == nil)
    var outer = try envelope(100)
    outer["v"] = 2
    #expect(decrypt(outer) == nil)
    outer["v"] = true
    #expect(decrypt(outer) == nil)
    outer["v"] = 1
    for kind in ["offline", "online"] {
        outer["kind"] = kind
        #expect(decrypt(outer) == nil)
    }
    #expect(try store.load()?.counter == 2)
    #expect(try decrypt(envelope(3, time: 300))?.body == "De batterij is 100% geladen.")
    #expect(try store.load()?.counter == 3)
}

@Test func relayPushRejectsADecryptedMessageAfterItsPairingWasRemoved() throws {
    let old = RelayPushState(pairingID: UUID(), miniID: "mini", privateKey: Data(repeating: 1, count: 32))
    let store = RelayPushStore(storage: TestRelayPushStorage(old))
    try store.clear()
    #expect(try !store.accept(1, for: old))
    #expect(try store.load() == nil)
}
