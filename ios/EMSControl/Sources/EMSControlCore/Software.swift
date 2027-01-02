import Foundation

public struct SoftwareStatus: Decodable, Sendable {
    public struct Event: Decodable, Sendable {
        public let at: Int
        public let code: String
    }
    public struct Receipt: Decodable, Sendable {
        public let id: String
        public let accepted: Bool
    }
    public let managed, fresh, watching, canManage, alerts, nightly, tibber, pending: Bool
    public let version, zone: String
    public let enabled, trusted, backupOk: Bool?
    public let lastBackup, available, notes, phase, result, sequence: String?
    public let revision, observed, checked, planned, backup: Int?
    public let health: String?
    public let sample: Int?
    public let gap: [Int]?
    public let events: [Event]?
    public let receipt: Receipt?

    public var timeZone: TimeZone? { TimeZone(identifier: zone) }
    public var editable: Bool {
        managed && fresh && (health == nil || health == "healthy") && canManage && !pending && enabled == true && trusted == true
            && ["idle", "scheduled", "staged"].contains(phase ?? "")
    }

    // Reject the repeated local hour even if DatePicker selected one of its occurrences.
    public func validTime(_ date: Date, now: Date = Date()) -> Bool {
        guard let timeZone, let observed else { return false }
        let distance = Int(date.timeIntervalSince1970) - max(observed, Int(now.timeIntervalSince1970))
        guard distance > 0, distance <= 30 * 86400 else { return false }
        let early = timeZone.secondsFromGMT(for: date.addingTimeInterval(-86400))
        let late = timeZone.secondsFromGMT(for: date.addingTimeInterval(86400))
        guard early > late else { return true }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let fields: Set<Calendar.Component> = [.year, .month, .day, .hour, .minute]
        let parts = calendar.dateComponents(fields, from: date)
        return [early - late, late - early].allSatisfy {
            parts != calendar.dateComponents(fields, from: date.addingTimeInterval(Double($0)))
        }
    }
}

public struct SoftwareApproval: Encodable, Sendable {
    public enum Action: String, Encodable, Sendable { case check, schedule, reschedule, cancel, alerts }
    let action: Action
    let revision: Int
    let sequence: String
    let at: Int
    let confirmed: Bool

    public init?(_ action: Action, snapshot: SoftwareStatus, date: Date? = nil) {
        guard snapshot.fresh, snapshot.canManage, !snapshot.pending,
              let revision = snapshot.revision, let sequence = snapshot.sequence,
              action == .alerts || snapshot.editable else { return nil }
        if action == .schedule || action == .reschedule {
            guard snapshot.watching, snapshot.available != nil,
                  (action == .reschedule) == (snapshot.planned != nil),
                  date.map({ snapshot.validTime($0) }) ?? true else { return nil }
        }
        self.action = action
        self.revision = revision
        self.sequence = sequence
        self.at = date.map { Int($0.timeIntervalSince1970) } ?? 0
        self.confirmed = action != .alerts || !snapshot.alerts
    }
}
