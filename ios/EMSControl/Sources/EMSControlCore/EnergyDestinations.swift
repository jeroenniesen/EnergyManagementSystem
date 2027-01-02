import Foundation

/// One period of `/api/energy-distribution`: recorded flows from source to use, no device reads.
/// `period` and `unit` are absent on an older server, which always answers with today in kWh.
public struct EnergyFlows: Decodable, Equatable, Sendable {
    public let period: String?
    public let unit: String?
    public let hasData: Bool?
    public let solarToHome, solarToCar, solarToBattery, solarToGrid: Double?
    public let batteryToHome, batteryToCar, batteryToGrid: Double?
    public let gridToHome, gridToCar, gridToBattery: Double?
}

/// "Waar gaat de energie heen?": the flows joined with the smart plugs. Mirrors the web
/// (`energyDestinations.ts`), so both show the same names and numbers.
public struct EnergyDestinations: Equatable, Sendable {
    public enum Source: String, CaseIterable, Sendable { case solar, battery, grid }
    public enum Kind: Equatable, Sendable { case device(String), more(Int), rest, home, car, battery, grid }
    public enum Note: Equatable, Sendable { case partial, loose, over, apart }

    public struct Part: Equatable, Sendable {
        public let source: Source
        public let value: Double
    }

    public struct Row: Equatable, Identifiable, Sendable {
        public let id: String
        public let kind: Kind
        public let value: Double
        public var cost: Double?
        /// Part of the period was not measured: the real use is at least this much.
        public var atLeast = false
        public var estimated = false
        public var archived = false
        /// Share of a car, battery or grid row that came from each source (0...1).
        public var fromSolar: Double = 0
        public var fromGrid: Double = 0
        public var fromBattery: Double = 0
    }

    public let live: Bool
    public let sources: [Part]
    public let home, car, stored: Double
    public let homeRows, carRows, storedRows: [Row]
    public let deviceCount: Int
    /// Share of the home use that the linked devices explain (0...1).
    public let deviceShare: Double
    public let silent: [String]
    public let note: Note?

    public static let listLimit = 6

    /// `nil` when there is nothing, or almost nothing, measured to show.
    public init?(flows: EnergyFlows, devices: [PlugReport.Device], conflict: Bool, expanded: Bool = false) {
        guard flows.hasData != false else { return nil }
        func clean(_ value: Double?) -> Double {
            guard let value, value.isFinite, value > 0 else { return 0 }
            return value
        }
        let live = flows.unit == "W"
        let solar = [clean(flows.solarToHome), clean(flows.solarToCar), clean(flows.solarToBattery), clean(flows.solarToGrid)]
        let battery = [clean(flows.batteryToHome), clean(flows.batteryToCar), 0, clean(flows.batteryToGrid)]
        let grid = [clean(flows.gridToHome), clean(flows.gridToCar), clean(flows.gridToBattery), 0]
        func total(_ values: [Double]) -> Double { values.reduce(0, +) }
        let all = total(solar) + total(battery) + total(grid)
        guard all >= (live ? 1 : 0.05) else { return nil }
        let sinks = (0..<4).map { solar[$0] + battery[$0] + grid[$0] }

        self.live = live
        sources = [Part(source: .solar, value: total(solar)), Part(source: .battery, value: total(battery)),
                   Part(source: .grid, value: total(grid))].filter { $0.value > 0 }
        home = sinks[0]
        car = sinks[1]
        stored = sinks[2] + sinks[3]

        let used = devices.filter { clean($0.value) > 0 }.sorted { clean($0.value) > clean($1.value) }
        let measured = used.reduce(0) { $0 + clean($1.value) }
        // Rounding and separate clocks make a small excess normal.
        let over = measured > sinks[0] * 1.05 + (live ? 25 : 0.05)
        var rows: [Row] = []
        if !used.isEmpty && !over {
            // One device more than the limit gets its own row: folding it would take the same room.
            let cut = expanded || used.count <= Self.listLimit + 1 ? used.count : Self.listLimit
            rows = used.prefix(cut).map { device in
                Row(id: "device:" + device.id, kind: .device(device.name), value: clean(device.value), cost: device.cost,
                    atLeast: !live && device.partial, estimated: device.estimated, archived: device.archived == true)
            }
            if cut < used.count {
                let folded = used.dropFirst(cut)
                rows.append(Row(id: "more", kind: .more(folded.count), value: folded.reduce(0) { $0 + clean($1.value) }))
            }
            let rest = sinks[0] - measured
            if rest > sinks[0] * 0.005 { rows.append(Row(id: "rest", kind: .rest, value: rest)) }
        } else if sinks[0] > 0 {
            rows = [Row(id: "home", kind: .home, value: sinks[0])]
        }
        homeRows = rows

        func sink(_ index: Int, _ id: String, _ kind: Kind) -> [Row] {
            guard sinks[index] > 0 else { return [] }
            return [Row(id: id, kind: kind, value: sinks[index],
                        fromSolar: solar[index] / sinks[index], fromGrid: grid[index] / sinks[index],
                        fromBattery: battery[index] / sinks[index])]
        }
        carRows = sink(1, "car", .car)
        storedRows = sink(2, "battery", .battery) + sink(3, "grid", .grid)

        deviceCount = devices.count
        deviceShare = sinks[0] > 0 && !over ? min(1, measured / sinks[0]) : 0
        silent = devices.filter { $0.value == nil && $0.archived != true }.map(\.name)
        if used.isEmpty { note = nil
        } else if over { // "Now" reads the home and the plugs minutes apart, so a device that just started is no fault.
            note = live ? .apart : .over
        } else if conflict { note = .loose
        } else { note = !live && used.contains(where: \.partial) ? .partial : nil }
    }

    /// The biggest single user among the devices and the car; `nil` without a device to compare.
    public var biggest: Row? {
        let devices = homeRows.filter { if case .device = $0.kind { return true } else { return false } }
        guard !devices.isEmpty else { return nil }
        return (devices + carRows).max { $0.value < $1.value }
    }

    public var largestValue: Double { (homeRows + carRows + storedRows).map(\.value).max() ?? 0 }
}
