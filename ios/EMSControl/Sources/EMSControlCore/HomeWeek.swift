import Foundation

/// A household comparison requires both amounts for the same set of days.
/// Keep simulated charging costs out of the measured grid cost.
public struct HomeWeek: Sendable {
    public let count: Int
    public let grid: Double?
    public let buy, credit, wear, baseline: Double?
    public let saved: Double?
    /// Energy tax the supplier refunds. Zero for days without one.
    public let refund: Double
    public let provisional: Bool
    public let partial: Bool
    public let dates: Set<String>

    public init(_ days: [FinanceDay]) {
        let week = days.suffix(7)
        let priced = week.filter { $0.hasData && $0.gridCostEur?.isFinite == true && $0.savedEur?.isFinite == true }
        func sum(_ key: KeyPath<FinanceDay, Double?>) -> Double? {
            guard !priced.isEmpty, priced.allSatisfy({ $0[keyPath: key]?.isFinite == true }) else { return nil }
            return (priced.compactMap { $0[keyPath: key] }.reduce(0, +) * 100).rounded() / 100
        }
        dates = Set(week.map(\.day))
        count = priced.count
        grid = sum(\.gridCostEur)
        buy = sum(\.importCostEur)
        credit = sum(\.exportCreditEur)
        refund = (priced.reduce(0) { $0 + ($1.taxRefundEur ?? 0) } * 100).rounded() / 100
        wear = sum(\.batteryCostEur)
        baseline = sum(\.baselineCostEur)
        saved = sum(\.savedEur)
        provisional = priced.contains { $0.provisional == true }
        partial = priced.contains { ($0.priceCoverage ?? 1) < 1 || ($0.sampleCoverage ?? 1) < 1 }
    }

    public struct Departure: Sendable {
        public let session: CarComparison.Session
        public let time: Date
        public let target: Double
        public let confirmed: Date?
        public var onTime: Bool {
            if let status = session.departureStatus { return status == "confirmed" }
            return confirmed.map { $0 <= time } ?? false
        }
    }

    public static func calendar(_ car: CarPlanSnapshot) -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = car.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current
        return calendar
    }

    public static func dateKey(_ date: Date, calendar: Calendar) -> String {
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }

    /// The archive can be shorter for a reader. Only describe visible departures
    /// from this installation. Older servers only supply a first confirmation.
    public static func departures(_ car: CarPlanSnapshot, dates: Set<String>, now: Date) -> [Departure] {
        guard let trial = car.parallel, trial.declared,
              car.timeZone.flatMap(TimeZone.init(identifier:)) != nil else { return [] }
        let calendar = calendar(car)
        return trial.sessions.compactMap { row -> Departure? in
            guard row.matched == true, let time = ISOTimestamp.parse(row.departure), time <= now,
                  dates.contains(dateKey(time, calendar: calendar)) else { return nil }
            let first = row.reached.flatMap(ISOTimestamp.parse).flatMap { $0 <= now ? $0 : nil }
            return Departure(session: row, time: time, target: row.target, confirmed: first)
        }.sorted { $0.time > $1.time }
    }
}
