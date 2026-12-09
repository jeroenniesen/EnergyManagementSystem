import Foundation

public enum APNSEnvironment: String, Sendable {
    case sandbox
    case production

    public init?(infoDictionary: [String: Any]) {
        guard let value = infoDictionary["APS_ENVIRONMENT"] as? String else { return nil }
        self.init(rawValue: value)
    }
}

public enum APNSDeviceToken {
    public static func hexString(from data: Data) -> String {
        data.map { String(format: "%02x", $0) }.joined()
    }
}

public struct PushDeviceRegistration: Decodable, Sendable {
    public let registered: Bool
    public let apnsConfigured: Bool
}

public struct PushDeviceRemoval: Decodable, Sendable {
    public let removed: Bool
}

public struct PushStatus: Decodable, Sendable {
    public let apnsConfigured: Bool
    public let devices: Int
    public let preferencesSupported: Bool?
}

public struct PushTestResult: Decodable, Sendable {
    public let sent: Int
    public let failed: Int
    public let removed: Int
}
