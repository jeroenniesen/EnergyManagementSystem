import Foundation

/// Homeowner review gap 5: saved since install + payback range (GET /api/savings/since-install).
/// Servers before it answer 404; the app then simply shows nothing.
public struct SinceInstallSnapshot: Decodable, Equatable, Sendable {
    public struct Payback: Decodable, Equatable, Sendable {
        public let status: String  // too_early | paid_back | not_saving | beyond_lifetime | estimate
        public let daysNeeded: Int?
        public let perYearEur: Double?
        public let remainingEur: Double?
        public let sharePaid: Double?
        public let earliestYear: Int?
        public let latestYear: Int?
    }

    public let savedEur: Double
    public let daysCounted: Int
    public let since: String?
    public let installDate: String?
    public let sinceInstall: Bool?
    public let purchaseEur: Double?
    /// Remote phones get no price (settings stay home), only this flag.
    public let purchaseKnown: Bool?
    public let payback: Payback?
}

/// What Tibber billed for an Insights period (GET /api/tibber/bill). Tibber's own figures:
/// cost incl. VAT without fixed fees, feed-in profit, and how many days they cover (the data
/// runs about a day behind). `available` is false when the home is not on Tibber.
public struct TibberBillSnapshot: Decodable, Equatable, Sendable {
    public let available: Bool
    public let daysInWindow: Int?
    public let daysWithData: Int?
    public let through: String?
    public let importKwh: Double?
    public let costEur: Double?
    public let exportKwh: Double?
    public let profitEur: Double?
    public let netEur: Double?
    public private(set) var comparison: BillComparison?

    public init(available: Bool, daysInWindow: Int? = nil, daysWithData: Int? = nil,
                through: String? = nil, importKwh: Double? = nil, costEur: Double? = nil,
                exportKwh: Double? = nil, profitEur: Double? = nil, netEur: Double? = nil) {
        self.available = available
        self.daysInWindow = daysInWindow
        self.daysWithData = daysWithData
        self.through = through
        self.importKwh = importKwh
        self.costEur = costEur
        self.exportKwh = exportKwh
        self.profitEur = profitEur
        self.netEur = netEur
    }

    /// Worth showing: Tibber answered and at least one day is billed.
    public var hasBilledDays: Bool {
        available && (daysWithData ?? 0) > 0 && netEur != nil && through != nil
    }
}

public struct BillComparison: Decodable, Equatable, Sendable {
    public struct Amounts: Decodable, Equatable, Sendable {
        public let importKwh, exportKwh, costEur, profitEur, netEur: Double
    }
    public let matched: Int
    public let excluded: [String: Int]
    public let differenceEur: Double?
    public let exportDays: Int?
    public let ems, tibber: Amounts?
}
