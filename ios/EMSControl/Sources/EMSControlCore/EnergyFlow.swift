import Foundation

/// All five powers use the same sign: positive values flow away from the junction.
/// A missing measurement must never be shown as an idle device.
public struct EnergyFlow: Sendable, Equatable {
    /// Keep a fractional reading consistent across the house, timeline and goal receipt.
    /// Never round a value just below a target up to the target.
    public static func batteryPercent(_ value: Double?, locale: Locale = .current) -> String {
        guard let value, (0...100).contains(value) else { return "—" }
        return value.formatted(.number.locale(locale).precision(.fractionLength(0...1)).rounded(rule: .down)) + "%"
    }

    public enum Channel: String, CaseIterable, Sendable {
        case solar, grid, battery, car, home
    }

    public let solar, grid, battery, car, home: Double?

    public var exportingSolar: Bool {
        (grid ?? 0) >= 1000 && (solar ?? 0) <= -1000 && (battery ?? -1) >= 0
    }

    public subscript(_ channel: Channel) -> Double? {
        switch channel {
        case .solar: solar
        case .grid: grid
        case .battery: battery
        case .car: car
        case .home: home
        }
    }

    public init(status: StatusSnapshot, freshness: FreshnessSnapshot) {
        func reading(_ name: String, _ watts: Double?) -> Double? {
            guard let watts, watts.isFinite, (freshness.values[name] ?? "fresh") == "fresh" else { return nil }
            return watts
        }
        solar = reading("solar", status.solarPowerW).flatMap { $0 >= 0 ? -$0 : nil }
        grid = reading("grid", status.gridPowerW).map { -$0 }
        battery = status.batteryReachable == false ? nil : reading("battery", status.batteryPowerW).map { -$0 }
        // Both house demand and the vehicle split depend on these three meters.
        guard solar != nil, grid != nil, battery != nil, let total = status.houseLoadW,
              total.isFinite, total >= 0 else {
            car = nil
            home = nil
            return
        }
        if let separate = reading("ev", status.nonEvLoadW), (0...total).contains(separate) {
            car = total - separate
            home = separate
        } else {
            car = nil
            home = total
        }
    }

    public init(window: CarJourney.Window) {
        home = window.houseW
        solar = window.pvW.map { -$0 }
        car = window.powerW
        battery = window.batteryW
        if let pv = window.pvW, let home, let battery {
            grid = pv - home - battery - window.powerW
        } else {
            grid = nil
        }
    }

    public init(example: GoalPriceExample.Moment) {
        solar = -example.solarW
        grid = -example.gridW
        battery = -example.batteryW
        home = example.loadW
        car = nil
    }

    public init(trial: HouseholdPlan.Moment) {
        solar = -trial.solarW
        home = trial.houseW
        battery = trial.batteryW
        car = trial.carPct == nil ? nil : trial.carW
        grid = trial.batteryW.map { trial.solarW - trial.houseW - $0 - trial.carW }
    }

    private init(slot: StorySlot) {
        solar = slot.solarW >= 0 ? -slot.solarW : nil
        grid = -slot.gridW
        battery = -slot.batteryW
        home = slot.loadW >= 0 ? slot.loadW : nil
        car = nil // Energy story slots do not include a separate car reading.
    }

    /// Keep a wire's dash position continuous when a reading changes its speed or direction.
    /// Position is in diagram points, with one repeating dash every 16 points.
    public struct Pulse: Sendable {
        private var position = 0.0
        private var start = 0.0
        private var speed = 0.0

        public init() {}

        public mutating func update(watts: Double, at time: TimeInterval) {
            position = offset(at: time)
            start = time
            let rate = 32 / 2.8 * (1 + min(abs(watts), 9000) * 0.00035)
            speed = watts == 0 ? 0 : (watts > 0 ? -rate : rate)
        }

        public func offset(at time: TimeInterval) -> Double {
            (position + (time - start) * speed).truncatingRemainder(dividingBy: 16)
        }
    }

    public struct Frame: Equatable, Sendable {
        public let time: Date
        public let measured: Bool
        public let flow: EnergyFlow
        public let soc, price: Double?
        public let action: String

        public func batteryLevel(goal: ChargeGoal?) -> Double? {
            guard !measured, let goal, let due = goal.due, time <= due else { return soc }
            return goal.points.first { ISOTimestamp.parse($0.ts) == time }?.socPct ?? soc
        }
    }

    /// A step can only point to the exact reading or forecast it describes.
    public enum Step: Equatable, Sendable {
        case recorded(Date), planned(Range<Date>, action: String), charging(Date), target(Date)

        /// Scrubbing or playing the day can reach the middle of a planned block.
        /// Tapping the row still requires a frame at the exact start.
        public func contains(_ frame: Frame) -> Bool {
            if case let .planned(interval, action) = self {
                return !frame.measured && interval.contains(frame.time) && frame.action == action
            }
            return matches(frame)
        }

        public func matches(_ frame: Frame) -> Bool {
            switch self {
            case .recorded(let date):
                return frame.measured && frame.time == date
            case .planned(let interval, let action):
                return !frame.measured && frame.time == interval.lowerBound && frame.action == action
            case .charging(let date):
                return !frame.measured && frame.time == date && (frame.flow.battery ?? 0) > 0
            case .target(let date):
                return !frame.measured && frame.time == date
            }
        }
    }

    public static func frames(_ story: EnergyStorySnapshot) -> [Frame] {
        guard story.window == "next" else { return [] }
        var unique = [Date: Frame]()
        // Forecast levels belong to the end of each quarter. Show the level
        // at the selected start time without bridging gaps in the plan.
        var ends = [Date: Double]()
        let now = story.now.flatMap(ISOTimestamp.parse)
        for (slots, measured) in [(story.slots, false), (story.recent, true)] {
            for slot in slots {
                guard let time = ISOTimestamp.parse(slot.start) else { continue }
                let end = time.addingTimeInterval(15 * 60)
                if !measured { ends[end] = slot.socPct }
                let initial = now.map { time <= $0 && $0 < end } == true ? story.currentSocPct : nil
                unique[time] = Frame(time: time, measured: measured, flow: EnergyFlow(slot: slot),
                                     soc: measured ? slot.socPct : (ends[time] ?? initial),
                                     price: slot.eurPerKwh, action: slot.action)
            }
        }
        return unique.values.sorted { $0.time < $1.time }
    }
}
