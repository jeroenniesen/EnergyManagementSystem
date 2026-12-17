import Foundation

/// Homeowner review gap 2: control the battery from the app — at home with a LAN login, away from
/// home only when the admin allowed it for this phone. Away, the server accepts only these three:
/// hold full (`hold_reserve`, at most 8 h), charge now (must-charge) and back to automatic.
public struct BatteryOverrideState: Decodable, Equatable, Sendable {
    public let intent: String?
    public let expiresAt: String?
    public let active: Bool
    public let secondsRemaining: Int?

    public var isHoldingFull: Bool { active && intent == BatteryControl.holdIntent }
}

public struct MustChargeState: Decodable, Equatable, Sendable {
    public let active: Bool
    public let targetSoc: Double?
    public let deadline: String?
    public let watchOnly: Bool?
    /// Stored and not expired, also while it does not engage. Absent on older servers.
    public let scheduled: Bool?
    public let warning: String?
    public let unreachableReason: String?
    public let targetMet: Bool?
    public let keepUntilDeadline: Bool?
    public let priceLimit: Double?
    public let notifyRisk: Bool?
    public let notifySuccess: Bool?

    public var hasRequest: Bool { active || scheduled == true || targetSoc != nil }
    public var planningWarning: String? { unreachableReason ?? warning }
}

public enum BatteryControl {
    public static let holdIntent = "hold_reserve"
    /// The server's override cap (#135): longer holds are refused.
    public static let maxHoldHours = 8
}

/// Why a control action was refused, for a message the resident understands.
public enum BatteryControlFailure: Error, Equatable, Sendable {
    /// Away from home and the admin has not allowed control for this phone (403).
    case notAllowedAway
    /// At home: this account may not control the battery (a reader, 403).
    case forbidden
    /// The server refused the request as invalid (422), e.g. no prices or battery data.
    case refused
    case failed
}

private struct OverrideRequest: Encodable {
    let intent: String?
    let minutes: Int?

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(intent, forKey: .intent)  // null clears
        try c.encodeIfPresent(minutes, forKey: .minutes)
    }

    enum CodingKeys: String, CodingKey { case intent, minutes }
}

private struct MustChargeRequest: Encodable {
    let targetSoc: Int
    let deadline: String
    let keepUntilDeadline = true
    let choice: String?
    let priceLimit: Double?
    let revision: String?
    let notifyRisk: Bool?
    let notifySuccess: Bool?

    enum CodingKeys: String, CodingKey {
        case targetSoc = "target_soc"
        case deadline
        case keepUntilDeadline = "keep_until_deadline"
        case choice, revision
        case priceLimit = "price_limit"
        case notifyRisk = "notify_risk"
        case notifySuccess = "notify_success"
    }
}

extension APIClient {
    public func fetchOverride() async throws -> BatteryOverrideState {
        try await controlRequest("api/override", method: "GET", body: nil)
    }

    public func fetchMustCharge() async throws -> MustChargeState {
        try await controlRequest("api/override/must-charge", method: "GET", body: nil)
    }

    /// Hold the battery full for `hours` (1...8).
    public func holdBatteryFull(hours: Int) async throws -> BatteryOverrideState {
        let minutes = min(max(hours, 1), BatteryControl.maxHoldHours) * 60
        return try await controlRequest(
            "api/override", method: "POST",
            body: JSONEncoder().encode(OverrideRequest(intent: BatteryControl.holdIntent, minutes: minutes)))
    }

    /// Back to the automatic plan: clears a hold and a charge-now.
    public func returnToAutomatic() async throws {
        let _: BatteryOverrideState = try await controlRequest(
            "api/override", method: "POST",
            body: JSONEncoder().encode(OverrideRequest(intent: nil, minutes: nil)))
        let _: MustChargeState = try await controlRequest(
            "api/override/must-charge", method: "DELETE", body: nil)
    }

    /// Charge to `targetSoc` % by `deadline` (at most 24 h ahead). Sent as an ISO-8601 instant,
    /// so a phone in another time zone than the Mini still means the same moment.
    public func chargeNow(targetSoc: Int, deadline: Date, notifyRisk: Bool = true,
                          notifySuccess: Bool = false, option: ChargeOption? = nil,
                          revision: String? = nil) async throws -> MustChargeState {
        try await controlRequest(
            "api/override/must-charge", method: "POST",
            body: JSONEncoder().encode(MustChargeRequest(
                targetSoc: targetSoc, deadline: option?.deadline ?? ISO8601DateFormatter().string(from: deadline),
                choice: option?.kind, priceLimit: option?.limit, revision: option == nil ? nil : revision,
                notifyRisk: notifyRisk ? nil : false, notifySuccess: notifySuccess ? true : nil)))
    }

    /// The next moment at the picked clock time: today, or tomorrow when it has passed.
    public static func nextOccurrence(of picked: Date, after now: Date = Date(),
                                      calendar: Calendar = .current) -> Date {
        let parts = calendar.dateComponents([.hour, .minute], from: picked)
        return calendar.nextDate(after: now, matching: parts, matchingPolicy: .nextTime) ?? picked
    }

    private func controlRequest<T: Decodable>(_ path: String, method: String, body: Data?) async throws -> T {
        do {
            return try await sendControl(path, method: method, body: body)
        } catch APIClientError.httpStatus(403) {
            throw isAway ? BatteryControlFailure.notAllowedAway : BatteryControlFailure.forbidden
        } catch APIClientError.httpStatus(409) {
            throw BatteryControlFailure.refused
        } catch APIClientError.httpStatus(422) {
            throw BatteryControlFailure.refused
        }
    }
}
