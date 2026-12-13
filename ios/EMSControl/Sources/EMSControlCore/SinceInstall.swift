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

