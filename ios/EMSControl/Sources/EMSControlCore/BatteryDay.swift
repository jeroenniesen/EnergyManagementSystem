import Foundation

/// Site-local labels come from the host. Elapsed minutes keep both repeated 02:00
/// intervals distinct on the autumn clock change, including when a user is away.
public struct BatteryDay: Decodable, Sendable {
    public struct Point: Decodable, Sendable, Identifiable {
        public let minute: Int
        public let time: String
        public let price: Double?
        public let soc: Double?
        public let kind: String
        public var id: Int { minute }
    }
    public struct Event: Decodable, Sendable {
        public let minute: Int
        public let time: String
        public let kind: String
        public let icon: String
        public let title: String
        public let why: String
        public let detail: String
        public let target: Double?
        public let measured: Double?
    }
    public struct Goal: Decodable, Sendable {
        public let target: Double
        public let due: String
        public let nextDay: Bool
        public let status: String
    }
    public let date: String
    public let duration: Int
    public let now: Int?
    public let points: [Point]
    public let events: [Event]
    public let goal: Goal?

    public struct Pattern: Decodable, Sendable {
        public let days, higher: Int
        public let middayKwh, eveningKwh: Double
    }
    public struct Shift: Decodable, Sendable {
        public let first, later: String
        public let firstRate, laterRate: Double
    }
    public let pattern: Pattern?
    public let shift: Shift?
    public let household: HouseholdPlan?
    public struct Review: Decodable, Sendable {
        public struct Detail: Decodable, Sendable {
            public let kind, title, text: String
            public let value: String?
        }
        public let summary, note, coverage: String
        public let details: [Detail]
    }
    public let review: Review?

    public var initial: Int {
        now ?? events.first(where: { $0.kind == "outcome" })?.minute ?? events.last?.minute ?? 0
    }

    public func nearest(_ minute: Int) -> Point? {
        points.min { abs($0.minute - minute) < abs($1.minute - minute) }
    }

    public func eventIndex(at minute: Int) -> Int? {
        events.lastIndex { $0.minute <= minute }
    }

    /// The offline demo never requests a real home or reports a missed charge as fact.
    public static func demo(yesterday: Bool, dutch: Bool) -> BatteryDay {
        let start = yesterday ? 270 : 615
        let date = yesterday ? "−1" : ""
        let points = stride(from: 0, to: 1440, by: 15).map { m in
            let soc = m <= 450 ? 35 - Double(m)/15 : min(83, 5 + Double(max(0,m-720))*78/210)
            return Point(minute: m, time: String(format: "%02d:%02d", m/60,m%60),
                         price: (720..<840).contains(m) ? 0.18 : 0.33, soc: soc,
                         kind: yesterday || m <= start ? "actual" : "planned")
        }
        let choices = [
            Event(minute: 450, time: "07:30", kind: "actual", icon: "hold",
                  title: dutch ? "Reserve bereikt" : "At reserve",
                  why: dutch ? "De batterij stopte met leveren bij 5%." : "The battery stopped supplying power at 5%.",
                  detail: "", target: nil, measured: 5),
            Event(minute: 720, time: "12:00", kind: yesterday ? "actual" : "planned", icon: "grid_charge",
                  title: dutch ? "Laden uit het net" : "Charging from the grid",
                  why: dutch ? "Stroom kost hier 18 cent per kWh." : "Power costs 18 cents per kWh here.",
                  detail: dutch ? "Later kost stroom 33 cent per kWh." : "Later it costs 33 cents per kWh.",
                  target: nil, measured: nil)
        ]
        var trial: HouseholdPlan? = yesterday ? nil : .demo(dutch)
        #if DEBUG && targetEnvironment(simulator)
        if !yesterday, let fixture = ProcessInfo.processInfo.environment["EMS_UI_HOUSEHOLD"] {
            trial = try? JSONDecoder.ems.decode(HouseholdPlan.self, from: Data(fixture.utf8))
        }
        #endif
        return BatteryDay(date: date, duration: 1440, now: yesterday ? nil : start, points: points,
                          events: choices, goal: nil,
                          pattern: Pattern(days: 4, higher: 3, middayKwh: 1.3, eveningKwh: 2.2),
                          shift: Shift(first: yesterday ? "00:00" : "10:15", later: "12:00", firstRate: 0.33, laterRate: 0.18),
                          household: trial,
                          review: yesterday ? .demo(dutch) : nil)
    }
}

// Keep recorded history usable if a newer host changes the optional trial schema.
private extension KeyedDecodingContainer {
    func decodeIfPresent(_ type: BatteryDay.Review.Type, forKey key: Key) throws -> BatteryDay.Review? {
        try? decode(type, forKey: key)
    }

    func decodeIfPresent(_ type: HouseholdPlan.Type, forKey key: Key) throws -> HouseholdPlan? {
        try? decode(type, forKey: key)
    }
}

private extension BatteryDay.Review {
    static func demo(_ nl: Bool) -> Self {
        Self(summary: nl ? "€ 0,48 goedkoper dan in de automatische stand" : "€0.48 less than in automatic mode",
             note: nl ? "Schatting met een simulatie van de automatische batterijstand." : "Estimate using a simulation of automatic battery mode.",
             coverage: nl ? "96 van 96 kwartieren vergeleken" : "96 of 96 intervals compared",
             details: [
                .init(kind: "home", title: nl ? "Verbruik thuis" : "Home use",
                      text: nl ? "Apart gemeten autoladen telt niet mee." : "Separately metered car charging is excluded.",
                      value: nl ? "8,4 kWh gemeten · 9,1 verwacht" : "8.4 kWh measured · 9.1 forecast"),
                .init(kind: "solar", title: nl ? "Zonnestroom" : "Solar output",
                      text: nl ? "Alleen vergelijkbare kwartieren." : "Matching intervals only.",
                      value: nl ? "12,7 kWh gemeten · 11,9 verwacht" : "12.7 kWh measured · 11.9 forecast"),
                .init(kind: "profile", title: nl ? "Je persoonlijke profiel zat dichterbij" : "Your personal profile was closer",
                      text: nl ? "Gemiddeld 90 W afwijking in plaats van 140 W. Het profiel stuurt niets aan." : "Average error of 90 W compared with 140 W. The profile does not control devices.",
                      value: nil)
             ])
    }
}
