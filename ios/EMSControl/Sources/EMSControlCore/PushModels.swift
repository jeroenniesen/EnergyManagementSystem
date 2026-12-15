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

public struct RelayPushRegistration: Equatable, Sendable {
    let token: String
    let environment: APNSEnvironment
    let topic: String
    /// This phone's own notification categories (#502): sent with every registration and
    /// stored with the paired device on the Mini, so a change re-registers.
    public let alerts: Bool
    public let tips: Bool

    public init(token: String, environment: APNSEnvironment, topic: String,
                alerts: Bool = true, tips: Bool = false) {
        self.token = token
        self.environment = environment
        self.topic = topic
        self.alerts = alerts
        self.tips = tips
    }

    public func with(alerts: Bool, tips: Bool) -> Self {
        Self(token: token, environment: environment, topic: topic, alerts: alerts, tips: tips)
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
    public let categoriesSupported: Bool?
    public let quietHoursSupported: Bool?
}

/// Choices beyond alerts/tips (homeowner review gap 4): car advice, weekly overview and quiet
/// hours ("HH:mm", both nil = none). Urgent alerts always come through.
public struct PushExtraChoices: Equatable, Sendable {
    public var car: Bool
    public var weekly: Bool
    public var quietStart: String?
    public var quietEnd: String?

    public init(car: Bool, weekly: Bool, quietStart: String? = nil, quietEnd: String? = nil) {
        self.car = car
        self.weekly = weekly
        self.quietStart = quietStart
        self.quietEnd = quietEnd
    }
}

/// The outcome of an end-to-end relay push test (#502).
public enum RelayPushTestOutcome: Equatable, Sendable {
    case sent, notAtHome, notRegistered, miniNotEnrolled, rateLimited, failed

    public var messageKey: String {
        switch self {
        case .sent: "push.relayTestSent"
        case .notAtHome: "push.relayTestNotAtHome"
        case .notRegistered: "push.relayTestNotRegistered"
        case .miniNotEnrolled: "push.relayTestMiniNotEnrolled"
        case .rateLimited: "push.testRateLimited"
        case .failed: "push.relayTestFailed"
        }
    }
}

public struct PushTestResult: Decodable, Sendable {
    public let sent: Int
    public let failed: Int
    public let removed: Int
}
