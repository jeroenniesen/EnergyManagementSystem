import Foundation

/// Homeowner review gap 6: battery cycles from history (GET /api/battery/cycles).
/// Servers before it answer 404; the app then simply shows nothing.
public struct BatteryCyclesSnapshot: Decodable, Equatable, Sendable {
    public let totalEfc: Double
    public let daysCounted: Int
    public let fullDays: Int?
    public let since: String?
    public let avgPerDay: Double?
    public let last30DaysEfc: Double  // last_30_days_efc
    public let warrantyCycles: Double
    public let warrantyUsed: Double?
    public let yearsToWarranty: Double?

}
