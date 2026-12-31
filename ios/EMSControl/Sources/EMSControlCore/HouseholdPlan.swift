import Foundation

/// Local day and clock labels come from the site. The instant distinguishes repeated hours.
public struct HouseholdPlan: Decodable, Sendable {
    public struct Charge: Decodable, Sendable {
        public let solarKwh, gridKwh, gridEur, exportEur: Double
    }

    public struct Replay: Decodable, Sendable {
        public let title: String
        public let lines: [String]
    }

    public struct Levels: Decodable, Sendable {
        public let home, car: Double?
    }

    public struct Moment: Decodable, Sendable, Identifiable {
        public let at, date, time, day, end, title, why, action: String
        public let houseW, solarW, carW: Double
        public let batteryW, price, homePct, carPct, carEnd, homeEnd: Double?
        public private(set) var until: String?
        public private(set) var levels: [String: Levels]?
        public func levels(at instant: String?) -> Levels? {
            guard let instant, let date = ISOTimestamp.parse(instant) else { return nil }
            return levels?.first { ISOTimestamp.parse($0.key) == date }?.value
        }
        public private(set) var charge: Charge?
        public var id: String { at }
    }

    public struct Period: Identifiable, Sendable {
        public let first: Moment
        public fileprivate(set) var moments: [Moment]
        public var id: String { first.at }
    }

    public struct Daily: Decodable, Sendable {
        public let solar, grid, cost: Double
        public var total: Double { solar + grid }
    }

    public struct Outlook: Decodable, Sendable {
        public let title, note, source, assumptions: String
        public let days: [String: Daily]
    }

    public struct Option: Decodable, Sendable, Identifiable {
        public let mode, title, detail: String
        public let message: String?
        public let cost, lowCost, solarKwh, gridKwh: Double?
        public private(set) var outlook: Outlook?
        public let lowRisk: Bool
        public let events: [Moment]
        public var id: String { mode }
        public var days: [Moment] {
            var seen = Set<String>()
            return events.filter { seen.insert($0.date).inserted }
        }
        public func selection(_ instant: String?) -> Moment? {
            matching(instant) ?? events.first
        }

        public func matching(_ instant: String?) -> Moment? {
            guard let instant, let time = ISOTimestamp.parse(instant) else { return nil }
            return events.first { event in
                guard let start = ISOTimestamp.parse(event.at) else { return false }
                if start == time { return true }
                guard let end = event.until, let until = ISOTimestamp.parse(end) else { return false }
                return start < time && time < until
            }
        }

        /// Changes in power still have selectable previews. Only the repeated heading is shared.
        public func periods(on date: String) -> [Period] {
            var groups: [Period] = []
            for event in events where event.date == date {
                if let previous = groups.last?.moments.last,
                   previous.until == event.at, previous.action == event.action,
                   previous.title == event.title, previous.why == event.why {
                    groups[groups.count - 1].moments.append(event)
                } else {
                    groups.append(Period(first: event, moments: [event]))
                }
            }
            return groups
        }
    }

    public private(set) var zone: String?
    public private(set) var replay: Replay?
    public private(set) var tibber: Bool?
    public let plans: [Option]
    public let target, homeTarget: Double?
    public let due, batteryDue: String?
    public let provisional: Bool
    public let asOf, caution: String?
    public func fresh(at time: Date) -> Bool {
        guard let asOf, let stamp = ISOTimestamp.parse(asOf) else { return false }
        return (-60..<600).contains(time.timeIntervalSince(stamp))
    }
    public var usable: Bool { !plans.isEmpty && plans.allSatisfy { !$0.events.isEmpty } }

    static func demo(_ nl: Bool) -> Self {
        let first = Moment(at: "2027-07-05T09:00:00Z", date: "2027-07-05", time: "11:00",
                           day: nl ? "ma 5" : "Mon 5", end: "12:00",
                           title: nl ? "Zon voor je thuisbatterij" : "Solar for your home battery",
                           why: nl ? "Je thuisbatterij heeft de eerste deadline." : "Your home battery is due first.",
                           action: "home_solar", houseW: 600, solarW: 2100, carW: 0,
                           batteryW: 1500, price: 0.25, homePct: 20, carPct: 53, carEnd: 53, homeEnd: 35)
        let second = Moment(at: "2027-07-05T10:00:00Z", date: first.date, time: "12:00",
                            day: first.day, end: "14:15", title: nl ? "Auto op zon" : "Car on solar",
                            why: nl ? "Wat overblijft gaat naar je auto." : "Your car uses the remaining solar power.",
                            action: "car_solar", houseW: 600, solarW: 2100, carW: 1500,
                            batteryW: 0, price: 0.25, homePct: 35, carPct: 53, carEnd: 58.4, homeEnd: 35,
                            charge: Charge(solarKwh: 3.375, gridKwh: 0, gridEur: 0, exportEur: 0.16875))
        let plan = Option(mode: "economic", title: nl ? "Slim combineren" : "Smart plan",
                          detail: nl ? "Verwacht klaar om 14:15" : "Expected ready at 14:15",
                          message: nil, cost: 0.17, lowCost: 0.55, solarKwh: 3.375, gridKwh: 0,
                          outlook: Outlook(
                            title: nl ? "Minder zon? Reken dan op 1,4 kWh uit het net." : "Less sun? Allow for 1.4 kWh from the grid.",
                            note: nl ? "Uiterste start bij minder zon · 12.00" : "Latest start with less sun · 12:00",
                            source: nl ? "Voorbeeld met minder zon" : "Example with less sun",
                            assumptions: nl ? "Aannames · auto tot 1,5 kW" : "Assumptions · car up to 1.5 kW",
                            days: [first.date: Daily(solar: 3.375, grid: 0, cost: 0.17)]),
                          lowRisk: false, events: [first, second])
        let solar = Option(mode: "solar_first", title: nl ? "Eerst zon" : "Solar first",
                           detail: plan.detail, message: nil, cost: plan.cost, lowCost: plan.lowCost,
                           solarKwh: plan.solarKwh, gridKwh: 0, lowRisk: false, events: plan.events)
        let now = Moment(at: first.at, date: first.date, time: first.time, day: first.day, end: "11:30",
                         title: nl ? "Auto op netstroom" : "Car on grid power",
                         why: nl ? "Je thuisbatterij gebruikt de beschikbare zon." : "Your home battery uses the spare solar power.",
                         action: "car_grid", houseW: 600, solarW: 2100, carW: 6750, batteryW: 1500,
                         price: 0.25, homePct: 20, carPct: 53, carEnd: 58.4, homeEnd: 27.5)
        let after = Moment(at: "2027-07-05T09:30:00Z", date: first.date, time: "11:30", day: first.day,
                           end: first.end, title: first.title, why: first.why, action: first.action,
                           houseW: 600, solarW: 2100, carW: 0, batteryW: 1500,
                           price: 0.25, homePct: 27.5, carPct: 58.4, carEnd: 58.4, homeEnd: 35)
        let immediate = Option(mode: "immediate", title: nl ? "Zo snel mogelijk" : "As soon as possible",
                               detail: nl ? "Verwacht klaar om 11:30" : "Expected ready at 11:30",
                               message: nil, cost: 0.84, lowCost: 0.84, solarKwh: 0, gridKwh: 3.375,
                               lowRisk: false, events: [now, after])
        return Self(plans: [plan, solar, immediate], target: 58.4, homeTarget: 35, due: "15:00", batteryDue: "12:00",
                    provisional: false, asOf: nil, caution: nil)
    }
}
