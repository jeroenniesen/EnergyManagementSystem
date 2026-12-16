import Foundation

/// All five powers use the same sign: positive values flow away from the junction.
/// A missing measurement must never be shown as an idle device.
public struct EnergyFlow: Sendable, Equatable {
    public enum Channel: String, CaseIterable, Sendable {
        case solar, grid, battery, car, home
    }

    public let solar, grid, battery, car, home: Double?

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
    }

    public static func frames(_ story: EnergyStorySnapshot) -> [Frame] {
        guard story.window == "next" else { return [] }
        var unique = [Date: Frame]()
        for (slots, measured) in [(story.slots, false), (story.recent, true)] {
            for slot in slots {
                guard let time = ISOTimestamp.parse(slot.start) else { continue }
                unique[time] = Frame(time: time, measured: measured, flow: EnergyFlow(slot: slot),
                                     soc: slot.socPct, price: slot.eurPerKwh)
            }
        }
        return unique.values.sorted { $0.time < $1.time }
    }
}
