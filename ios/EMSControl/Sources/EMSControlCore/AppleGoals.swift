import Foundation
import CryptoKit
#if canImport(ActivityKit) && os(iOS)
import ActivityKit
public struct EMSActivity: ActivityAttributes {
    public typealias ContentState = GoalReading
    public let link: GoalLink
    public init(link: GoalLink) { self.link = link }
}
#endif

public struct GoalLink: Codable, Hashable, Identifiable, Sendable {
    public var id: String { subject.rawValue + scope + identity }
    public let scope: String
    public let subject: GoalSubject
    public let identity: String

    public init(_ reading: GoalReading, scope: String) {
        subject = reading.subject
        identity = reading.identity
        self.scope = scope
    }

    public func url(_ scheme: String) -> URL? {
        URL(string: scheme + "://goal/" + subject.rawValue + "/" + scope + "/" + identity)
    }

    public init?(url: URL, scheme: String) {
        let path = url.pathComponents
        guard path.count == 4, let subject = GoalSubject(rawValue: path[1]),
              UUID(uuidString: path[2]) != nil, path[3].count == 64,
              path[3].allSatisfy({ $0.isHexDigit && $0.isASCII }) else { return nil }
        self.subject = subject
        scope = path[2]
        identity = path[3]
        guard self.url(scheme)?.absoluteString == url.absoluteString else { return nil }
    }
}

extension GoalReading {
    public static func example(_ subject: GoalSubject, now: Date) -> Self {
        Self(subject: subject, identity: "", observed: now, validUntil: now.addingTimeInterval(900),
             percent: subject == .car ? 72 : 63, deadline: now.addingTimeInterval(2700),
             target: subject == .car ? 80 : 70, tibber: subject == .car, demo: true, zone: nil)
    }

    private static func digest(_ value: String) -> String {
        SHA256.hash(data: Data(value.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func key(_ kind: GoalSubject, due: Date?, target: Double?, context: String) -> String {
        let fields = [kind.rawValue, String(due?.timeIntervalSince1970 ?? 0), String(target ?? -1), context]
        return digest(fields.joined(separator: "|"))
    }

    public static func home(_ status: StatusSnapshot, _ plan: BatteryPlanSnapshot, zone: String?,
                            now: Date, demo: Bool = false) -> Self {
        let goal = plan.graph.chargeGoal
        let target = goal?.targetSocPct
        let due = goal?.due
        let observed = demo ? now : status.socObservedAt.flatMap(ISOTimestamp.parse)
        let until = demo ? now.addingTimeInterval(900) : status.socValidUntil.flatMap(ISOTimestamp.parse)
        return Self(subject: .home, identity: key(.home, due: due, target: target, context: goal?.reference ?? ""),
                    observed: observed, validUntil: until,
                    percent: status.batteryReachable == false && !demo ? nil : status.socPct,
                    deadline: due, target: target, tibber: false, demo: demo, zone: zone,
                    notificationReference: goal?.reference.map { digest("home|" + $0) })
    }

    public static func car(_ plan: CarPlanSnapshot, now: Date, demo: Bool = false) -> Self? {
        guard plan.enabled, plan.pausedForAway != true else { return nil }
        let option = plan.journey?.recommended
        let first = plan.plan?.deadlines.first
        let skip = plan.skipToday?.active == true
        let date = option?.readyBy ?? first?.readyBy ?? plan.nextTrip?.readyBy
        let due = skip ? nil : date.flatMap(ISOTimestamp.parse)
        let target = skip ? nil : option?.targetPct ?? first?.minPct ?? plan.nextTrip.map { Double($0.minPct) }
        let soc = plan.soc
        // Manual anchors and meter-derived estimates must never confirm a departure.
        let measured = ["tibber", "home_assistant"].contains(soc?.source ?? "") && soc?.stale == false
            && plan.needsAnchor != true && plan.vehicleIssue == nil
        let observed = demo ? now : soc?.anchorTs.flatMap(ISOTimestamp.parse)
        let context = (plan.car?.id ?? "") + "|" + String(plan.tripRevision ?? 0)
        let charger = plan.charger
        var reference: String?
        if let due, let target, (0...100).contains(target) {
            reference = digest(["car", String(Int(due.timeIntervalSince1970)), String(Int(target)), context].joined(separator: "|"))
        }
        return Self(subject: .car, identity: key(.car, due: due, target: target, context: context),
                    observed: measured || demo ? observed : nil, validUntil: observed?.addingTimeInterval(900),
                    percent: measured || demo ? soc?.socPct : nil, deadline: due, target: target,
                    tibber: plan.parallel?.declared == true, demo: demo, zone: plan.timeZone,
                    plug: charger?.warning == true ? nil : charger?.state,
                    plugAt: charger?.observedAt.flatMap(ISOTimestamp.parse) ?? charger?.measurementDate,
                    notificationReference: reference)
    }
}

extension MobileDashboardSnapshot {
    public func reading(_ subject: GoalSubject, now: Date = Date(), demo: Bool = false) -> GoalReading? {
        let sample = demo || isSimulatedServer
        switch subject {
        case .car: return .car(carPlan, now: now, demo: sample)
        case .home: return .home(status, batteryPlan, zone: carPlan.timeZone, now: now, demo: sample)
        }
    }
}

extension APIClient {
    public func goalReading(_ subject: GoalSubject, now: Date = Date()) async throws -> GoalReading? {
        let status = try await fetchStatus()
        let demo = status.devMode != "live"
        switch subject {
        case .car: return .car(try await fetchCarPlan(), now: now, demo: demo)
        case .home:
            let plan = try await fetchBatteryPlan()
            return .home(status, plan, zone: status.homeTimeZone, now: now, demo: demo)
        }
    }
}


/// Background queries must not restore the UI, rotate tokens, refresh the dashboard
/// or overwrite shared widget state. Paired reads use the signed device identity.
@MainActor public enum GoalAccess {
    public static func client() async throws -> APIClient? {
        let session = RemoteAccessSession()
        try session.restore()
        if session.credentials != nil {
            guard let route = await session.route() else { return nil }
            return try session.client(for: route, lanToken: nil)
        }
        let credentials = KeychainCredentialStore()
        guard let address = try credentials.lastBaseURL() else { return nil }
        return APIClient(baseURL: address, token: try credentials.token(for: address))
    }
}
