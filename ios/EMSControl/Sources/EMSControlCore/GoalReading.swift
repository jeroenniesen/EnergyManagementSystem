import Foundation

// Shared with the companion watch target. No address, vehicle ID, credentials or plan history.
public enum GoalSubject: String, Codable, Hashable, Sendable {
    case home, car

    public var symbol: String { self == .home ? "house.fill" : "car.fill" }
    public func title(_ nl: Bool) -> String {
        self == .home ? (nl ? "Thuisaccu" : "Home battery") : (nl ? "Auto" : "Car")
    }
}

public struct GoalReading: Codable, Hashable, Sendable {
    public let subject: GoalSubject
    public let identity: String
    public let observed: Date?
    public let validUntil: Date?
    let percent: Double?
    public let deadline: Date?
    public let target: Double?
    public let tibber: Bool
    public let demo: Bool
    public let zone: String?
    var plug: String?
    var plugAt: Date?
    public var notificationReference: String?

    public func level(_ now: Date) -> Double? {
        guard let observed, let validUntil, observed <= now, now < validUntil,
              let percent, (0...100).contains(percent) else { return nil }
        return percent
    }

    public func hasGoal(_ now: Date) -> Bool {
        guard let deadline, deadline > now, let target, (0...100).contains(target) else { return false }
        return true
    }

    public func cable(_ now: Date) -> String? {
        guard let plugAt, now >= plugAt, now.timeIntervalSince(plugAt) < 90 else { return nil }
        return plug
    }

    public func nextChange(_ now: Date) -> Date? {
        [validUntil, deadline, plugAt?.addingTimeInterval(90)].compactMap { $0 }.filter { $0 > now }.min()
    }

    public func clock(_ date: Date, now: Date) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone.flatMap(TimeZone.init(identifier:)) ?? .current
        let format = DateFormatter()
        format.timeZone = calendar.timeZone
        format.dateFormat = calendar.isDate(date, inSameDayAs: now) ? "HH:mm" : "dd MMM HH:mm"
        return format.string(from: date)
    }

    public func stamp(_ now: Date, nl: Bool) -> String {
        guard let observed, observed <= now else { return nl ? "Geen meting" : "No reading" }
        let current = level(now) != nil
        let label = current ? (nl ? "Gemeten" : "Measured") : (nl ? "Laatste meting" : "Last reading")
        return label + " · " + clock(observed, now: now)
    }

    public func goalLine(_ now: Date, nl: Bool) -> String? {
        guard hasGoal(now), let target, let deadline else { return nil }
        return (nl ? "Doel " : "Goal ") + Self.pct(target) + " · " + clock(deadline, now: now)
    }

    public static func pct(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...1)).rounded(rule: .down)) + "%"
    }

    public func verdict(_ now: Date, nl: Bool) -> String {
        guard let level = level(now) else { return nl ? "Stand onbekend" : "Level unknown" }
        if hasGoal(now), let target, level >= target {
            if subject == .car { return nl ? "Laaddoel auto gehaald" : "Car charge goal reached" }
            return nl ? "Accudoel gehaald" : "Battery goal reached"
        }
        if subject == .car {
            if cable(now) == "unplugged", hasGoal(now) { return nl ? "Sluit de auto aan" : "Plug in the car" }
            if cable(now) == "charging" { return nl ? "Auto laadt" : "Car charging" }
        }
        if hasGoal(now) { return nl ? "Doel nog niet gehaald" : "Goal not reached yet" }
        return nl ? "Geen actief doel" : "No active goal"
    }

    public func summary(_ now: Date, nl: Bool) -> String {
        var parts = [subject.title(nl)]
        if let value = level(now) { parts.append(Self.pct(value)) }
        parts += [stamp(now, nl: nl), verdict(now, nl: nl)]
        if let goal = goalLine(now, nl: nl) { parts.append(goal) }
        if tibber { parts.append(nl ? "Tibber regelt het laden" : "Tibber manages charging") }
        if demo { parts.insert("Demo", at: 0) }
        return parts.joined(separator: ". ")
    }
}
