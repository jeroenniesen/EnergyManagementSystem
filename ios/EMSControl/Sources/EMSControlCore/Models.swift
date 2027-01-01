import Foundation

public extension JSONDecoder {
    static var ems: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .iso8601
        return decoder
    }
}

public extension JSONEncoder {
    static var ems: JSONEncoder {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.dateEncodingStrategy = .iso8601
        return encoder
    }
}

public enum WashAdvice: Equatable, Sendable {
    case startNow
    case wait(start: Date, end: Date, savingEUR: Double)
    /// Server advice only: prices are so close it hardly matters when.
    case flat
}

public struct WashAdvicePrices: Decodable, Sendable {
    private struct Slot: Decodable, Sendable {
        let start: String
        let eurPerKwh: Double?
        let origin: String?
    }

    private let slots: [Slot]?
    private let servingFixedBackup: Bool?

    /// Mirrors EMS Web's moveWindow.ts: one 1-kWh cycle across eight quarters,
    /// compared with the current quarter, using the next 24 hours of prices.
    public func advice(at now: Date) -> WashAdvice? {
        guard servingFixedBackup != true else { return nil }

        let quarter: TimeInterval = 15 * 60
        let cycleSlots = 8
        let currentQuarter = Date(timeIntervalSince1970: floor(now.timeIntervalSince1970 / quarter) * quarter)
        let horizon = now.addingTimeInterval(24 * 60 * 60)
        let prices: [(date: Date, rate: Double)] = (slots ?? []).compactMap { slot in
            guard slot.origin != "fixed_backup", let date = ISOTimestamp.parse(slot.start),
                  let rate = slot.eurPerKwh, rate.isFinite, date >= currentQuarter, date < horizon
            else { return nil }
            return (date, rate)
        }.sorted { $0.date < $1.date }

        guard prices.count >= cycleSlots, prices.first?.date == currentQuarter else { return nil }

        func average(at index: Int) -> Double? {
            let start = prices[index].date
            var sum = 0.0
            for offset in 0..<cycleSlots {
                let slot = prices[index + offset]
                guard slot.date.timeIntervalSince(start) == Double(offset) * quarter else { return nil }
                sum += slot.rate
            }
            return sum / Double(cycleSlots)
        }

        // Match the web portal: without a complete "start now" baseline there is no advice.
        // If duplicate timestamps are present, the first usable window can start at the last duplicate.
        guard let baselineIndex = (0...(prices.count - cycleSlots)).first(where: {
            prices[$0].date == currentQuarter && average(at: $0) != nil
        }), let baseline = average(at: baselineIndex) else { return nil }

        var bestIndex = baselineIndex
        var best = baseline
        for index in (baselineIndex + 1)..<(prices.count - cycleSlots + 1) {
            if let rate = average(at: index), rate < best {
                best = rate
                bestIndex = index
            }
        }

        let saving = baseline - best
        guard saving >= 0.05, bestIndex != baselineIndex else { return .startNow }

        let start = prices[bestIndex].date
        return .wait(start: start, end: start.addingTimeInterval(Double(cycleSlots) * quarter),
                     savingEUR: saving)
    }
}

/// Dashboard alignment: "Stroom nu" — the price right now plus the server's cheap / normal /
/// expensive labels (ems/price_tiers.py), decoded from the same `/api/prices` response the wash
/// advice uses. Every field is optional: an older server without tiers still yields the price,
/// just without labels, and an unknown tier string is ignored instead of failing the decode.
public struct PriceOverview: Decodable, Equatable, Sendable {
    public let personalDay: DailyAdvice?
    struct Slot: Decodable, Equatable, Sendable {
        let start: String
        let eurPerKwh: Double?
        let origin: String?
        let tier: String?
    }

    public struct Band: Decodable, Equatable, Sendable {
        public let start: String
        public let end: String
        public let tier: String
        public let minEurPerKwh: Double?
        public let maxEurPerKwh: Double?
    }

    let servingFixedBackup: Bool?
    let slots: [Slot]?
    public let bands: [Band]?

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        servingFixedBackup = try? container.decodeIfPresent(Bool.self, forKey: .servingFixedBackup)
        slots = try? container.decodeIfPresent([Slot].self, forKey: .slots)
        bands = try? container.decodeIfPresent([Band].self, forKey: .bands)
        personalDay = try? container.decodeIfPresent(DailyAdvice.self, forKey: .personalDay)
    }

    private enum CodingKeys: String, CodingKey {
        case servingFixedBackup, slots, bands, personalDay
    }

    /// The price status at `now`, computed on the device so it flips with each quarter-hour
    /// without waiting for the next fetch. `nil` when no price slot covers `now`.
    public func status(at now: Date) -> PriceNowStatus? {
        let quarter: TimeInterval = 15 * 60
        guard let slot = (slots ?? []).first(where: { slot in
            guard let start = ISOTimestamp.parse(slot.start) else { return false }
            return start <= now && now < start.addingTimeInterval(quarter)
        }), let price = slot.eurPerKwh, price.isFinite else { return nil }

        let fixed = servingFixedBackup == true || slot.origin == "fixed_backup"
        if fixed {
            return PriceNowStatus(eurPerKwh: price, tier: nil, fixedBackup: true, cheap: nil, expensive: nil)
        }
        typealias ParsedBand = (start: Date, end: Date, tier: PriceNowStatus.Tier, min: Double?)
        let parsed: [ParsedBand] = (bands ?? []).compactMap { band -> ParsedBand? in
            guard let start = ISOTimestamp.parse(band.start), let end = ISOTimestamp.parse(band.end),
                  let tier = PriceNowStatus.Tier(rawValue: band.tier) else { return nil }
            return (start, end, tier, band.minEurPerKwh)
        }.sorted { $0.start < $1.start }
        let current = parsed.first { $0.start <= now && now < $0.end }

        func window(_ tier: PriceNowStatus.Tier) -> PriceNowStatus.Window? {
            if let current, current.tier == tier {
                return PriceNowStatus.Window(start: current.start, end: current.end,
                                             minEurPerKwh: current.min, isNow: true)
            }
            guard let next = parsed.first(where: { $0.start > now && $0.tier == tier }) else { return nil }
            return PriceNowStatus.Window(start: next.start, end: next.end, minEurPerKwh: next.min, isNow: false)
        }

        return PriceNowStatus(
            eurPerKwh: price,
            tier: slot.tier.flatMap(PriceNowStatus.Tier.init(rawValue:)),
            fixedBackup: false,
            cheap: window(.cheap),
            expensive: window(.expensive)
        )
    }
}

public struct PriceBandWindow: Equatable, Identifiable, Sendable {
    public let start: Date
    public let end: Date
    public let tier: PriceNowStatus.Tier
    public var id: Date { start }
}

public extension PriceOverview {
    /// Cheap and expensive bands overlapping `range`, clipped to it — for the day chart.
    func bandWindows(in range: ClosedRange<Date>) -> [PriceBandWindow] {
        guard servingFixedBackup != true else { return [] }
        return (bands ?? []).compactMap { band in
            guard let tier = PriceNowStatus.Tier(rawValue: band.tier), tier != .normal,
                  let start = ISOTimestamp.parse(band.start), let end = ISOTimestamp.parse(band.end),
                  end > range.lowerBound, start < range.upperBound else { return nil }
            return PriceBandWindow(start: max(start, range.lowerBound), end: min(end, range.upperBound), tier: tier)
        }
    }
}

public struct PriceNowStatus: Equatable, Sendable {
    public enum Tier: String, Sendable {
        case cheap, normal, expensive
    }

    public struct Window: Equatable, Sendable {
        public let start: Date
        public let end: Date
        public let minEurPerKwh: Double?
        /// True when `now` falls inside this window ("cheap until 06:00").
        public let isNow: Bool
    }

    public let eurPerKwh: Double
    public let tier: Tier?
    public let fixedBackup: Bool
    public let cheap: Window?
    public let expensive: Window?
}

/// "Vandaag verbruikt" (dashboard alignment): today's house use split by source, from
/// `/api/energy-distribution` (a rollup of recorded history, no device reads). All optional.
public struct UsageToday: Decodable, Equatable, Sendable {
    public let hasData: Bool?
    public let homeKwh: Double?
    public let carKwh: Double?
    public let solarToHome: Double?
    public let batteryToHome: Double?
    public let gridToHome: Double?

    public init(hasData: Bool?, homeKwh: Double?, carKwh: Double?, solarToHome: Double?,
                batteryToHome: Double?, gridToHome: Double?) {
        self.hasData = hasData
        self.homeKwh = homeKwh
        self.carKwh = carKwh
        self.solarToHome = solarToHome
        self.batteryToHome = batteryToHome
        self.gridToHome = gridToHome
    }

    public struct Part: Equatable, Sendable {
        public enum Source: String, Sendable { case battery, solar, grid }
        public let source: Source
        public let kwh: Double
        public let share: Double
    }

    /// Battery / solar / grid parts with their share of the total, or `nil` while there is
    /// nothing worth showing yet (no data, or under 0.05 kWh).
    public var parts: [Part]? {
        guard hasData != false else { return nil }
        let clean = { (value: Double?) -> Double in
            guard let value, value.isFinite, value > 0 else { return 0 }
            return value
        }
        let values: [(Part.Source, Double)] = [
            (.battery, clean(batteryToHome)), (.solar, clean(solarToHome)), (.grid, clean(gridToHome)),
        ]
        let sum = values.reduce(0) { $0 + $1.1 }
        guard sum > 0, totalKwh >= 0.05 else { return nil }
        return values.map { Part(source: $0.0, kwh: $0.1, share: $0.1 / sum) }
    }

    public var totalKwh: Double {
        if let homeKwh, homeKwh.isFinite, homeKwh > 0 { return homeKwh }
        return [batteryToHome, solarToHome, gridToHome].compactMap { $0 }.filter { $0 > 0 }.reduce(0, +)
    }
}

public struct ApplianceTipResponse: Decodable, Sendable {
    public let advice: ApplianceTip?
    /// Set only by servers that serve the shared 24 h dashboard advice (`?horizon=24h`). An older
    /// server ignores the query and answers without it: then the app keeps its own estimate.
    public let horizonHours: Int?
}

public struct ApplianceTip: Decodable, Equatable, Sendable {
    public let start: String
    public let end: String
    public let savingEur: Double
    public let assumedKwh: Double
    public let usesSolar: Bool
    public let timeZone: String?
    /// "now" / "shift" / "flat" on the 24 h dashboard advice; absent on the push-style advice.
    public let kind: String?
    /// The quiet hours the 24 h advice respected ("22:00-07:00"); empty or absent when none are set.
    public let quietHours: String?

    public var respectsQuietHours: Bool {
        !(quietHours ?? "").trimmingCharacters(in: .whitespaces).isEmpty
    }

    /// The card's advice at `now`: a window that has started reads as "now", one that has ended
    /// is no advice. Saving is against an average moment in the next 24 hours.
    public func washAdvice(at now: Date) -> WashAdvice? {
        if kind == "flat" { return .flat }
        guard let start = ISOTimestamp.parse(start), let end = ISOTimestamp.parse(end), end > now else {
            return nil
        }
        if kind == "shift", start > now {
            return .wait(start: start, end: end, savingEUR: savingEur)
        }
        return .startNow
    }
}

public enum SectionState: String, Codable, Equatable, Sendable {
    case ok
    case stale
    case degraded
    case unavailable
}

public struct FlexibleSection: Codable, Equatable, Sendable {
    public let state: SectionState?
    public let message: String?
    public let updatedAt: Date?
    public let values: [String: JSONValue]

    public init(state: SectionState? = nil, message: String? = nil, updatedAt: Date? = nil, values: [String: JSONValue] = [:]) {
        self.state = state
        self.message = message
        self.updatedAt = updatedAt
        self.values = values
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: DynamicCodingKey.self)
        var values: [String: JSONValue] = [:]
        for key in container.allKeys {
            values[key.stringValue] = try container.decode(JSONValue.self, forKey: key)
        }
        self.values = values
        self.state = values["state"]?.string.flatMap(SectionState.init(rawValue:))
        self.message = values["message"]?.string
        if let raw = values["updated_at"]?.string ?? values["updatedAt"]?.string {
            self.updatedAt = ISO8601DateFormatter().date(from: raw)
        } else {
            self.updatedAt = nil
        }
    }
}

public struct DashboardSnapshot: Codable, Equatable, Sendable {
    public let apiVersion: Int
    public let generatedAt: Date
    public let serverTime: Date
    public let serverName: String
    public let cacheTTLSeconds: Int
    public let degradedSections: [String]
    public let readiness: FlexibleSection
    public let status: FlexibleSection
    public let freshness: FlexibleSection
    public let strategy: FlexibleSection
    public let decision: FlexibleSection
    public let alerts: FlexibleSection
    public let battery: FlexibleSection
    public let chargeNeed: FlexibleSection
    public let savings: FlexibleSection
    public let energyStory: FlexibleSection
    public let aiValidation: FlexibleSection?

    public var isDemo: Bool { serverName.lowercased().contains("demo") }

    /// Label-only: EMS `dev_mode=mock` (simulator meters). Must NOT drive session switching /
    /// forgetServer / setDemo fixtures — Klaar-als #5 is a visible badge only (#79 review).
    public var isSimulatedServer: Bool {
        status.values["dev_mode"]?.string == "mock"
    }

    enum CodingKeys: String, CodingKey {
        case apiVersion
        case generatedAt
        case serverTime
        case serverName
        case cacheTtlSeconds
        case degradedSections
        case readiness
        case status
        case freshness
        case strategy
        case decision
        case alerts
        case battery
        case chargeNeed
        case savings
        case energyStory
        case aiValidation
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        apiVersion = try container.decode(Int.self, forKey: .apiVersion)
        generatedAt = try container.decode(Date.self, forKey: .generatedAt)
        serverTime = try container.decode(Date.self, forKey: .serverTime)
        serverName = try container.decode(String.self, forKey: .serverName)
        cacheTTLSeconds = try container.decode(Int.self, forKey: .cacheTtlSeconds)
        degradedSections = try container.decode([String].self, forKey: .degradedSections)
        readiness = try container.decode(FlexibleSection.self, forKey: .readiness)
        status = try container.decode(FlexibleSection.self, forKey: .status)
        freshness = try container.decode(FlexibleSection.self, forKey: .freshness)
        strategy = try container.decode(FlexibleSection.self, forKey: .strategy)
        decision = try container.decode(FlexibleSection.self, forKey: .decision)
        alerts = try container.decode(FlexibleSection.self, forKey: .alerts)
        battery = try container.decode(FlexibleSection.self, forKey: .battery)
        chargeNeed = try container.decode(FlexibleSection.self, forKey: .chargeNeed)
        savings = try container.decode(FlexibleSection.self, forKey: .savings)
        energyStory = try container.decode(FlexibleSection.self, forKey: .energyStory)
        aiValidation = try container.decodeIfPresent(FlexibleSection.self, forKey: .aiValidation)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(apiVersion, forKey: .apiVersion)
        try container.encode(generatedAt, forKey: .generatedAt)
        try container.encode(serverTime, forKey: .serverTime)
        try container.encode(serverName, forKey: .serverName)
        try container.encode(cacheTTLSeconds, forKey: .cacheTtlSeconds)
        try container.encode(degradedSections, forKey: .degradedSections)
        try container.encode(readiness, forKey: .readiness)
        try container.encode(status, forKey: .status)
        try container.encode(freshness, forKey: .freshness)
        try container.encode(strategy, forKey: .strategy)
        try container.encode(decision, forKey: .decision)
        try container.encode(alerts, forKey: .alerts)
        try container.encode(battery, forKey: .battery)
        try container.encode(chargeNeed, forKey: .chargeNeed)
        try container.encode(savings, forKey: .savings)
        try container.encode(energyStory, forKey: .energyStory)
        try container.encodeIfPresent(aiValidation, forKey: .aiValidation)
    }
}

public struct StrategySnapshot: Codable, Equatable, Sendable {
    public let mode: String
    public let active: String
    public let summary: String
    public let reason: String
    public let auto: Bool
    public let nightlyFull: Bool?
    public let gridTopup: Bool
    public let maxTopupPrice: Double?

    public static let empty = StrategySnapshot(
        mode: "",
        active: "",
        summary: "",
        reason: "",
        auto: false,
        gridTopup: false,
        maxTopupPrice: nil
    )

    public init(
        mode: String,
        active: String,
        summary: String,
        reason: String,
        auto: Bool,
        gridTopup: Bool,
        nightlyFull: Bool? = nil,
        maxTopupPrice: Double?
    ) {
        self.mode = mode
        self.active = active
        self.summary = summary
        self.reason = reason
        self.auto = auto
        self.nightlyFull = nightlyFull
        self.gridTopup = gridTopup
        self.maxTopupPrice = maxTopupPrice
    }
}

public struct MobileDashboardSnapshot: Codable, Equatable, Sendable {
    public let generatedAt: Date
    public let serverName: String
    public let cacheTTLSeconds: Int
    public let status: StatusSnapshot
    public let freshness: FreshnessSnapshot
    public let decision: DecisionSnapshot
    public let alerts: AlertsSnapshot
    public let battery: BatterySnapshot
    public let chargeNeed: ChargeNeedSnapshot
    public let savings: SavingsSnapshot
    public let energyStory: EnergyStorySnapshot
    public var batteryPlan: BatteryPlanSnapshot = .empty
    public let report: ReportSnapshot
    public let finance: FinanceSnapshot
    public let strategy: StrategySnapshot?
    public var carPlan: CarPlanSnapshot = .empty
    /// End of saldering (1 Jan 2027). Additive `/api/dashboard.export_change`; nil on older servers.
    public var exportChange: ExportChangeSnapshot? = nil
    public var appearance: HouseAppearance? = nil
    public var firstWeekDay: Int? = nil

    public var isDemo: Bool { serverName.lowercased().contains("demo") }

    /// Label-only: EMS `dev_mode=mock`. Does not swap Chat/Insights/Car/Notifications to demo
    /// fixtures or change Forget→Connect (#79 review / Klaar-als #5).
    public var isSimulatedServer: Bool { status.devMode == "mock" }

    public var degradedSections: [String] {
        var sections: [String] = []
        if alerts.dataQuality != "complete" { sections.append("data quality") }
        if battery.aggregate == nil && battery.towers.isEmpty { sections.append("battery details") }
        return sections
    }

    public init(
        generatedAt: Date,
        serverName: String,
        cacheTTLSeconds: Int,
        status: StatusSnapshot,
        freshness: FreshnessSnapshot,
        decision: DecisionSnapshot,
        alerts: AlertsSnapshot,
        battery: BatterySnapshot,
        chargeNeed: ChargeNeedSnapshot,
        savings: SavingsSnapshot,
        energyStory: EnergyStorySnapshot,
        batteryPlan: BatteryPlanSnapshot = .empty,
        report: ReportSnapshot,
        finance: FinanceSnapshot,
        strategy: StrategySnapshot? = nil,
        carPlan: CarPlanSnapshot = .empty,
        exportChange: ExportChangeSnapshot? = nil,
        appearance: HouseAppearance? = nil, firstWeekDay: Int? = nil
    ) {
        self.exportChange = exportChange
        self.appearance = appearance
        self.firstWeekDay = firstWeekDay
        self.generatedAt = generatedAt
        self.serverName = serverName
        self.cacheTTLSeconds = cacheTTLSeconds
        self.status = status
        self.freshness = freshness
        self.decision = decision
        self.alerts = alerts
        self.battery = battery
        self.chargeNeed = chargeNeed
        self.savings = savings
        self.energyStory = energyStory
        self.batteryPlan = batteryPlan
        self.report = report
        self.finance = finance
        self.strategy = strategy
        self.carPlan = carPlan
    }

    public init(legacy snapshot: DashboardSnapshot) {
        self.init(
            generatedAt: snapshot.generatedAt,
            serverName: snapshot.serverName,
            cacheTTLSeconds: snapshot.cacheTTLSeconds,
            status: StatusSnapshot(section: snapshot.status),
            freshness: FreshnessSnapshot(values: snapshot.freshness.values.compactMapValues(\.string)),
            decision: DecisionSnapshot(section: snapshot.decision),
            alerts: AlertsSnapshot(section: snapshot.alerts),
            battery: BatterySnapshot(section: snapshot.battery),
            chargeNeed: ChargeNeedSnapshot(section: snapshot.chargeNeed),
            savings: SavingsSnapshot(todayEur: snapshot.savings.values["today_eur"]?.number),
            energyStory: EnergyStorySnapshot(section: snapshot.energyStory),
            report: .empty,
            finance: .empty,
            strategy: nil
        )
    }

    // `.convertFromSnakeCase` lower-cases every word after the first and capitalizes only its first
    // letter (e.g. "cache_ttl_seconds" -> "cacheTtlSeconds"), so it never lands on the fully
    // capitalized acronym spelling `cacheTTLSeconds` used below. Every other property in this file
    // follows the per-word-capitalize convention, so only this one case needs a manual mapping —
    // without it, decoding this struct directly (as the demo fixture does) throws `keyNotFound`.
    enum CodingKeys: String, CodingKey {
        case generatedAt
        case serverName
        case cacheTTLSeconds = "cacheTtlSeconds"
        case status
        case freshness
        case decision
        case alerts
        case battery
        case chargeNeed
        case savings
        case energyStory
        case batteryPlan
        case report
        case finance
        case strategy
        case carPlan
        case exportChange, appearance, firstWeekDay
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            generatedAt: try container.decode(Date.self, forKey: .generatedAt),
            serverName: try container.decode(String.self, forKey: .serverName),
            cacheTTLSeconds: try container.decode(Int.self, forKey: .cacheTTLSeconds),
            status: try container.decode(StatusSnapshot.self, forKey: .status),
            freshness: try container.decodeIfPresent(FreshnessSnapshot.self, forKey: .freshness) ?? .empty,
            decision: try container.decodeIfPresent(DecisionSnapshot.self, forKey: .decision) ?? .empty,
            alerts: try container.decodeIfPresent(AlertsSnapshot.self, forKey: .alerts) ?? .empty,
            battery: try container.decodeIfPresent(BatterySnapshot.self, forKey: .battery) ?? .empty,
            chargeNeed: try container.decodeIfPresent(ChargeNeedSnapshot.self, forKey: .chargeNeed) ?? .empty,
            savings: try container.decodeIfPresent(SavingsSnapshot.self, forKey: .savings) ?? .empty,
            energyStory: try container.decodeIfPresent(EnergyStorySnapshot.self, forKey: .energyStory) ?? .empty,
            batteryPlan: try container.decodeIfPresent(BatteryPlanSnapshot.self, forKey: .batteryPlan) ?? .empty,
            report: try container.decodeIfPresent(ReportSnapshot.self, forKey: .report) ?? .empty,
            finance: try container.decodeIfPresent(FinanceSnapshot.self, forKey: .finance) ?? .empty,
            strategy: try container.decodeIfPresent(StrategySnapshot.self, forKey: .strategy),
            carPlan: try container.decodeIfPresent(CarPlanSnapshot.self, forKey: .carPlan) ?? .empty,
            exportChange: try? container.decodeIfPresent(ExportChangeSnapshot.self, forKey: .exportChange),
            appearance: try? container.decodeIfPresent(HouseAppearance.self, forKey: .appearance),
            firstWeekDay: try? container.decodeIfPresent(Int.self, forKey: .firstWeekDay)
        )
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(generatedAt, forKey: .generatedAt)
        try container.encode(serverName, forKey: .serverName)
        try container.encode(cacheTTLSeconds, forKey: .cacheTTLSeconds)
        try container.encode(status, forKey: .status)
        try container.encode(freshness, forKey: .freshness)
        try container.encode(decision, forKey: .decision)
        try container.encode(alerts, forKey: .alerts)
        try container.encode(battery, forKey: .battery)
        try container.encode(chargeNeed, forKey: .chargeNeed)
        try container.encode(savings, forKey: .savings)
        try container.encode(energyStory, forKey: .energyStory)
        try container.encode(batteryPlan, forKey: .batteryPlan)
        try container.encode(report, forKey: .report)
        try container.encode(finance, forKey: .finance)
        try container.encodeIfPresent(strategy, forKey: .strategy)
        try container.encode(carPlan, forKey: .carPlan)
        try container.encodeIfPresent(appearance, forKey: .appearance)
        try container.encodeIfPresent(firstWeekDay, forKey: .firstWeekDay)
        try container.encodeIfPresent(exportChange, forKey: .exportChange)
    }
}

/// `/api/dashboard.export_change` (ems/saldering.py): what the end of saldering on 1 Jan 2027
/// means for this household. Every field is optional so a future server can drop one safely.
public struct ExportChangeSnapshot: Codable, Equatable, Sendable {
    public enum Phase: String, Codable, Sendable { case upcoming, switched, ended }

    public let date: String?
    public let daysLeft: Int?
    public let phase: Phase?
    public let willSwitch: Bool?
    public let showOnHome: Bool?
    public let exportModel: String?
    public let energyTaxEurPerKwh: Double?
    public let exportFeeEurPerKwh: Double?
    public let batteryTaxRefund: Bool?
    public let switchedAt: String?

    public init(date: String? = "2027-01-01", daysLeft: Int?, phase: Phase?, willSwitch: Bool?,
                showOnHome: Bool?, exportModel: String? = nil, energyTaxEurPerKwh: Double? = nil,
                exportFeeEurPerKwh: Double? = nil, batteryTaxRefund: Bool? = nil,
                switchedAt: String? = nil) {
        self.date = date
        self.daysLeft = daysLeft
        self.phase = phase
        self.willSwitch = willSwitch
        self.showOnHome = showOnHome
        self.exportModel = exportModel
        self.energyTaxEurPerKwh = energyTaxEurPerKwh
        self.exportFeeEurPerKwh = exportFeeEurPerKwh
        self.batteryTaxRefund = batteryTaxRefund
        self.switchedAt = switchedAt
    }

    /// Show the Home card only for a phase this app knows and when the server says so.
    public var isVisibleOnHome: Bool { phase != nil && showOnHome == true }
}

public struct StatusSnapshot: Codable, Equatable, Sendable {
    public var homeTimeZone: String?
    public var socObservedAt: String?
    public var socValidUntil: String?
    public enum WritingState {
        case watching, starting, live
    }

    public let dryRun: Bool
    public let devMode: String
    public let dryRunCause: String?
    public let dryRunReason: String?
    public let liveWriting: Bool?
    public let liveWritingState: String?
    public let pricesKind: String?
    public let socPct: Double?
    public let gridPowerW: Double?
    public let solarPowerW: Double?
    public let batteryPowerW: Double?
    public let houseLoadW: Double?
    public let nonEvLoadW: Double?
    public let batteryReachable: Bool?

    public init(
        dryRun: Bool,
        devMode: String,
        socPct: Double?,
        gridPowerW: Double?,
        solarPowerW: Double?,
        batteryPowerW: Double?,
        houseLoadW: Double?,
        nonEvLoadW: Double?,
        batteryReachable: Bool? = nil,
        dryRunCause: String? = nil,
        dryRunReason: String? = nil,
        liveWriting: Bool? = nil,
        liveWritingState: String? = nil,
        pricesKind: String? = nil
    ) {
        self.dryRun = dryRun
        self.devMode = devMode
        self.socPct = socPct
        self.gridPowerW = gridPowerW
        self.solarPowerW = solarPowerW
        self.batteryPowerW = batteryPowerW
        self.houseLoadW = houseLoadW
        self.nonEvLoadW = nonEvLoadW
        self.batteryReachable = batteryReachable
        self.dryRunCause = dryRunCause
        self.dryRunReason = dryRunReason
        self.liveWriting = liveWriting
        self.liveWritingState = liveWritingState
        self.pricesKind = pricesKind
    }

    public var writingState: WritingState {
        guard !dryRun, devMode == "live" else { return .watching }
        if liveWritingState == "starting", liveWriting == false { return .starting }
        if liveWritingState == "yes", liveWriting == true, dryRunCause == nil { return .live }
        return .watching
    }

    init(section: FlexibleSection) {
        self.init(
            dryRun: section.values["dry_run"]?.bool ?? false,
            devMode: section.values["dev_mode"]?.string ?? "unknown",
            socPct: section.values["soc_pct"]?.number,
            gridPowerW: section.values["grid_power_w"]?.number,
            solarPowerW: section.values["solar_power_w"]?.number,
            batteryPowerW: section.values["battery_power_w"]?.number,
            houseLoadW: section.values["house_load_w"]?.number,
            nonEvLoadW: section.values["non_ev_load_w"]?.number,
            batteryReachable: section.values["battery_reachable"]?.bool,
            dryRunCause: section.values["dry_run_cause"]?.string,
            dryRunReason: section.values["dry_run_reason"]?.string,
            liveWriting: section.values["live_writing"]?.bool,
            liveWritingState: section.values["live_writing_state"]?.string,
            pricesKind: section.values["prices_kind"]?.string
        )
    }
}

public struct FreshnessSnapshot: Codable, Equatable, Sendable {
    public let values: [String: String]
    public static let empty = FreshnessSnapshot(values: [:])

    public init(values: [String: String]) {
        self.values = values
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: DynamicCodingKey.self)
        var values: [String: String] = [:]
        for key in container.allKeys {
            values[key.stringValue] = try container.decode(String.self, forKey: key)
        }
        self.values = values
    }
}

public struct ValidationFinding: Codable, Equatable, Sendable {
    public let severity: String
    public let code: String
    public let message: String
}

public struct PlanValidation: Codable, Equatable, Sendable {
    public let status: String
    public let ok: Bool
    public let findings: [ValidationFinding]
}

public struct DecisionSnapshot: Codable, Equatable, Sendable {
    public let intent: String?
    public let desiredMode: String?
    public let applied: Bool
    public let outcome: String?
    public let reason: String?
    public let planReason: String?
    public let planReasonExplained: String?
    public let overrideActive: Bool
    public let carCharging: Bool?
    public let targetSoc: Double?
    public let homeState: HomeState?
    public let planValidation: PlanValidation?
    public let explanationSource: String?

    public static let empty = DecisionSnapshot(
        intent: nil,
        desiredMode: nil,
        applied: false,
        outcome: nil,
        reason: nil,
        planReason: nil,
        planReasonExplained: nil,
        overrideActive: false,
        carCharging: nil,
        targetSoc: nil,
        homeState: nil,
        planValidation: nil,
        explanationSource: nil
    )

    public init(
        intent: String?,
        desiredMode: String?,
        applied: Bool,
        outcome: String?,
        reason: String?,
        planReason: String?,
        planReasonExplained: String?,
        overrideActive: Bool,
        carCharging: Bool?,
        targetSoc: Double?,
        homeState: HomeState?,
        planValidation: PlanValidation? = nil,
        explanationSource: String? = nil
    ) {
        self.intent = intent
        self.desiredMode = desiredMode
        self.applied = applied
        self.outcome = outcome
        self.reason = reason
        self.planReason = planReason
        self.planReasonExplained = planReasonExplained
        self.overrideActive = overrideActive
        self.carCharging = carCharging
        self.targetSoc = targetSoc
        self.homeState = homeState
        self.planValidation = planValidation
        self.explanationSource = explanationSource
    }

    init(section: FlexibleSection) {
        self.init(
            intent: section.values["intent"]?.string,
            desiredMode: section.values["desired_mode"]?.string,
            applied: section.values["applied"]?.bool ?? false,
            outcome: section.values["outcome"]?.string,
            reason: section.values["reason"]?.string,
            planReason: section.values["plan_reason"]?.string,
            planReasonExplained: section.values["plan_reason_explained"]?.string,
            overrideActive: section.values["override_active"]?.bool ?? false,
            carCharging: section.values["car_charging"]?.bool,
            targetSoc: section.values["target_soc"]?.number,
            homeState: nil,
            planValidation: nil,
            explanationSource: nil
        )
    }
}

public struct HomeState: Codable, Equatable, Sendable {
    public let headline: String
    public let tone: String
    public let simulated: Bool
}

public struct AlertsSnapshot: Codable, Equatable, Sendable {
    public let dataQuality: String?
    public let alerts: [DashboardAlert]
    public static let empty = AlertsSnapshot(dataQuality: nil, alerts: [])

    public init(dataQuality: String?, alerts: [DashboardAlert]) {
        self.dataQuality = dataQuality
        self.alerts = alerts
    }

    init(section: FlexibleSection) {
        self.init(dataQuality: section.values["data_quality"]?.string, alerts: [])
    }
}

public struct DashboardAlert: Codable, Equatable, Identifiable, Sendable {
    public let key: String
    public let severity: String
    public let message: String
    /// B-37 / B-09 structured sub-lines from `/api/alerts` (optional for older backends).
    public let safe: String?
    public let action: String?
    public let emsDoing: String?
    public var id: String { key }

    public init(
        key: String,
        severity: String,
        message: String,
        safe: String? = nil,
        action: String? = nil,
        emsDoing: String? = nil
    ) {
        self.key = key
        self.severity = severity
        self.message = message
        self.safe = safe
        self.action = action
        self.emsDoing = emsDoing
    }
}

public struct BatterySnapshot: Codable, Equatable, Sendable {
    public let currentMode: String?
    public let capabilities: BatteryCapabilities?
    public let towers: [BatteryTower]
    public let aggregate: BatteryAggregate?
    public static let empty = BatterySnapshot(currentMode: nil, capabilities: nil, towers: [], aggregate: nil)

    public init(
        currentMode: String?,
        capabilities: BatteryCapabilities?,
        towers: [BatteryTower],
        aggregate: BatteryAggregate?
    ) {
        self.currentMode = currentMode
        self.capabilities = capabilities
        self.towers = towers
        self.aggregate = aggregate
    }

    init(section: FlexibleSection) {
        let aggregateValues = section.values["aggregate"]?.object
        self.init(
            currentMode: section.values["current_mode"]?.string ?? section.values["state"]?.string,
            capabilities: nil,
            towers: [],
            aggregate: aggregateValues.map {
                BatteryAggregate(
                    socPct: $0["soc_pct"]?.number,
                    powerW: $0["power_w"]?.number,
                    capacityKwh: $0["capacity_kwh"]?.number,
                    onlineTowers: $0["online_towers"]?.number.map(Int.init),
                    totalTowers: $0["total_towers"]?.number.map(Int.init)
                )
            }
        )
    }
}

public struct BatteryCapabilities: Codable, Equatable, Sendable {
    public let services: [String]
    public let energyModeOptions: [String]
    public let hasStandby: Bool
    public let hasGridChargeSwitch: Bool
    public let p1Paired: Bool
    public let maxChargeW: Double?
    public let maxDischargeW: Double?
}

public struct BatteryTower: Codable, Equatable, Identifiable, Sendable {
    public let ip: String
    public let role: String?
    public let socPct: Double?
    public let powerW: Double?
    public let capacityKwh: Double?
    public let online: Bool
    public let mode: String?
    public var id: String { ip }
}

public struct BatteryAggregate: Codable, Equatable, Sendable {
    public let socPct: Double?
    public let powerW: Double?
    public let capacityKwh: Double?
    public let onlineTowers: Int?
    public let totalTowers: Int?
}

public struct ChargeNeedSnapshot: Codable, Equatable, Sendable {
    public let usableKwh: Double?
    public let currentSocPct: Double?
    public let currentKwh: Double?
    public let reserveKwh: Double?
    public let targetKwh: Double?
    public let targetSocPct: Double?
    public let deficitKwh: Double?
    public let onTrack: Bool?
    public let reason: String?

    public static let empty = ChargeNeedSnapshot(
        usableKwh: nil,
        currentSocPct: nil,
        currentKwh: nil,
        reserveKwh: nil,
        targetKwh: nil,
        targetSocPct: nil,
        deficitKwh: nil,
        onTrack: nil,
        reason: nil
    )

    public init(
        usableKwh: Double?,
        currentSocPct: Double?,
        currentKwh: Double?,
        reserveKwh: Double?,
        targetKwh: Double?,
        targetSocPct: Double?,
        deficitKwh: Double?,
        onTrack: Bool?,
        reason: String?
    ) {
        self.usableKwh = usableKwh
        self.currentSocPct = currentSocPct
        self.currentKwh = currentKwh
        self.reserveKwh = reserveKwh
        self.targetKwh = targetKwh
        self.targetSocPct = targetSocPct
        self.deficitKwh = deficitKwh
        self.onTrack = onTrack
        self.reason = reason
    }

    init(section: FlexibleSection) {
        usableKwh = section.values["usable_kwh"]?.number
        currentSocPct = section.values["current_soc_pct"]?.number
        currentKwh = section.values["current_kwh"]?.number
        reserveKwh = section.values["reserve_kwh"]?.number
        targetKwh = section.values["target_kwh"]?.number
        targetSocPct = section.values["target_soc_pct"]?.number
        deficitKwh = section.values["deficit_kwh"]?.number
        onTrack = section.values["on_track"]?.bool
        reason = section.values["reason"]?.string
    }
}

public struct SavingsSnapshot: Codable, Equatable, Sendable {
    public let todayEur: Double?
    public static let empty = SavingsSnapshot(todayEur: nil)
}

public struct EnergyStorySnapshot: Codable, Equatable, Sendable {
    public let window: String?
    public let now: String?
    public let currentSocPct: Double?
    public let reserveSocPct: Double?
    public let targetSocPct: Double?
    public let targetKwh: Double?
    public let targetDeadline: String?
    public let currentPriceEurPerKwh: Double?
    public let headline: String?
    public let trustMarkers: [String]?
    public let totals: EnergyStoryTotals?
    public let slots: [StorySlot]
    public let recent: [StorySlot]
    public let recentHours: Double?
    public let onTrack: StoryOnTrack?
    public let recentReview: StoryRecentReview?

    public static let empty = EnergyStorySnapshot(
        window: nil,
        now: nil,
        currentSocPct: nil,
        reserveSocPct: nil,
        targetSocPct: nil,
        targetKwh: nil,
        targetDeadline: nil,
        currentPriceEurPerKwh: nil,
        headline: nil,
        trustMarkers: nil,
        totals: nil,
        slots: [],
        recent: [],
        recentHours: nil,
        onTrack: nil,
        recentReview: nil
    )

    public init(
        window: String?,
        now: String?,
        currentSocPct: Double?,
        reserveSocPct: Double?,
        targetSocPct: Double?,
        targetKwh: Double?,
        targetDeadline: String?,
        currentPriceEurPerKwh: Double?,
        headline: String?,
        trustMarkers: [String]?,
        totals: EnergyStoryTotals?,
        slots: [StorySlot],
        recent: [StorySlot],
        recentHours: Double?,
        onTrack: StoryOnTrack?,
        recentReview: StoryRecentReview?
    ) {
        self.window = window
        self.now = now
        self.currentSocPct = currentSocPct
        self.reserveSocPct = reserveSocPct
        self.targetSocPct = targetSocPct
        self.targetKwh = targetKwh
        self.targetDeadline = targetDeadline
        self.currentPriceEurPerKwh = currentPriceEurPerKwh
        self.headline = headline
        self.trustMarkers = trustMarkers
        self.totals = totals
        self.slots = slots
        self.recent = recent
        self.recentHours = recentHours
        self.onTrack = onTrack
        self.recentReview = recentReview
    }

    init(section: FlexibleSection) {
        window = section.values["window"]?.string
        now = section.values["now"]?.string
        currentSocPct = section.values["current_soc_pct"]?.number
        reserveSocPct = section.values["reserve_soc_pct"]?.number
        targetSocPct = section.values["target_soc_pct"]?.number
        targetKwh = section.values["target_kwh"]?.number
        targetDeadline = section.values["target_deadline"]?.string
        currentPriceEurPerKwh = section.values["current_price_eur_per_kwh"]?.number
        headline = section.values["headline"]?.string
        trustMarkers = section.values["trust_markers"]?.array?.compactMap(\.string)
        totals = nil
        slots = []
        recent = []
        recentHours = section.values["recent_hours"]?.number
        onTrack = nil
        recentReview = nil
    }
}

public struct StorySlot: Codable, Equatable, Identifiable, Sendable {
    public let start: String
    public let socPct: Double?
    public let gridW: Double
    public let solarW: Double
    public let batteryW: Double
    public let loadW: Double
    public let eurPerKwh: Double?
    public let action: String

    public var id: String { "\(start)-\(action)" }
}

public struct EnergyStoryTotals: Codable, Equatable, Sendable {
    public let importKwh: Double?
    public let exportKwh: Double?
    public let solarKwh: Double?
    public let chargeKwh: Double?
    public let gridChargeKwh: Double?
    public let solarChargeKwh: Double?
    public let dischargeKwh: Double?
    public let loadKwh: Double?
    public let gridCostEur: Double?
    public let selfSufficiencyPct: Double?
    public let socStartPct: Double?
    public let socEndPct: Double?
    public let socMinPct: Double?
    public let socMaxPct: Double?
}

public struct StoryOnTrack: Codable, Equatable, Sendable {
    public let status: String?
    public let actualSocPct: Double?
    public let targetSocPct: Double?
    public let deficitKwh: Double?
    public let message: String?
}

public struct MatchedSolar: Codable, Equatable, Sendable {
    public let samples: Int
    public let actualKwh: Double
    public let forecastKwh: Double
}

public struct StoryRecentReview: Codable, Equatable, Sendable {
    public var matchedSolar: MatchedSolar? = nil
    public let hours: Double?
    public let solarActualKwh: Double?
    public let solarForecastKwh: Double?
    public let solarPctOfForecast: Double?
    public let batteryChargedKwh: Double?
    public let batteryDischargedKwh: Double?
    public let message: String?
}

/// `enough_until` on `/api/battery-plan`: `kind` is refill, reserve or horizon.
public struct EnoughUntil: Codable, Equatable, Sendable {
    public let at: String
    public let kind: String

    public init(at: String, kind: String) {
        self.at = at
        self.kind = kind
    }
}

public struct BatteryPlanSnapshot: Codable, Equatable, Sendable {
    public let status: String
    public let summary: String
    public let currentAction: String
    public let currentReason: String
    public let windowStart: String
    public let windowEnd: String
    public let currentSocPct: Double?
    public let reserveSocPct: Double
    public let targetSocPct: Double?
    public let targetDeadline: String?
    public let plannedGridTopupKwh: Double?
    public let deviation: BatteryPlanDeviation
    public let warnings: [String]
    public let graph: BatteryPlanGraph
    /// B-74 / #84: structured decision reason from `/api/battery-plan` (same object as web).
    public let reason: DecisionReasonSnapshot?
    /// Dashboard redesign phase 2: when the plan next refills the battery or reaches the reserve
    /// (the ring's "enough until"). Absent on older servers.
    public let enoughUntil: EnoughUntil?

    public init(
        status: String,
        summary: String,
        currentAction: String,
        currentReason: String,
        windowStart: String,
        windowEnd: String,
        currentSocPct: Double?,
        reserveSocPct: Double,
        targetSocPct: Double?,
        targetDeadline: String?,
        plannedGridTopupKwh: Double? = nil,
        deviation: BatteryPlanDeviation,
        warnings: [String],
        graph: BatteryPlanGraph,
        reason: DecisionReasonSnapshot? = nil,
        enoughUntil: EnoughUntil? = nil
    ) {
        self.status = status
        self.summary = summary
        self.currentAction = currentAction
        self.currentReason = currentReason
        self.windowStart = windowStart
        self.windowEnd = windowEnd
        self.currentSocPct = currentSocPct
        self.reserveSocPct = reserveSocPct
        self.targetSocPct = targetSocPct
        self.targetDeadline = targetDeadline
        self.plannedGridTopupKwh = plannedGridTopupKwh
        self.deviation = deviation
        self.warnings = warnings
        self.graph = graph
        self.reason = reason
        self.enoughUntil = enoughUntil
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decode(String.self, forKey: .status)
        summary = try c.decode(String.self, forKey: .summary)
        currentAction = try c.decode(String.self, forKey: .currentAction)
        currentReason = try c.decode(String.self, forKey: .currentReason)
        windowStart = try c.decode(String.self, forKey: .windowStart)
        windowEnd = try c.decode(String.self, forKey: .windowEnd)
        currentSocPct = try c.decodeIfPresent(Double.self, forKey: .currentSocPct)
        reserveSocPct = try c.decode(Double.self, forKey: .reserveSocPct)
        targetSocPct = try c.decodeIfPresent(Double.self, forKey: .targetSocPct)
        targetDeadline = try c.decodeIfPresent(String.self, forKey: .targetDeadline)
        plannedGridTopupKwh = try c.decodeIfPresent(Double.self, forKey: .plannedGridTopupKwh)
        deviation = try c.decode(BatteryPlanDeviation.self, forKey: .deviation)
        warnings = try c.decodeIfPresent([String].self, forKey: .warnings) ?? []
        graph = try c.decodeIfPresent(BatteryPlanGraph.self, forKey: .graph) ?? .empty
        // Missing `reason` (older server) → nil; never fail the whole plan decode.
        reason = try c.decodeIfPresent(DecisionReasonSnapshot.self, forKey: .reason)
        // Additive field: an unknown kind or a malformed value never fails the plan decode.
        enoughUntil = try? c.decodeIfPresent(EnoughUntil.self, forKey: .enoughUntil)
    }

    public static let empty = BatteryPlanSnapshot(
        status: "paused_safely",
        summary: "No battery plan yet.",
        currentAction: "paused",
        currentReason: "Connect to an EMS server to see the live plan.",
        windowStart: "",
        windowEnd: "",
        currentSocPct: nil,
        reserveSocPct: 10,
        targetSocPct: nil,
        targetDeadline: nil,
        plannedGridTopupKwh: nil,
        deviation: BatteryPlanDeviation(status: "missing", message: "No data yet."),
        warnings: [],
        graph: BatteryPlanGraph.empty,
        reason: nil
    )

    public static let demoScenarios: [BatteryPlanSnapshot] = [
        BatteryPlanSnapshot(
            status: "on_track",
            summary: "Battery is on plan for the evening peak.",
            currentAction: "self_consumption",
            currentReason: "Solar covers the house now; EMS saves the battery for the pricey evening hours.",
            windowStart: "2026-07-05T12:00:00+02:00",
            windowEnd: "2026-07-06T12:00:00+02:00",
            currentSocPct: 63,
            reserveSocPct: 10,
            targetSocPct: 88,
            targetDeadline: "2026-07-05T22:00:00+02:00",
            plannedGridTopupKwh: 0,
            deviation: BatteryPlanDeviation(
                status: "ok",
                message: "On track — projected to reach the 88% night target.",
                actualSocPct: 63,
                targetSocPct: 88
            ),
            warnings: [],
            graph: .demoOnTrack,
            reason: DecisionReasonSnapshot(
                chosenWindow: DecisionChosenWindow(
                    start: "2026-07-05T18:00:00+02:00",
                    end: "2026-07-05T22:00:00+02:00",
                    intent: "discharge_for_load",
                    label: "expensive self-consumption window",
                    eurPerKwhMin: 0.32,
                    eurPerKwhMax: 0.45
                ),
                rejectedAlternative: DecisionRejectedAlternative(
                    intent: "grid_charge_to_target",
                    reason: "grid charge — not selected for this horizon"
                ),
                expectedBenefit: DecisionExpectedBenefit(
                    eur: 0.42,
                    summary: "Estimated net benefit ≈ €0.42."
                ),
                risk: DecisionRisk(
                    marginEurPerKwh: 0.02,
                    summary: "Risk margin €0.020/kWh applied to break-even."
                ),
                safetyConstraint: DecisionSafetyConstraint(action: "proceed"),
                gates: DecisionGateOutcomes(),
                summary: "Solar covers the house now; EMS saves the battery for the pricey evening hours."
            )
        ),
        BatteryPlanSnapshot(
            status: "behind_target",
            summary: "Battery is behind the night target.",
            currentAction: "grid_charge",
            currentReason: "EMS should use the cheapest grid window before sunset to recover the shortfall.",
            windowStart: "2026-07-05T12:00:00+02:00",
            windowEnd: "2026-07-06T12:00:00+02:00",
            currentSocPct: 51,
            reserveSocPct: 10,
            targetSocPct: 88,
            targetDeadline: "2026-07-05T22:00:00+02:00",
            plannedGridTopupKwh: 5.0,
            deviation: BatteryPlanDeviation(
                status: "behind_forecast",
                message: "Behind the 88% target — a grid top-up is planned before sunset.",
                actualSocPct: 51,
                targetSocPct: 88
            ),
            warnings: ["Behind the 88% target; expect a grid top-up in the cheapest window."],
            graph: .demoBehindTarget,
            reason: .demoCharge
        ),
        BatteryPlanSnapshot(
            status: "paused_safely",
            summary: "Battery automation is paused safely.",
            currentAction: "paused",
            currentReason: "EMS is missing fresh inputs, so it keeps the battery above reserve instead of changing modes.",
            windowStart: "2026-07-05T12:00:00+02:00",
            windowEnd: "2026-07-06T12:00:00+02:00",
            currentSocPct: 58,
            reserveSocPct: 10,
            targetSocPct: nil,
            targetDeadline: nil,
            plannedGridTopupKwh: nil,
            deviation: BatteryPlanDeviation(
                status: "missing",
                message: "Plan confidence is unavailable until fresh data returns.",
                actualSocPct: 58
            ),
            warnings: ["Live price or battery data is stale; EMS is holding safe mode."],
            graph: .demoPausedSafely,
            reason: DecisionReasonSnapshot(
                expectedBenefit: DecisionExpectedBenefit(
                    eur: nil,
                    summary: "No plan to estimate yet."
                ),
                risk: DecisionRisk(
                    marginEurPerKwh: nil,
                    summary: "No plan risk margin yet."
                ),
                safetyConstraint: DecisionSafetyConstraint(
                    code: "stale_inputs",
                    message: "Critical inputs are stale.",
                    action: "paused"
                ),
                gates: DecisionGateOutcomes(
                    validatorCode: "stale_inputs",
                    failsafe: true
                ),
                summary: "EMS is missing fresh inputs, so it keeps the battery above reserve instead of changing modes."
            )
        )
    ]
}

public struct BatteryPlanDeviation: Codable, Equatable, Sendable {
    public let status: String          // "ok" | "behind_forecast" | "missing"
    public let message: String
    public let actualSocPct: Double?
    public let targetSocPct: Double?

    public init(
        status: String,
        message: String,
        actualSocPct: Double? = nil,
        targetSocPct: Double? = nil
    ) {
        self.status = status
        self.message = message
        self.actualSocPct = actualSocPct
        self.targetSocPct = targetSocPct
    }
}

public struct ChargeGoal: Codable, Equatable, Sendable {
    public var reference: String?
    public let targetSocPct: Double
    public let deadline: String
    public let chargeStart: String?
    public let readyAt: String?
    public let state: String
    public let points: [BatteryPlanPoint]

    public var due: Date? { ISOTimestamp.parse(deadline) }
    public var begins: Date? { chargeStart.flatMap(ISOTimestamp.parse) }
    public var expected: Date? {
        guard state == "planned", let due, let start = begins,
              let finish = readyAt.flatMap(ISOTimestamp.parse),
              start <= finish, finish <= due else { return nil }
        return finish
    }
}

public struct ChargeOption: Codable, Equatable, Sendable, Identifiable {
    public let kind, deadline: String
    public let readyAt: String?
    public let limit, costEur, importKwh: Double
    public let forecast: [BatteryPlanPoint]
    public let moments: [GoalPriceExample.Moment]
    public var id: String { kind }
}

public struct GoalUpdate: Codable, Equatable, Sendable {
    public let options: [ChargeOption]?
    public let revision: String?
    public let chargeStart: String?
    public let state: String
    public let reason: String?
    public let readyAt: String?
    public let projectedPct: Double?
    public let socPct: Double?
    public let suggestedPct: Int?
    public let suggestedDeadline: String?
    public let powerW: Double?
    public let ts: String?
    public let deadline: String?
}

public struct GoalPriceExample: Codable, Equatable, Sendable {
    public struct Moment: Codable, Equatable, Sendable {
        public let ts: String
        public let batteryW, gridW, solarW, loadW: Double
        public var price: Double? = nil
    }
    public let moment: Moment?
    public let currentLimit, exampleLimit, importDeltaKwh, costDeltaEur: Double
    public let readyAt: String
    public let forecast: [BatteryPlanPoint]
}

public struct GoalProgress: Codable, Equatable, Sendable {
    public let estimatedCostEur, observedCostEur: Double?
    public let priceExample: GoalPriceExample?
    public let reason: String?
    public let state: String
    public let deadline: String
    public let created: String
    public let updated: String
    public let targetSocPct: Double
    public let socPct: Double?
    public let projectedPct: Double?
    public let expectedPct: Double?
    public let readyAt: String?
    public let actual: [BatteryPlanPoint]
    public let original: [BatteryPlanPoint]
    public let forecast: [BatteryPlanPoint]
    public let events: [GoalUpdate]
}

public struct NightlyForecast: Codable, Equatable, Sendable {
    public struct Window: Codable, Equatable, Sendable {
        public let start: String
        public let end: String
    }
    public let deadline: String
    public let state: String
    public let watchOnly: Bool
    public let projectedPct: Int?
    public let windows: [Window]?
    public let mode: String?
    public let targetPct: Double?
}

public struct BatteryPlanGraph: Codable, Equatable, Sendable {
    public let nightly: NightlyForecast?
    public let goalProgress: GoalProgress?
    public let chargeGoal: ChargeGoal?
    public let forecastSoc: [BatteryPlanPoint]
    public let actualSoc: [BatteryPlanPoint]
    public let reserveLine: [BatteryPlanPoint]
    public let targetLine: [BatteryPlanPoint]
    public let plannedActions: [BatteryPlanActionBlock]
    public let priceWindows: [BatteryPlanPriceWindow]
    public let solar: [BatteryPlanSolarPoint]

    public init(
        goalProgress: GoalProgress? = nil,
        forecastSoc: [BatteryPlanPoint],
        actualSoc: [BatteryPlanPoint],
        reserveLine: [BatteryPlanPoint],
        targetLine: [BatteryPlanPoint],
        plannedActions: [BatteryPlanActionBlock],
        priceWindows: [BatteryPlanPriceWindow],
        solar: [BatteryPlanSolarPoint]
    ) {
        self.nightly = nil
        self.goalProgress = goalProgress
        self.chargeGoal = nil
        self.forecastSoc = forecastSoc
        self.actualSoc = actualSoc
        self.reserveLine = reserveLine
        self.targetLine = targetLine
        self.plannedActions = plannedActions
        self.priceWindows = priceWindows
        self.solar = solar
    }

    // Tolerant decode: a partial graph (any sub-array missing from an older/degraded backend) must
    // degrade to empty arrays, NOT throw — otherwise it fails the whole MobileDashboardSnapshot
    // decode and blanks the dashboard instead of just the plan panel (finding #10).
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        // A missing or malformed optional overlay cannot hide the underlying plan.
        nightly = try? c.decode(NightlyForecast.self, forKey: .nightly)
        goalProgress = try? c.decode(GoalProgress.self, forKey: .goalProgress)
        if let goal = try? c.decode(ChargeGoal.self, forKey: .chargeGoal),
           (0...100).contains(goal.targetSocPct), goal.due != nil {
            chargeGoal = goal
        } else {
            chargeGoal = nil
        }
        forecastSoc = try c.decodeIfPresent([BatteryPlanPoint].self, forKey: .forecastSoc) ?? []
        actualSoc = try c.decodeIfPresent([BatteryPlanPoint].self, forKey: .actualSoc) ?? []
        reserveLine = try c.decodeIfPresent([BatteryPlanPoint].self, forKey: .reserveLine) ?? []
        targetLine = try c.decodeIfPresent([BatteryPlanPoint].self, forKey: .targetLine) ?? []
        plannedActions = try c.decodeIfPresent([BatteryPlanActionBlock].self,
                                               forKey: .plannedActions) ?? []
        priceWindows = try c.decodeIfPresent([BatteryPlanPriceWindow].self,
                                             forKey: .priceWindows) ?? []
        solar = try c.decodeIfPresent([BatteryPlanSolarPoint].self, forKey: .solar) ?? []
    }

    public static let empty = BatteryPlanGraph(
        forecastSoc: [],
        actualSoc: [],
        reserveLine: [],
        targetLine: [],
        plannedActions: [],
        priceWindows: [],
        solar: []
    )

    public static let demoOnTrack = BatteryPlanGraph.demo(
        forecastSoc: [58, 63, 72, 88, 76, 44, 18, 14],
        actualSoc: [57, 61, 63],
        actions: ["self_consume", "solar_charge", "grid_charge", "hold", "discharge", "discharge", "idle", "solar_charge"],
        solar: [900, 1800, 2400, 1200, 100, 0, 0, 1400]
    )

    public static let demoBehindTarget = BatteryPlanGraph.demo(
        forecastSoc: [58, 63, 72, 88, 76, 44, 18, 14],
        actualSoc: [56, 53, 51],
        actions: ["self_consume", "hold", "grid_charge", "grid_charge", "discharge", "discharge", "idle", "solar_charge"],
        solar: [700, 1300, 1800, 900, 0, 0, 0, 1200]
    )

    public static let demoPausedSafely = BatteryPlanGraph.demo(
        forecastSoc: [],
        actualSoc: [58, 58, 57],
        actions: ["hold", "hold", "hold", "idle"],
        solar: [800, 1200, 400, 0]
    )

    private static func demo(
        forecastSoc: [Double],
        actualSoc: [Double],
        actions: [String],
        solar: [Double]
    ) -> BatteryPlanGraph {
        let stamps = [
            "2026-07-05T12:00:00+02:00",
            "2026-07-05T15:00:00+02:00",
            "2026-07-05T18:00:00+02:00",
            "2026-07-05T21:00:00+02:00",
            "2026-07-06T00:00:00+02:00",
            "2026-07-06T03:00:00+02:00",
            "2026-07-06T06:00:00+02:00",
            "2026-07-06T09:00:00+02:00"
        ]
        let usedStamps = Array(stamps.prefix(max(forecastSoc.count, actualSoc.count, solar.count, actions.count + 1)))
        let reserve = usedStamps.map { BatteryPlanPoint(ts: $0, socPct: 10) }
        let target = usedStamps.map { BatteryPlanPoint(ts: $0, socPct: 88) }
        let blocks = actions.enumerated().compactMap { index, action -> BatteryPlanActionBlock? in
            guard index + 1 < usedStamps.count else { return nil }
            return BatteryPlanActionBlock(start: usedStamps[index], end: usedStamps[index + 1], action: action)
        }

        var sampleGoal: GoalProgress?
        #if DEBUG && targetEnvironment(simulator)
        if let json = ProcessInfo.processInfo.environment["EMS_UI_GOAL"] {
            sampleGoal = try? JSONDecoder.ems.decode(GoalProgress.self, from: Data(json.utf8))
        }
        #endif
        return BatteryPlanGraph(
            goalProgress: sampleGoal,
            forecastSoc: zip(usedStamps, forecastSoc).map { BatteryPlanPoint(ts: $0.0, socPct: $0.1) },
            actualSoc: zip(usedStamps, actualSoc).map { BatteryPlanPoint(ts: $0.0, socPct: $0.1) },
            reserveLine: reserve,
            targetLine: target,
            plannedActions: blocks,
            priceWindows: [
                BatteryPlanPriceWindow(
                    start: "2026-07-05T18:00:00+02:00",
                    end: "2026-07-05T21:00:00+02:00",
                    minEurPerKwh: 0.11,
                    maxEurPerKwh: 0.17
                )
            ],
            solar: zip(usedStamps, solar).map { BatteryPlanSolarPoint(ts: $0.0, forecastW: $0.1, actualW: nil) }
        )
    }
}

public struct BatteryPlanPoint: Codable, Equatable, Sendable, Identifiable {
    public let ts: String
    public let socPct: Double?

    public var id: String { ts }

    public init(ts: String, socPct: Double?) {
        self.ts = ts
        self.socPct = socPct
    }
}

public struct BatteryPlanActionBlock: Codable, Equatable, Sendable, Identifiable {
    public let start: String
    public let end: String
    public let action: String

    public var id: String { "\(start)-\(end)-\(action)" }

    public init(start: String, end: String, action: String) {
        self.start = start
        self.end = end
        self.action = action
    }
}

public struct BatteryPlanPriceWindow: Codable, Equatable, Sendable, Identifiable {
    public let start: String
    public let end: String
    public let minEurPerKwh: Double
    public let maxEurPerKwh: Double

    public var id: String { "\(start)-\(end)-\(maxEurPerKwh)" }

    public init(start: String, end: String, minEurPerKwh: Double, maxEurPerKwh: Double) {
        self.start = start
        self.end = end
        self.minEurPerKwh = minEurPerKwh
        self.maxEurPerKwh = maxEurPerKwh
    }
}

public struct BatteryPlanSolarPoint: Codable, Equatable, Sendable, Identifiable {
    public let ts: String
    public let forecastW: Double
    public let actualW: Double?

    public var id: String { ts }

    public init(ts: String, forecastW: Double, actualW: Double?) {
        self.ts = ts
        self.forecastW = forecastW
        self.actualW = actualW
    }
}

public struct ReportSnapshot: Codable, Equatable, Sendable {
    public let period: String?
    public let label: String?
    public let weekDates: [String]?
    public let partial: Bool?
    public let provisional: Bool?
    public let flows: ReportFlows
    public let scores: [ReportScore]
    public let series: [ReportSeriesBucket]
    /// Gas meter summary for the window; nil without a gas meter (or on an older server).
    public let gas: ReportGas?
    /// Insights redesign (2026-12-13): cost per consumer + expensive moments. nil for the year
    /// view and on servers that predate it — the app then hides those blocks.
    public let costs: ReportCosts?

    public static let empty = ReportSnapshot(period: nil, label: nil, partial: nil, flows: .empty, scores: [], series: [])

    public init(
        period: String?,
        label: String?,
        partial: Bool?,
        flows: ReportFlows,
        scores: [ReportScore],
        series: [ReportSeriesBucket],
        provisional: Bool? = nil,
        gas: ReportGas? = nil,
        costs: ReportCosts? = nil
    ) {
        self.period = period
        self.label = label
        self.weekDates = nil
        self.partial = partial
        self.provisional = provisional
        self.flows = flows
        self.scores = scores
        self.series = series
        self.gas = gas
        self.costs = costs
    }

    enum CodingKeys: String, CodingKey {
        case period
        case label
        case weekDates
        case partial
        case provisional
        case flows
        case scores
        case series
        case gas
        case costs
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        period = try container.decodeIfPresent(String.self, forKey: .period)
        label = try container.decodeIfPresent(String.self, forKey: .label)
        weekDates = try container.decodeIfPresent([String].self, forKey: .weekDates)
        partial = try container.decodeIfPresent(Bool.self, forKey: .partial)
        provisional = try container.decodeIfPresent(Bool.self, forKey: .provisional)
        flows = try container.decodeIfPresent(ReportFlows.self, forKey: .flows) ?? .empty
        scores = try container.decodeIfPresent([ReportScore].self, forKey: .scores) ?? []
        series = try container.decodeIfPresent([ReportSeriesBucket].self, forKey: .series) ?? []
        // Additive fields: a malformed block never breaks the whole report.
        gas = try? container.decodeIfPresent(ReportGas.self, forKey: .gas)
        costs = try? container.decodeIfPresent(ReportCosts.self, forKey: .costs)
    }
}

public struct ReportGas: Codable, Equatable, Sendable {
    public let m3: Double?
    public let kwhEq: Double?
    public let eur: Double?
    public let co2Kg: Double?

    public init(m3: Double?, kwhEq: Double? = nil, eur: Double?, co2Kg: Double? = nil) {
        self.m3 = m3
        self.kwhEq = kwhEq
        self.eur = eur
        self.co2Kg = co2Kg
    }
}

/// `/api/report` `costs` (Insights redesign): what the household's use cost.
public struct ReportCosts: Codable, Equatable, Sendable {
    public let hasPrices: Bool
    public let usedKwh: Double?
    public let usedEur: Double?
    public let eurPerKwh: Double?
    public let baseLoadW: Double?
    public let byConsumer: [ConsumerCost]
    public let expensiveMoments: [ExpensiveMoment]
    public let tips: [CostTip]

    public init(hasPrices: Bool, usedKwh: Double? = nil, usedEur: Double? = nil, eurPerKwh: Double? = nil,
                baseLoadW: Double? = nil, byConsumer: [ConsumerCost] = [],
                expensiveMoments: [ExpensiveMoment] = [], tips: [CostTip] = []) {
        self.hasPrices = hasPrices
        self.usedKwh = usedKwh
        self.usedEur = usedEur
        self.eurPerKwh = eurPerKwh
        self.baseLoadW = baseLoadW
        self.byConsumer = byConsumer
        self.expensiveMoments = expensiveMoments
        self.tips = tips
    }

    enum CodingKeys: String, CodingKey {
        case hasPrices, usedKwh, usedEur, eurPerKwh, baseLoadW, byConsumer, expensiveMoments, tips
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hasPrices = try c.decodeIfPresent(Bool.self, forKey: .hasPrices) ?? false
        usedKwh = try c.decodeIfPresent(Double.self, forKey: .usedKwh)
        usedEur = try c.decodeIfPresent(Double.self, forKey: .usedEur)
        eurPerKwh = try c.decodeIfPresent(Double.self, forKey: .eurPerKwh)
        baseLoadW = try c.decodeIfPresent(Double.self, forKey: .baseLoadW)
        byConsumer = try c.decodeIfPresent([ConsumerCost].self, forKey: .byConsumer) ?? []
        expensiveMoments = try c.decodeIfPresent([ExpensiveMoment].self, forKey: .expensiveMoments) ?? []
        tips = try c.decodeIfPresent([CostTip].self, forKey: .tips) ?? []
    }
}

public struct ConsumerCost: Codable, Equatable, Identifiable, Sendable {
    public let key: String
    public let kwh: Double
    public let eur: Double?
    public var id: String { key }

    public init(key: String, kwh: Double, eur: Double?) {
        self.key = key
        self.kwh = kwh
        self.eur = eur
    }
}

public struct ExpensiveMoment: Codable, Equatable, Identifiable, Sendable {
    public let source: String
    public let start: String
    public let end: String
    public let kwh: Double
    public let eur: Double
    public let eurPerKwh: Double
    public let altStart: String?
    public let altEur: Double
    public let altEurPerKwh: Double
    public let deltaEur: Double
    public var id: String { "\(source)-\(start)" }

    public init(source: String, start: String, end: String, kwh: Double, eur: Double, eurPerKwh: Double,
                altStart: String?, altEur: Double, altEurPerKwh: Double, deltaEur: Double) {
        self.source = source
        self.start = start
        self.end = end
        self.kwh = kwh
        self.eur = eur
        self.eurPerKwh = eurPerKwh
        self.altStart = altStart
        self.altEur = altEur
        self.altEurPerKwh = altEurPerKwh
        self.deltaEur = deltaEur
    }
}

public struct CostTip: Codable, Equatable, Identifiable, Sendable {
    public let id: String
    public let yearEur: Double?
    public let baseLoadW: Double?
    /// JSON `per_10w_year_eur`. `.convertFromSnakeCase` capitalises the digit-led "10w" part
    /// differently per Foundation version ("10w" or "10W"), so it is decoded under both spellings
    /// (and the raw snake_case key, for a plain decoder).
    public let per10wYearEur: Double?

    public init(id: String, yearEur: Double?, baseLoadW: Double? = nil, per10wYearEur: Double? = nil) {
        self.id = id
        self.yearEur = yearEur
        self.baseLoadW = baseLoadW
        self.per10wYearEur = per10wYearEur
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: DynamicCodingKey.self)
        func double(_ names: [String]) -> Double? {
            for name in names {
                if let v = try? c.decodeIfPresent(Double.self, forKey: DynamicCodingKey(stringValue: name)) {
                    return v
                }
            }
            return nil
        }
        id = try c.decode(String.self, forKey: DynamicCodingKey(stringValue: "id"))
        yearEur = double(["yearEur", "year_eur"])
        baseLoadW = double(["baseLoadW", "base_load_w"])
        per10wYearEur = double(["per10wYearEur", "per10WYearEur", "per_10w_year_eur"])
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: DynamicCodingKey.self)
        try c.encode(id, forKey: DynamicCodingKey(stringValue: "id"))
        try c.encodeIfPresent(yearEur, forKey: DynamicCodingKey(stringValue: "yearEur"))
        try c.encodeIfPresent(baseLoadW, forKey: DynamicCodingKey(stringValue: "baseLoadW"))
        try c.encodeIfPresent(per10wYearEur, forKey: DynamicCodingKey(stringValue: "per10wYearEur"))
    }
}

public struct ReportScore: Codable, Equatable, Identifiable, Sendable {
    public let key: String
    public let label: String
    public let value: Double?
    public let raw: Double?
    public let unit: String?
    public let explanation: String?
    public var id: String { key }
}

public struct ReportFlows: Codable, Equatable, Sendable {
    public let hasData: Bool
    public let partial: Bool?
    public let solarKwh: Double
    public let gridImportKwh: Double
    public let gridExportKwh: Double
    public let batteryChargeKwh: Double
    public let batteryDischargeKwh: Double
    public let homeKwh: Double
    public let carKwh: Double
    public let carGuardLeakKwh: Double
    public let selfSufficiencyPct: Double?
    public let solarSelfConsumptionPct: Double?

    public static let empty = ReportFlows(
        hasData: false,
        partial: nil,
        solarKwh: 0,
        gridImportKwh: 0,
        gridExportKwh: 0,
        batteryChargeKwh: 0,
        batteryDischargeKwh: 0,
        homeKwh: 0,
        carKwh: 0,
        carGuardLeakKwh: 0,
        selfSufficiencyPct: nil,
        solarSelfConsumptionPct: nil
    )

    public init(
        hasData: Bool,
        partial: Bool?,
        solarKwh: Double,
        gridImportKwh: Double,
        gridExportKwh: Double,
        batteryChargeKwh: Double,
        batteryDischargeKwh: Double,
        homeKwh: Double,
        carKwh: Double,
        carGuardLeakKwh: Double,
        selfSufficiencyPct: Double?,
        solarSelfConsumptionPct: Double?
    ) {
        self.hasData = hasData
        self.partial = partial
        self.solarKwh = solarKwh
        self.gridImportKwh = gridImportKwh
        self.gridExportKwh = gridExportKwh
        self.batteryChargeKwh = batteryChargeKwh
        self.batteryDischargeKwh = batteryDischargeKwh
        self.homeKwh = homeKwh
        self.carKwh = carKwh
        self.carGuardLeakKwh = carGuardLeakKwh
        self.selfSufficiencyPct = selfSufficiencyPct
        self.solarSelfConsumptionPct = solarSelfConsumptionPct
    }

    enum CodingKeys: String, CodingKey {
        case hasData
        case partial
        case solarKwh
        case gridImportKwh
        case gridExportKwh
        case batteryChargeKwh
        case batteryDischargeKwh
        case homeKwh
        case carKwh
        case carGuardLeakKwh
        case selfSufficiencyPct
        case solarSelfConsumptionPct
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        hasData = try container.decodeIfPresent(Bool.self, forKey: .hasData) ?? false
        partial = try container.decodeIfPresent(Bool.self, forKey: .partial)
        solarKwh = try container.decodeIfPresent(Double.self, forKey: .solarKwh) ?? 0
        gridImportKwh = try container.decodeIfPresent(Double.self, forKey: .gridImportKwh) ?? 0
        gridExportKwh = try container.decodeIfPresent(Double.self, forKey: .gridExportKwh) ?? 0
        batteryChargeKwh = try container.decodeIfPresent(Double.self, forKey: .batteryChargeKwh) ?? 0
        batteryDischargeKwh = try container.decodeIfPresent(Double.self, forKey: .batteryDischargeKwh) ?? 0
        homeKwh = try container.decodeIfPresent(Double.self, forKey: .homeKwh) ?? 0
        carKwh = try container.decodeIfPresent(Double.self, forKey: .carKwh) ?? 0
        carGuardLeakKwh = try container.decodeIfPresent(Double.self, forKey: .carGuardLeakKwh) ?? 0
        selfSufficiencyPct = try container.decodeIfPresent(Double.self, forKey: .selfSufficiencyPct)
        solarSelfConsumptionPct = try container.decodeIfPresent(Double.self, forKey: .solarSelfConsumptionPct)
    }
}

public struct ReportSeriesBucket: Codable, Equatable, Identifiable, Sendable {
    public let start: String
    public let gridImportKwh: Double
    public let gridExportKwh: Double
    public let houseKwh: Double
    public let carKwh: Double
    public let solarKwh: Double
    public let samples: Int

    public var id: String { start }
}

public enum InsightsPeriod: String, CaseIterable, Codable, Equatable, Sendable {
    case day
    case week
    case month
    case year

    public var title: String {
        rawValue.prefix(1).uppercased() + rawValue.dropFirst()
    }

    public func shiftedAnchor(_ anchor: String, direction: Int, calendar: Calendar = .current) -> String {
        guard let date = Self.anchorFormatter.date(from: anchor) else { return anchor }
        let component: Calendar.Component
        let amount: Int
        switch self {
        case .day:
            component = .day
            amount = direction
        case .week:
            component = .day
            amount = direction * 7
        case .month:
            component = .month
            amount = direction
        case .year:
            component = .year
            amount = direction
        }
        return calendar.date(byAdding: component, value: amount, to: date)
            .map(Self.anchorFormatter.string(from:)) ?? anchor
    }

    public static func today(calendar: Calendar = .current) -> String {
        anchorFormatter.string(from: calendar.startOfDay(for: Date()))
    }

    private static let anchorFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = .current
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }()
}

public struct SavingsOutlook: Codable, Equatable, Sendable {
    public let daysUsed: Int
    public let daysTotal: Int
    public let projectionEur: Double?
}

public struct WeekCheck: Codable, Equatable, Sendable {
    public let slots, matched, batterySamples: Int
    public let share: Int?
    public let tip: String
    public let solar, expectedSolar, home, expectedHome, batteryError: Double?
    public let solarError, homeError, priorSolarError, priorHomeError: Double?

    public static let demo = WeekCheck(slots: 630, matched: 615, batterySamples: 610, share: 68,
        tip: "solar", solar: 28.1, expectedSolar: 31, home: 33.4, expectedHome: 32.5,
        batteryError: 3.2, solarError: 115, homeError: 127, priorSolarError: 148, priorHomeError: 136)
}

public struct FinanceSnapshot: Codable, Equatable, Sendable {
    public var weekCheck: WeekCheck?
    public var outlook: SavingsOutlook? = nil
    public let period: String?
    public let label: String?
    public let partial: Bool?
    public let days: [FinanceDay]
    public let totals: FinanceTotals

    public static let empty = FinanceSnapshot(
        period: nil,
        label: nil,
        partial: nil,
        days: [],
        totals: FinanceTotals(
            gridCostEur: nil,
            batteryCostEur: nil,
            savedEur: nil,
            solarSelfUseEur: nil,
            avoidedExpensiveEur: nil,
            batteryContributionEur: nil,
            gridImportKwh: nil,
            gridExportKwh: nil,
            daysWithPrices: nil,
            daysWithData: nil,
            daysWithCoverageGap: nil,
            daysWithoutData: nil,
            baselineCostEur: nil
        )
    )
}

public struct FinanceDay: Codable, Equatable, Identifiable, Sendable {
    public var exportBasis: String?
    public var importCostEur, exportCreditEur, taxRefundEur: Double?
    public let day: String
    public let hasData: Bool
    public let priceCoverage: Double?
    public let sampleCoverage: Double?
    public let provisional: Bool?
    public let gridCostEur: Double?
    public let batteryCostEur: Double?
    public let baselineCostEur: Double?
    public let savedEur: Double?
    public let solarSelfUseEur: Double?
    public let avoidedExpensiveEur: Double?
    public let batteryContributionEur: Double?
    public let gridImportKwh: Double?
    public let gridExportKwh: Double?
    public let batteryChargeKwh: Double?
    public let batteryDischargeKwh: Double?
    public var id: String { day }
}

public struct FinanceTotals: Codable, Equatable, Sendable {
    public let gridCostEur: Double?
    public let batteryCostEur: Double?
    public let savedEur: Double?
    public let solarSelfUseEur: Double?
    public let avoidedExpensiveEur: Double?
    public let batteryContributionEur: Double?
    public let gridImportKwh: Double?
    public let gridExportKwh: Double?
    public let daysWithPrices: Int?
    public let daysWithData: Int?
    public let daysWithCoverageGap: Int?
    public let daysWithoutData: Int?
    public let baselineCostEur: Double?

    public var billBreakdown: [BillStep] {
        guard let baselineCostEur, let gridCostEur, savedEur != nil else { return [] }
        let parts: [(BillStep.Kind, Double?)] = [
            (.solar, solarSelfUseEur),
            (.shifted, avoidedExpensiveEur),
            (.other, batteryContributionEur),
        ]
        guard parts.contains(where: { $0.1 != nil }) else { return [] }
        var running = baselineCostEur
        var steps = [BillStep(kind: .baseline, start: 0, end: running, amount: running)]
        for (kind, saving) in parts {
            guard let saving, abs(saving) >= 0.005 else { continue }
            steps.append(BillStep(kind: kind, start: running, end: running - saving, amount: -saving))
            running -= saving
        }
        let cost = gridCostEur + (batteryCostEur ?? 0)
        steps.append(BillStep(kind: .cost, start: 0, end: cost, amount: cost))
        return steps
    }
}

public struct BillStep: Identifiable, Sendable {
    public enum Kind: Sendable {
        case baseline, solar, shifted, other, cost
    }

    public let kind: Kind
    public let start: Double
    public let end: Double
    public let amount: Double
    public var id: Kind { kind }
}

public struct OpportunitiesSnapshot: Decodable, Sendable {
    public let windowDays: Int
    public let items: [SavingsOpportunity]
    public let note: String?
}

public struct SavingsOpportunity: Decodable, Identifiable, Sendable {
    public let id: String
    public let kind: String
    public let deltaEur: Double?
    public let daysUsed: Int?
    public let annualEur: Double?
    public let confidence: String?
    public let tradeOff: String?
}

// MARK: - Car charging (advisory)

// GET /api/car/plan is progressive: `enabled:false` (feature off), `needs_anchor` (no SoC set),
// `needs_schedule` (nothing enabled in the weekly schedule), else the full plan. Every field beyond
// `enabled` is optional so all four shapes decode without throwing; `.empty` is the fan-out fallback.
public struct CarNextTrip: Codable, Equatable, Sendable {
    public var revision: Int?
    public let readyBy: String
    public let minPct: Int

    public init(readyBy: String, minPct: Int) {
        self.readyBy = readyBy
        self.minPct = minPct
    }
}

/// Meter values are deliberately separate from the driver's estimated battery level.
public struct ChargerReading: Codable, Equatable, Sendable {
    public var currentsMa: [Int]?
    public struct Session: Codable, Equatable, Sendable {
        public let end: String
        public let peblarWh: Int?
        public let chargerWh: Int?
        public var measuredWh: Int? { chargerWh ?? peblarWh }
        public let homewizardWh: Int?
        public let partial: Bool?
    }
    public let state: String
    public let observedAt: String?
    public let powerW: Int?
    public let sessionWh: Int?
    public let homeLimit: String?
    public let limitMa: Int?
    public let capacityW: Int?
    public let warning: Bool?
    public let recent: [Session]

    public let label: String?
    public let ageS: Double?
    var receivedAt: Date?

    public var measurementDate: Date? {
        if let ageS, ageS >= 0, let receivedAt {
            return receivedAt.addingTimeInterval(-ageS)
        }
        return observedAt.flatMap(ISOTimestamp.parse)
    }

    public func fresh(at time: Date) -> Bool {
        guard let stamp = measurementDate,
              ["charging", "connected", "unplugged"].contains(state) else { return false }
        let age = time.timeIntervalSince(stamp)
        return age >= -5 && age < 90
    }
}

/// Shared by the dashboard and the next trip. Cable state must never be inferred from watts.
public enum DepartureReadiness: String, Sendable {
    case waiting, enough, plug, check, short, incomplete, planned

    public static func evaluate(status: String, current: Double?, target: Double,
                                hasCharger: Bool, signal: String?) -> Self {
        guard let current else { return .waiting }
        if status == "met" { return .enough }
        if hasCharger && current < target {
            if signal == "unplugged" { return .plug }
            if signal != "connected" && signal != "charging" { return .check }
        }
        if status == "shortfall" { return .short }
        return status == "planned" ? .planned : .incomplete
    }
}

public struct CarJourney: Codable, Equatable, Sendable {
    public let personal, earlierSupported: Bool?
    public let assumedW: Double?
    public let simulation: Bool?
    public let version: String?
    public let efficiency: Double?
    public struct Forecast: Decodable, Sendable {
        public let version: String
        public let option: Option
    }
    public struct Window: Codable, Equatable, Sendable, Identifiable {
        public var id: String { start }
        public let start, end, source: String
        public let pvW, houseW, batteryW, solarKwh, gridKwh: Double?
        public let phases: Int?
        public let powerW, endPct: Double
        public let costEur: Double?
    }

    public struct Option: Codable, Equatable, Sendable {
        public let status, readyBy: String
        public let finishAt, latestStart: String?
        public let endPct, targetPct, solarKwh, gridKwh: Double
        public let costEur: Double?
        public let windows: [Window]
    }

    public let recommended, immediate: Option
    public let limited, pricesComplete, homeComplete, solarComplete, batteryMaySupplyCar: Bool?
}

public struct CarComparison: Codable, Equatable, Sendable {
    public var diagnosis: String?
    public struct Quarter: Codable, Equatable, Sendable, Identifiable {
        public var homeNetKwh: Double?
        public var measuredPricedKwh, plannedPricedKwh: Double?
        public let start, end: String
        public let buy, sell, measuredKwh, plannedKwh, measuredEur, plannedEur: Double
        public var id: String { start }
    }
    public struct Rolling: Codable, Equatable, Sendable {
        public let count: Int
        public let measured, initial, revised: Int?
        public let excluded: [String: Int]?
    }
    public struct Candidate: Codable, Equatable, Sendable {
        public let count, cheaper, dearer: Int
        public let measured, initial, trial, solarWh, measuredSolarWh: Int?
        public let excluded: [String: Int]
    }
    public struct Evaluation: Codable, Equatable, Sendable {
        public var candidate: Candidate?
        public var rolling: Rolling?
        public let confirmed, below, unknown, compared, cheaper, dearer: Int
        public let measuredCents, plannedCents: Int?
        public let excluded: [String: Int]
    }
    public struct Profile: Codable, Equatable, Sendable {
        public var evaluation: Evaluation?
        public var scopeKnown: Bool?
        public let days, minimum, reviewMinimum, departures, comparable, samples, sessions: Int
        public let wallKwh, packKwh: Double?
        public let sessionKwh: Double
        public let efficiencyPct, activeW, lowW, highW: Double?
        public let learned, review: Bool
    }
    public struct Capture: Codable, Equatable, Sendable {
        public let code: String
        public let summary, guide: InstallationCheck.Copy
    }
    public var exportAvailable: Bool?
    public struct Learning: Codable, Equatable, Sendable {
        public let setup, last: Capture?
        public let missed: Int
        public let nightly: Bool

        private enum CodingKeys: String, CodingKey { case setup, last, missed, nightly }
        public init(from decoder: Decoder) throws {
            let fields = try? decoder.container(keyedBy: CodingKeys.self)
            setup = try? fields?.decode(Capture.self, forKey: .setup)
            last = try? fields?.decode(Capture.self, forKey: .last)
            missed = (try? fields?.decode(Int.self, forKey: .missed)) ?? 0
            nightly = (try? fields?.decode(Bool.self, forKey: .nightly)) ?? false
        }
    }
    public var learning: Learning?
    public var capture: Capture?
    public let profile: Profile?
    public func history(days: Int) -> [Session] {
        guard days > 0, profile != nil else { return sessions }
        return sessions.filter { row in
            guard let age = row.ageDays, row.matched == true else { return false }
            return (0..<days).contains(age)
        }
    }
    public struct Span: Codable, Equatable, Sendable {
        public let start, end: String
        public let solar: Bool
    }
    public struct Scenario: Codable, Equatable, Sendable {
        public let sunPct: Int
        public let complete: Bool
        public let costEur: Double?
        public let solarKwh, gridKwh, generationKwh, homeKwh, batteryKwh: Double
        public let windows: [Span]
    }
    public struct Active: Codable, Equatable, Sendable {
        public let start, departure: String
        public let reached: String?
        public let soc, target: Double
        public let restored: Bool
        public let scenarios: [Scenario]
    }
    public struct Receipt: Codable, Equatable, Sendable {
        public let state: String
        public let fee, cost, jouloWh, transactions: Int?
    }
    public let active: Active?
    public struct Session: Codable, Equatable, Sendable, Identifiable {
        public var id: String { departure }
        public let departure: String
        public let target: Double
        public let reason: String?
        public let ageDays: Int?
        public let matched: Bool?
        public struct Assumptions: Codable, Equatable, Sendable {
            public let personal: Bool
            public let assumedW, efficiency: Double
        }
        public let assumptions: Assumptions?
        public let activeW, startPct: Double?
        public let efficiencyPct: Double?
        public var chargeEstimate, chargeActual: Double?
        public let measuredEur, plannedEur, measuredKwh, plannedKwh: Double?
        public let measuredSolar, plannedSolar: Double?
        public let measuredStart, plannedStart: String?
        public let start, reached, levelAt: String?
        public var departureStatus: String?
        public let levelPct, chargerKwh: Double?
        public let measuredWindows, plannedWindows: [Span]?
        public var quarters: [Quarter]?
        public let restored: Bool?
        public let receipt: Receipt?
        public var comparable: Bool { reason == nil && measuredEur != nil && plannedEur != nil }
    }
    public let needsReadOnly: Bool?
    public let declared, tracking, balancing, meter, reader: Bool
    public let source: String
    public let fuse: String?
    public let sessions: [Session]
}

/// Money in cents. Nil is unknown, including unmatched meter windows.
public struct ChargingCosts: Codable, Equatable, Sendable {
    public struct Session: Codable, Equatable, Sendable {
        public let end, state: String
        public let chargerWh, homewizardWh, jouloWh, fee, cost: Int?
        public var net: Int? {
            guard let fee, let cost else { return nil }
            let difference = cost.subtractingReportingOverflow(fee)
            return difference.overflow ? nil : difference.partialValue
        }
    }

    public struct Month: Codable, Equatable, Sendable {
        public let month: String
        public let localOnly: Bool?
        public let wh, cost, fee, net: Int?
        public let sessions: [Session]
    }

    public struct Position: Codable, Equatable, Sendable {
        public let paid, payable, reserved: Int
    }

    public let status, access: String
    public let asOf: String?
    public let year: Int?
    public let months: [Month]
    public let position: Position?
}

public struct InstallationCheck: Codable, Equatable, Sendable {
    public struct Copy: Codable, Equatable, Sendable {
        public let nl, en: String
    }
    public struct Fact: Codable, Equatable, Sendable {
        public let label, value: Copy
    }
    public struct Item: Codable, Equatable, Sendable, Identifiable {
        public let id, status: String
        public let title, summary, guide: Copy
        public let facts: [Fact]
    }
    public let checkedAt, connection, target: String
    public let validFor: Double
    public let night, declared: Bool
    public var circuitUnconfirmed: Bool?
    public let vehicle, heading, hint: Copy
    public let session: Item?
    public let departure: Copy?
    public let items: [Item]
    public let metrics: [Fact]
    public var receivedAt: Date?

    public func isCurrent(at date: Date) -> Bool {
        guard let origin = receivedAt ?? ISOTimestamp.parse(checkedAt) else { return false }
        let age = date.timeIntervalSince(origin)
        return age >= 0 && age < validFor
    }
}

public struct VehicleLinkError: Error, Decodable, Sendable {
    public let detail: String
}

public struct TibberVehicleStatus: Codable, Equatable, Sendable {
    public struct Choice: Codable, Equatable, Sendable {
        public let key, name: String
    }
    public let status, revision, name, checkedAt, reportedAt: String?
    public let linked, managed, fresh: Bool?
    public let pct, estimatedPct: Double?
    public let flow, url, relayCallback, check, resumeFlow, resumeError: String?
    public let relay, waiting: Bool?
    public let cars: [Choice]?
    public struct Inventory: Codable, Equatable, Sendable {
        public struct Field: Codable, Equatable, Sendable {
            public let group, field, shape: String
            public let unit: String?
        }
        public let fields: [Field]
        public let contact: String
        public let other, otherDates: Int
        public let missing: [String]
        public let resolutions: [String]?
        public let retentionDays: Int?
    }
    public let diagnostics: Inventory?
}

// A malformed or newer field report must never block pairing or the battery reading.
private extension KeyedDecodingContainer {
    func decodeIfPresent(_ type: TibberVehicleStatus.Inventory.Type, forKey key: Key) throws -> TibberVehicleStatus.Inventory? {
        try? decode(type, forKey: key)
    }
}

public struct CarPlanSnapshot: Codable, Equatable, Sendable {
    public var focus: String?
    public struct SkipToday: Codable, Equatable, Sendable {
        public let active: Bool
    }
    public var skipToday: SkipToday?
    public var departureState: DepartureReadiness? {
        guard enabled, pausedForAway != true, skipToday?.active != true else { return nil }
        guard needsAnchor != true, soc?.stale == false, let current = soc?.socPct else { return .waiting }
        guard let plan = journey?.recommended else { return nil }
        let signal = charger.flatMap { $0.fresh(at: Date()) && $0.warning != true ? $0.state : nil }
        return .evaluate(status: plan.status, current: current, target: plan.targetPct,
                         hasCharger: charger != nil, signal: signal)
    }
    public var tibberVehicle: TibberVehicleStatus?
    public var installationCheck: InstallationCheck?
    public var chargingCosts: ChargingCosts?
    public var parallel: CarComparison?
    public var journey: CarJourney?
    public var chargingPhases: Int?
    public var minimumKw: Double?
    public var vehicleIssue: String?
    public var charger: ChargerReading?
    public var timeZone: String?
    public var tripRevision: Int?
    public let enabled: Bool
    public let needsAnchor: Bool?
    public let needsSchedule: Bool?
    public let soc: CarSoc?
    public let plan: CarPlanBody?
    public let effectiveKw: Double?
    public let car: CarInfo?
    public let carMeterConfigured: Bool?

    public let nextTrip: CarNextTrip?
    public let provisionalPrices: Bool?
    public let nextTripSupported: Bool?
    public let canOperate: Bool?
    /// Vacation mode: no charging advice while away (servers before it: absent).
    public let pausedForAway: Bool?

    public static let empty = CarPlanSnapshot(
        enabled: false,
        needsAnchor: nil,
        needsSchedule: nil,
        soc: nil,
        plan: nil,
        effectiveKw: nil,
        car: nil,
        carMeterConfigured: nil
    )

    public init(
        enabled: Bool,
        needsAnchor: Bool?,
        needsSchedule: Bool?,
        soc: CarSoc?,
        plan: CarPlanBody?,
        effectiveKw: Double?,
        car: CarInfo?,
        carMeterConfigured: Bool?,
        nextTrip: CarNextTrip? = nil,
        provisionalPrices: Bool? = nil,
        nextTripSupported: Bool? = nil,
        canOperate: Bool? = nil,
        pausedForAway: Bool? = nil
    ) {
        self.enabled = enabled
        self.needsAnchor = needsAnchor
        self.needsSchedule = needsSchedule
        self.soc = soc
        self.plan = plan
        self.effectiveKw = effectiveKw
        self.car = car
        self.carMeterConfigured = carMeterConfigured
        self.nextTrip = nextTrip
        self.provisionalPrices = provisionalPrices
        self.nextTripSupported = nextTripSupported
        self.canOperate = canOperate
        self.pausedForAway = pausedForAway
    }
}

public struct CarSoc: Codable, Equatable, Sendable {
    public var estimated: Bool?
    public var isEstimate: Bool {
        source == "manual" || (estimated ?? (source == nil && sourceLabel == nil))
    }
    public var source: String?
    public let sourceLabel: String?
    public let socPct: Double?
    public let anchorPct: Double?
    public let anchorTs: String?
    public let addedKwh: Double?
    public let sessionsSinceAnchor: Int?
    public let ageHours: Double?
    public let stale: Bool?
}

public struct CarPlanBody: Codable, Equatable, Sendable {
    public let soc: Double?
    public let deadlines: [CarDeadline]
    public let windows: [CarWindow]
    public let advice: String?
    public let negativePriceHint: String?
    public let totalEstCostEur: Double?
    public let totalPlannedKwh: Double?

    enum CodingKeys: String, CodingKey {
        case soc
        case deadlines
        case windows
        case advice
        case negativePriceHint
        case totalEstCostEur
        case totalPlannedKwh
    }

    // Tolerant decode: a degraded/older backend that omits `deadlines`/`windows` degrades to empty
    // arrays instead of throwing (mirrors BatteryPlanGraph, finding #10).
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        soc = try c.decodeIfPresent(Double.self, forKey: .soc)
        deadlines = try c.decodeIfPresent([CarDeadline].self, forKey: .deadlines) ?? []
        windows = try c.decodeIfPresent([CarWindow].self, forKey: .windows) ?? []
        advice = try c.decodeIfPresent(String.self, forKey: .advice)
        negativePriceHint = try c.decodeIfPresent(String.self, forKey: .negativePriceHint)
        totalEstCostEur = try c.decodeIfPresent(Double.self, forKey: .totalEstCostEur)
        totalPlannedKwh = try c.decodeIfPresent(Double.self, forKey: .totalPlannedKwh)
    }
}

extension CarPlanBody {
    /// Ignore expired or malformed intervals and later trips when advising on this departure.
    public func nextWindow(at now: Date, before departure: Date) -> DateInterval? {
        windows.compactMap { window -> DateInterval? in
            guard let start = window.start.flatMap(ISOTimestamp.parse),
                  let end = window.end.flatMap(ISOTimestamp.parse),
                  end > start, end > now, start < departure, departure > now else { return nil }
            return DateInterval(start: start, end: end)
        }.min { $0.start < $1.start }
    }
}

public struct CarDeadline: Codable, Equatable, Identifiable, Sendable {
    public var expectedPct: Double?
    public var costEur: Double?
    public var solarOverlapPct: Int?
    public let readyBy: String?
    public let minPct: Double?
    public let requiredKwh: Double?
    public let plannedKwh: Double?
    public let pendingKwh: Double?
    public let shortfallKwh: Double?
    public let alreadyMet: Bool?
    public let feasible: Bool?

    public var id: String { readyBy ?? "\(minPct ?? 0)" }
}

public struct CarWindow: Codable, Equatable, Identifiable, Sendable {
    public let start: String?
    public let end: String?
    public let acKwh: Double?
    public let batteryKwh: Double?
    public let estCostEur: Double?
    public let solarSharePct: Double?
    public let reason: String?

    public var id: String { "\(start ?? "")-\(end ?? "")" }
}

public struct CarInfo: Codable, Equatable, Sendable {
    public let id: String?
    public let brand: String?
    public let model: String?
    public let batteryNetKwh: Double?
    public let maxAcKw: Double?
    public let years: String?
}

public struct FAQItem: Codable, Equatable, Identifiable, Sendable {
    public let key: String
    public let question: String
    public let answer: String
    public var questionNl: String?
    public var answerNl: String?
    public var id: String { key }

    public init(key: String, question: String, answer: String) {
        self.key = key
        self.question = question
        self.answer = answer
    }
}

public struct FAQResponse: Codable, Equatable, Sendable {
    public let aiOn: Bool
    public let items: [FAQItem]

    public init(aiOn: Bool, items: [FAQItem]) {
        self.aiOn = aiOn
        self.items = items
    }
}

public struct ChatRequest: Codable, Equatable, Sendable {
    public let question: String

    public init(question: String) {
        self.question = question
    }
}

public struct ChatResponse: Codable, Equatable, Sendable {
    public let answer: String
    public let source: String

    public init(answer: String, source: String) {
        self.answer = answer
        self.source = source
    }
}

public struct ExplainerStatus: Codable, Equatable, Sendable {
    public let mode: String
    public let active: Bool
    public let language: String

    public init(mode: String, active: Bool, language: String) {
        self.mode = mode
        self.active = active
        self.language = language
    }
}

/// The current principal as reported by `/api/auth` and `/api/auth/login`.
public struct AuthUser: Codable, Equatable, Sendable {
    public let username: String
    public let role: String

    public init(username: String, role: String) {
        self.username = username
        self.role = role
    }
}

public struct AuthStatus: Codable, Equatable, Sendable {
    public let required: Bool
    public let authenticated: Bool
    /// Set by the identity-auth server (`GET /api/auth`) when zero users exist: the operator must
    /// create the first admin in the web UI before the app can log in. Absent on legacy servers.
    public let onboardingNeeded: Bool?
    /// The server still has a shared token configured that onboarding must prove control of.
    public let sharedTokenRequired: Bool?
    /// The authenticated principal, when the presented token is valid.
    public let user: AuthUser?

    public init(
        required: Bool,
        authenticated: Bool,
        onboardingNeeded: Bool? = nil,
        sharedTokenRequired: Bool? = nil,
        user: AuthUser? = nil
    ) {
        self.required = required
        self.authenticated = authenticated
        self.onboardingNeeded = onboardingNeeded
        self.sharedTokenRequired = sharedTokenRequired
        self.user = user
    }
}

/// `POST /api/auth/login` → `{token, user:{username, role}}`. The raw `token` is a SESSION bearer;
/// the interactive app rides it, the widget must NOT (it gets a dedicated access token — see
/// `WidgetTokenName` / `DashboardStore.login`).
public struct LoginResponse: Codable, Equatable, Sendable {
    public let token: String
    public let user: AuthUser

    public init(token: String, user: AuthUser) {
        self.token = token
        self.user = user
    }
}

/// `POST /api/auth/tokens {name, replace:true}` → `{token, name}`. The `token` is a long-lived
/// `access` bearer minted for (and shown only once to) the caller. Deliberately has no `id` — the
/// contract is replace-by-name, so the client never needs to track ids.
public struct TokenProvisionResponse: Codable, Equatable, Sendable {
    public let token: String
    public let name: String

    public init(token: String, name: String) {
        self.token = token
        self.name = name
    }
}

public struct HealthStatus: Codable, Equatable, Sendable {
    public let status: String

    public init(status: String) {
        self.status = status
    }
}

public struct PlannedActivity: Codable, Equatable, Sendable, Identifiable {
    public let start: String
    public let end: String
    public let action: String
    public var id: String { start + action }
}

public struct AuditEntry: Codable, Equatable, Sendable, Identifiable {
    public var state: String?
    public var explanation: String?
    public var result: String?
    public let id: Int
    public let ts: String
    public let category: String
    public let summary: String
    public let detail: [String: JSONValue]?

    public init(id: Int, ts: String, category: String, summary: String, detail: [String: JSONValue]? = nil) {
        self.id = id
        self.ts = ts
        self.category = category
        self.summary = summary
        self.detail = detail
    }

    /// Coded demo fixtures — a short, realistic audit trail for offline demo mode.
    public static let demoEntries: [AuditEntry] = [
        AuditEntry(
            id: 3,
            ts: "2026-06-29T08:15:00+02:00",
            category: "battery_decision",
            summary: "Set battery to self-consumption (solar covering the house)."
        ),
        AuditEntry(
            id: 2,
            ts: "2026-06-29T06:30:00+02:00",
            category: "ai_validation",
            summary: "Overnight plan validated — on track for evening peak."
        ),
        AuditEntry(
            id: 1,
            ts: "2026-06-29T23:05:00+02:00",
            category: "manual_override",
            summary: "Car charge window scheduled for 23:00."
        ),
    ]
}

public struct AuditResponse: Codable, Equatable, Sendable {
    public var upcoming: [PlannedActivity]?
    public var timeZone: String?
    public let entries: [AuditEntry]

    public init(entries: [AuditEntry]) {
        self.entries = entries
    }
}

public enum JSONValue: Codable, Equatable, Sendable {
    case string(String)
    case number(Double)
    case bool(Bool)
    case object([String: JSONValue])
    case array([JSONValue])
    case null

    public var string: String? {
        if case let .string(value) = self { return value }
        return nil
    }

    public var number: Double? {
        if case let .number(value) = self { return value }
        return nil
    }

    public var bool: Bool? {
        if case let .bool(value) = self { return value }
        return nil
    }

    public var object: [String: JSONValue]? {
        if case let .object(value) = self { return value }
        return nil
    }

    public var array: [JSONValue]? {
        if case let .array(value) = self { return value }
        return nil
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() { self = .null }
        else if let value = try? container.decode(Double.self) { self = .number(value) }
        else if let value = try? container.decode(Bool.self) { self = .bool(value) }
        else if let value = try? container.decode(String.self) { self = .string(value) }
        else if let value = try? container.decode([String: JSONValue].self) { self = .object(value) }
        else { self = .array(try container.decode([JSONValue].self)) }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .string(let value): try container.encode(value)
        case .number(let value): try container.encode(value)
        case .bool(let value): try container.encode(value)
        case .object(let value): try container.encode(value)
        case .array(let value): try container.encode(value)
        case .null: try container.encodeNil()
        }
    }
}

public struct DynamicCodingKey: CodingKey, Sendable {
    public let stringValue: String
    public let intValue: Int?

    public init(stringValue: String) {
        self.stringValue = stringValue
        self.intValue = nil
    }

    public init?(intValue: Int) {
        self.stringValue = "\(intValue)"
        self.intValue = intValue
    }
}

/// Optional read-only advice from the shared prices response. Device choices never leave the app.
public struct DailyAdvice: Decodable, Equatable, Sendable {
    public struct Window: Decodable, Equatable, Sendable {
        public let start, end: String
        public let cost, baseline, saving: Double
    }
    public struct Day: Decodable, Equatable, Sendable {
        public let day: String
        public let weekend, away: Bool
        public let windows: [String:Window]
    }
    public struct Usage: Decodable, Equatable, Sendable {
        public let actual, typical: Double
        public let samples: Int
        public let unusual: Bool
        public let start, end: String
    }
    public let day, generatedAt, zone: String
    public let weekend, away: Bool
    public let windows: [String:Window]
    public let tomorrow: Day
    public let usage: Usage?

    public func target(at now: Date) -> Day? {
        guard let timestamp = ISOTimestamp.parse(generatedAt), let home = TimeZone(identifier:zone),
              (-60..<1020).contains(now.timeIntervalSince(timestamp)) else { return nil }
        var calendar = Calendar(identifier:.gregorian)
        calendar.timeZone = home
        guard calendar.isDate(timestamp,inSameDayAs:now) else { return nil }
        if !away && calendar.component(.hour,from:now) >= 18 { return tomorrow }
        return Day(day:day,weekend:weekend,away:away,windows:windows)
    }

    public func time(_ iso: String) -> String {
        guard let date = ISOTimestamp.parse(iso), let home = TimeZone(identifier:zone) else { return "—" }
        var format = Date.FormatStyle(date:.omitted,time:.shortened)
        format.timeZone = home
        return date.formatted(format)
    }
}
