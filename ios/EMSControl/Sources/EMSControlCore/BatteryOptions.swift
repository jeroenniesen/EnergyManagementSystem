import Foundation

public enum BatteryProgram: String, Codable, CaseIterable, Sendable {
    case auto, full, `self`, room, safe, trip, cheap

    public var range: ClosedRange<Int>? {
        switch self {
        case .safe: 20...90
        case .trip: 1...28
        case .cheap: 10...40
        default: nil
        }
    }

    public var initial: Int {
        switch self {
        case .safe: 50
        case .trip: 7
        case .cheap: 20
        default: 0
        }
    }
}

public struct BatteryChoice: Codable, Equatable, Sendable {
    public var mode: BatteryProgram
    public var value: Int
    public var reserve: Double
    public var advice: Bool
}

public struct BatteryOptions: Decodable, Sendable {
    public struct Active: Decodable, Sendable {
        public let mode: BatteryProgram
        public let value: Int
    }
    public struct History: Decodable, Sendable {
        public let at: String
        public let choice: BatteryChoice
        private enum CodingKeys: String, CodingKey { case at }
        public init(from decoder: Decoder) throws {
            at = try decoder.container(keyedBy: CodingKeys.self).decode(String.self, forKey: .at)
            choice = try BatteryChoice(from: decoder)
        }
    }
    public struct Goal: Decodable, Sendable {
        public let pct: Double
        public let time: String
    }
    public struct Point: Decodable, Sendable {
        public let time: String
        public let pct: Double
        public let price: Double?
        public let buy: Bool
    }
    public struct Forecast: Decodable, Sendable {
        public let state: String
        public let soc: Double?
        public let target: Double?
        public let pct: Int?
        public let kwh: Double?
        public let cost: Double?
        public let points: [Point]?

        public var windows: [String] {
            guard let points else { return [] }
            var result: [String] = []
            for (i,p) in points.enumerated() {
                if p.buy && (i == 0 || !points[i-1].buy) { result.append(p.time) }
                if !p.buy && i > 0 && points[i-1].buy && !result.isEmpty {
                    result[result.count-1] += "–" + p.time
                }
            }
            return result
        }
    }

    public let revision: String
    public let saved: BatteryChoice
    public let active: Active
    public let editable: Bool
    public let trial: Bool
    public let watch: Bool
    public let nightlyFull: Bool?
    public let history: [History]
    public let current: Forecast
    public let preview: Forecast
    public let goal: Goal?
}
