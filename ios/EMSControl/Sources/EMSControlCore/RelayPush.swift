import CoreFoundation
import CryptoKit
import Foundation

struct RelayPushPlaintext: Decodable {
    let v: Int
    let mini: String
    let n: UInt64
    let ts: Int64
    let key: String
    let title: String
    let body: String
    let goal_ref: String?
    let reminder: String?
}

public struct RelayPushNotification {
    public let key: String
    public let title: String
    public let body: String
    public let goalRef: String?
    public let reminder: String?

    /// Returns nil when the caller should deliver the original APNs content.
    public static func decrypt(_ envelope: [String: Any]) -> Self? {
        decrypt(envelope, store: RelayPushStore(), now: Date())
    }

    static func decrypt(_ envelope: [String: Any], store: RelayPushStore, now: Date) -> Self? {
        let kind = envelope["kind"] as? String
        guard kind != "offline", kind != "online",
              let version = envelope["v"] as? NSNumber, CFGetTypeID(version) != CFBooleanGetTypeID(),
              version == 1,
              let handle = envelope["h"] as? String, decodeBase64URL(handle)?.count == 16,
              let payload = envelope["p"] as? String,
              let state = try? store.load(),
              let bytes = try? open(payload, privateKey: state.privateKey, miniID: state.miniID, handle: handle),
              let message = try? JSONDecoder().decode(RelayPushPlaintext.self, from: bytes),
              message.v == 1, message.mini == state.miniID,
              (-300...86_400).contains(now.timeIntervalSince1970 - Double(message.ts)),
              (try? store.accept(message.n, for: state)) == true else { return nil }
        return Self(key: message.key, title: message.title, body: message.body,
                    goalRef: message.goal_ref, reminder: message.reminder)
    }

    static func open(_ payload: String, privateKey: Data, miniID: String, handle: String) throws -> Data {
        guard let blob = decodeBase64URL(payload), blob.count >= 32 + 16 else {
            throw RelayPushError.invalidPayload
        }
        let key = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: privateKey)
        var recipient = try HPKE.Recipient(
            privateKey: key, ciphersuite: .Curve25519_SHA256_ChachaPoly,
            info: Data("ems-push/v1\n\(miniID)\n\(handle)".utf8),
            encapsulatedKey: Data(blob.prefix(32))
        )
        return try recipient.open(blob.dropFirst(32), authenticating: Data())
    }

    private static func decodeBase64URL(_ value: String) -> Data? {
        let standard = value.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        let padding = String(repeating: "=", count: (4 - standard.utf8.count % 4) % 4)
        guard let decoded = Data(base64Encoded: standard + padding),
              DeviceSignature.base64URL(decoded) == value else { return nil }
        return decoded
    }
}

enum RelayPushError: Error {
    case invalidPayload
    case storageUnavailable
}
