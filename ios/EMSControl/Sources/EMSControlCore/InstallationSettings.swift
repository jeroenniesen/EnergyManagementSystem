import Foundation

/// Numeric controls supported by the installation pages.
/// Network addresses, coordinates and provider credentials belong to Setup.
public enum InstallationField: String, CaseIterable, Sendable {
    case carBattery = "ev.battery_kwh"
    case chargerPower = "ev.charger_kw"
    case circuit = "ev.circuit_a"
    case gridLimit = "control.grid_limit_w"
    case capacity = "battery.usable_kwh"
    case minimum = "battery.min_reserve_soc"
    case night = "battery.night_reserve_kwh"
    case peak = "site.kwp"
    case tilt = "site.tilt"
    case azimuth = "site.azimuth"
    case gridCap = "planner.max_daily_grid_charge_kwh"
    case markup = "prices.supplier_markup_eur_per_kwh"
    case importFee = "grid_fees.import_fee_eur_per_kwh"
    case exportFee = "grid_fees.export_fee_eur_per_kwh"
    case feedIn = "prices.fixed_feed_in_eur_per_kwh"

    public var unit: String {
        switch self {
        case .circuit: "A"
        case .gridLimit: "W"
        case .chargerPower: "kW"
        case .capacity, .carBattery, .night, .gridCap: "kWh"
        case .markup, .importFee, .exportFee, .feedIn: "€/kWh"
        case .minimum: "%"
        case .peak: "kWp"
        case .tilt, .azimuth: "°"
        }
    }

    public var limits: ClosedRange<Double> {
        switch self {
        case .carBattery: 10...150
        case .chargerPower: 1...22
        case .circuit: 0...80
        case .gridLimit: 1...50000
        case .capacity: 1...50
        case .minimum: 5...50
        case .night: 0...20
        case .peak: 0.5...30
        case .tilt: 0...90
        case .azimuth: -180...180
        case .gridCap: 1...40
        case .markup, .feedIn: 0...0.5
        case .importFee, .exportFee: 0...1
        }
    }

    public func parse(_ text: String) -> Double? {
        let input = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: ",", with: ".").replacingOccurrences(of: "−", with: "-")
        guard input.allSatisfy({ "-0123456789.".contains($0) }),
              let value = Double(input), limits.contains(value) else { return nil }
        if self == .circuit && value.rounded() != value { return nil }
        return value
    }
}

public enum InstallationChoice: String, CaseIterable, Sendable {
    case nightlyFull = "strategy.nightly_full"
    case watch = "control.dry_run"
    case operate = "control.operational"
    case loadBalancing = "house.charger_load_balancing"
    case advice = "ev.advice_enabled"
    case carModel = "ev.car_id"
    case gridFuse = "control.grid_fuse"
    case tibberSmart = "ev.tibber_smart_charging"
    case carSource = "ev.soc_source"
    case export = "prices.export_price_model"
}

public enum InstallationPage: String, CaseIterable, Sendable {
    case overview, battery, meters, solar, contract, car, notifications, diagnostics, charger

    public var choices: [InstallationChoice] {
        switch self {
        case .battery: [.watch, .operate, .nightlyFull]
        case .contract: [.export]
        case .car: [.advice, .carSource, .tibberSmart, .carModel]
        case .meters: [.gridFuse]
        case .charger: [.loadBalancing]
        default: []
        }
    }

    public var primary: [InstallationField] {
        switch self {
        case .battery: [.capacity, .minimum, .gridCap]
        case .contract: [.markup, .importFee, .exportFee, .feedIn]
        case .solar: [.peak]
        case .car: [.carBattery]
        case .charger: [.chargerPower]
        case .meters: [.gridLimit, .circuit]
        default: []
        }
    }

    public var advanced: [InstallationField] {
        switch self {
        case .battery: [.night]
        case .solar: [.tilt, .azimuth]
        default: []
        }
    }
}

public struct InstallationSettings: Sendable {
    public enum Access: Sendable { case readOnly, operate, admin }
    public let access: Access
    public private(set) var configuredLimits: Set<String>?
    // A device grant never promotes a paired phone to an admin session.
    static let planKeys: Set<String> = [InstallationChoice.nightlyFull.rawValue,
                                        InstallationChoice.advice.rawValue, InstallationField.night.rawValue]
    let editablePlanKeys: Set<String>
    public var canChangePlan: Bool { !editablePlanKeys.isEmpty }
    public let addresses: [String: String]
    public let extraTowers: [String]
    public let latitude: Double?
    public let longitude: Double?
    public let matchesDefaultLocation: Bool
    public let provider: String?
    public private(set) var numbers: [InstallationField: Double]
    public private(set) var edits: [InstallationField: String] = [:]

    public let supplier: String
    public let includesImportFee: Bool
    public let tax: Double?
    public var carCapacity: Double? { value(.carBattery) }
    public static let fuseOptions = ["unset", "1x25", "1x35", "3x25", "3x35", "custom"]
    public let exportOptions: [String]
    private var choices: [InstallationChoice: JSONValue]
    private var selections: [InstallationChoice: JSONValue] = [:]

    init(values: [String: JSONValue], defaults: [String: JSONValue], access: Access,
         disabledExports: [String] = [], editablePlanKeys: [String] = [], configuredLimits: [String]? = nil) {
        self.configuredLimits = configuredLimits.map(Set.init)
        self.editablePlanKeys = Self.planKeys.intersection(editablePlanKeys)
        supplier = values["prices.supplier"]?.string ?? ""
        includesImportFee = values["grid_fees.price_includes_all_fees"]?.bool == true
        tax = values["prices.energy_tax_eur_per_kwh"]?.number
        exportOptions = ["spot_minus_tax", "fixed", "net_metering"].filter { !disabledExports.contains($0) }
        choices = Dictionary(uniqueKeysWithValues: InstallationChoice.allCases.compactMap { choice in
            values[choice.rawValue].map { (choice, $0) }
        })
        self.access = access
        var addresses = [String: String]()
        for key in ["battery.indevolt_ip", "meters.p1_ip", "meters.solar_ip", "meters.car_ip"] {
            addresses[key] = values[key]?.string?.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        if let port = values["battery.indevolt_port"]?.number, let integer = Int(exactly: port) {
            addresses["battery.indevolt_port"] = String(integer)
        }
        self.addresses = addresses
        extraTowers = (values["battery.indevolt_ips_extra"]?.string ?? "")
            .split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        latitude = values["site.lat"]?.number
        longitude = values["site.lon"]?.number
        matchesDefaultLocation = latitude != nil && longitude != nil
            && latitude == defaults["site.lat"]?.number && longitude == defaults["site.lon"]?.number
        provider = values["solar.forecast_provider"]?.string
        numbers = Dictionary(uniqueKeysWithValues: InstallationField.allCases.compactMap { field in
            values[field.rawValue]?.number.map { (field, $0) }
        })
        splitExportFee()
    }

    /// The server stores markup and export fee together for older clients. Show only the actual fee.
    private mutating func splitExportFee() {
        if !supplier.isEmpty, let fee = numbers[.exportFee], let markup = numbers[.markup], fee >= markup {
            numbers[.exportFee] = ((fee - markup) * 1e8).rounded() / 1e8
        }
    }

    public func value(_ field: InstallationField) -> Double? {
        if let text = edits[field] { return field.parse(text) }
        return numbers[field]
    }

    public func selection(_ key: InstallationChoice) -> JSONValue? {
        selections[key] ?? choices[key]
    }

    // Two-role model (S1): installation settings are configuration, so only an admin edits them.
    // A user (.operate) keeps the everyday actions elsewhere (Car tab, vacation, one-time trip).
    public func editable(_ key: InstallationChoice) -> Bool {
        guard access == .admin || editablePlanKeys.contains(key.rawValue), choices[key] != nil else { return false }
        switch key {
        case .watch, .operate: return access == .admin && choices[key]?.bool != nil
        case .advice, .tibberSmart, .loadBalancing, .nightlyFull: return choices[key]?.bool != nil
        case .gridFuse, .carModel, .carSource, .export: return choices[key]?.string != nil
        }
    }

    public mutating func select(_ key: InstallationChoice, _ value: JSONValue) {
        guard editable(key) else { return }
        if key == .carModel { return } // Only pickCar changes the model and capacity together.
        if key == .gridFuse {
            guard let fuse = value.string, Self.fuseOptions.contains(fuse) else { return }
            if fuse != "custom" { edits[.gridLimit] = nil }
        } else if key == .export {
            guard let option = value.string, exportOptions.contains(option) else { return }
        } else if key == .carSource {
            guard let source = value.string, ["manual", "tibber", "home_assistant"].contains(source) else { return }
        } else if value.bool == nil { return }
        selections[key] = value == choices[key] ? nil : value
    }

    public mutating func pickCar(_ car: CarModel?) {
        guard editable(.carModel), canEdit(.carBattery, winter: false) else { return }
        let id = car?.id ?? ""
        if let car {
            guard !id.isEmpty, InstallationField.carBattery.limits.contains(car.batteryNetKwh) else { return }
            edits[.carBattery] = String(car.batteryNetKwh)
        }
        let next = JSONValue.string(id)
        selections[.carModel] = next == choices[.carModel] ? nil : next
    }

    public var controlChanged: Bool { selections[.watch] != nil || selections[.operate] != nil }

    public var usesMarkup: Bool { !supplier.isEmpty && supplier != "tibber" }

    public var tariffExample: (buy: Double, sell: Double)? {
        guard let markup = usesMarkup ? value(.markup) : 0,
              let extra = includesImportFee ? 0 : value(.importFee),
              let fee = value(.exportFee) else { return nil }
        let base = 0.24 + markup
        let embedded = supplier.isEmpty ? 0 : (value(.markup) ?? 0)
        let credit: Double
        switch selection(.export)?.string {
        case "fixed":
            guard let fixed = value(.feedIn) else { return nil }
            credit = fixed
        case "spot_minus_tax":
            guard let tax else { return nil }
            // Tibber's all-in price holds its purchase fee, also without a supplier preset.
            credit = (base - tax - (usesMarkup ? embedded : 0.0248)) / 1.21
        case "net_metering": return (base + extra, base - fee - embedded)
        default: return nil
        }
        return (base + extra, credit - fee)
    }

    public func canEdit(_ field: InstallationField, winter: Bool) -> Bool {
        guard access == .admin || editablePlanKeys.contains(field.rawValue), numbers[field] != nil else { return false }
        switch field {
        case .gridLimit: return selection(.gridFuse)?.string == "custom"
        case .night: return !winter
        case .markup: return supplier == "other"
        case .importFee: return !includesImportFee
        default: return true
        }
    }

    public mutating func edit(_ field: InstallationField, text: String, winter: Bool) {
        guard canEdit(field, winter: winter) else { return }
        edits[field] = text

    }

    public func dirty(_ page: InstallationPage) -> Bool {
        page.choices.contains { selections[$0] != nil } || (page.primary + page.advanced).contains { field in
            guard let text = edits[field] else { return false }
            return field.parse(text) != numbers[field]
        }
    }

    /// nil means a field is invalid or has become locked since editing began.
    public func changes(for page: InstallationPage, winter: Bool) -> [String: JSONValue]? {
        var result = [String: JSONValue]()
        if page == .meters, selections[.gridFuse]?.string == "custom" {
            guard let limit = value(.gridLimit), InstallationField.gridLimit.limits.contains(limit) else { return nil }
            result[InstallationField.gridLimit.rawValue] = .number(limit)
        }
        for field in page.primary + page.advanced {
            guard let input = edits[field] else { continue }
            guard let number = field.parse(input) else { return nil }
            if number == numbers[field] { continue }
            guard canEdit(field, winter: winter) else { return nil }
            result[field.rawValue] = .number(number)
        }
        if page == .contract, !supplier.isEmpty,
           result[InstallationField.exportFee.rawValue] != nil || result[InstallationField.markup.rawValue] != nil {
            guard let fee = value(.exportFee), let markup = value(.markup) else { return nil }
            let combined = ((markup + fee) * 1e8).rounded() / 1e8
            guard InstallationField.exportFee.limits.contains(combined) else { return nil }
            result[InstallationField.exportFee.rawValue] = .number(combined)
        }
        for key in page.choices {
            if let value = selections[key] { result[key.rawValue] = value }
        }
        return result
    }

    // Compare the original stored limits, never the draft or an inferred fuse.
    func limitBaseline(for page: InstallationPage) -> [String: JSONValue]? {
        guard let configuredLimits, page == .meters || page == .charger else { return nil }
        var original: [String: JSONValue] = [:]
        for field in page.primary + page.advanced {
            original[field.rawValue] = configuredLimits.contains(field.rawValue)
                ? numbers[field].map(JSONValue.number) : .null
        }
        for choice in page.choices {
            original[choice.rawValue] = configuredLimits.contains(choice.rawValue)
                ? choices[choice] : .null
        }
        return original
    }

    public mutating func discard(_ page: InstallationPage) {
        for key in page.choices { selections[key] = nil }
        for field in page.primary + page.advanced { edits[field] = nil }
    }

    public mutating func accept(_ saved: [String: JSONValue], for page: InstallationPage) {
        if page == .meters || page == .charger { configuredLimits?.formUnion(saved.keys) }
        for field in page.primary + page.advanced {
            if let value = saved[field.rawValue]?.number { numbers[field] = value }
        }
        if saved[InstallationField.exportFee.rawValue]?.number != nil { splitExportFee() }
        for key in page.choices {
            if let value = saved[key.rawValue] { choices[key] = value }
        }
        discard(page)
    }

    public static let demo = InstallationSettings(values: [
        "battery.indevolt_ip": .string("192.0.2.20"), "battery.indevolt_ips_extra": .string("192.0.2.21"),
        "battery.indevolt_port": .number(8080), "battery.usable_kwh": .number(10.8),
        "battery.min_reserve_soc": .number(10), "battery.night_reserve_kwh": .number(2),
        "house.charger_load_balancing": .bool(false),
        "meters.p1_ip": .string("192.0.2.10"), "meters.solar_ip": .string("192.0.2.11"),
        "meters.car_ip": .string("192.0.2.12"), "site.lat": .number(52.37), "site.lon": .number(4.89),
        "site.kwp": .number(3.9), "site.tilt": .number(35), "site.azimuth": .number(5),
        "solar.forecast_provider": .string("solcast"), "planner.max_daily_grid_charge_kwh": .number(12),
        "prices.supplier": .string("other"), "prices.supplier_markup_eur_per_kwh": .number(0.02),
        "prices.export_price_model": .string("spot_minus_tax"), "prices.energy_tax_eur_per_kwh": .number(0.1065),
        "grid_fees.import_fee_eur_per_kwh": .number(0), "grid_fees.export_fee_eur_per_kwh": .number(0.03),
        "prices.fixed_feed_in_eur_per_kwh": .number(0.09), "ev.advice_enabled": .bool(true), "ev.soc_source": .string("manual"),
        "ev.car_id": .string(""), "ev.charger_kw": .number(11),
        "ev.circuit_a": .number(16), "control.grid_fuse": .string("3x25"), "control.grid_limit_w": .number(17250),
        "ev.battery_kwh": .number(60), "control.dry_run": .bool(true), "control.operational": .bool(false),
        "strategy.nightly_full": .bool(false)
    ], defaults: [:], access: .admin)
}

public struct InstallationDiagnostics: Decodable, Sendable {
    public struct Signal: Decodable, Sendable {
        public let state: String
        public let updatedAt: String?
    }
    public struct Tower: Decodable, Sendable {
        public let ip: String
        public let online: Bool
        public let socPct: Double?
        public let capacityKwh: Double?
    }
    public let version: String?
    public let checkedAt: String?
    public let signals: [String: Signal]
    public let towers: [Tower]?

    init(states: [String: String], towers: [Tower] = []) {
        signals = states.mapValues { Signal(state: $0, updatedAt: nil) }
        self.towers = towers
        version = nil
        checkedAt = nil
    }

    public static let demo = InstallationDiagnostics(
        states: ["battery": "fresh", "grid": "fresh", "solar": "fresh", "ev": "stale"],
        towers: ["192.0.2.20", "192.0.2.21"].map { Tower(ip: $0, online: true, socPct: nil, capacityKwh: 5.4) }
    )

    public struct Device: Identifiable, Sendable {
        public let id: String
        public let address: String
        public let state: String?
        public let updatedAt: String?
        public let capacity: Double?
        public let reading: Double?
        public let towerNumber: Int?
    }

    public func devices(_ settings: InstallationSettings, status: StatusSnapshot?) -> [Device] {
        var seen = Set<String>()
        let addresses = ([settings.addresses["battery.indevolt_ip"] ?? ""] + settings.extraTowers)
            .filter { !$0.isEmpty && seen.insert($0).inserted }
        let cluster = signals["battery"]
        var result = addresses.enumerated().map { index, address in
            let tower = towers?.first { $0.ip == address }
            let single = addresses.count == 1 && tower == nil
            let state = tower.map { $0.online ? "fresh" : "missing" }
                ?? (status?.batteryReachable == false ? "missing" : single ? cluster?.state : nil)
            return Device(id: "tower-\(index)", address: address, state: state,
                          updatedAt: single ? cluster?.updatedAt : nil, capacity: tower?.capacityKwh,
                          reading: state == "fresh" ? (single ? status?.socPct : tower?.socPct) : nil,
                          towerNumber: index + 1)
        }
        let flow = status.map { EnergyFlow(status: $0, freshness: FreshnessSnapshot(values: signals.mapValues(\.state))) }
        let canSplit = ["battery", "grid", "solar"].allSatisfy { signals[$0]?.state == "fresh" }
        let meters: [(String, String, Double?)] = [
            ("grid", "meters.p1_ip", status?.gridPowerW), ("solar", "meters.solar_ip", status?.solarPowerW),
            ("ev", "meters.car_ip", canSplit ? flow?.car : nil)
        ]
        for (key, field, watts) in meters {
            guard let ip = settings.addresses[field], !ip.isEmpty else { continue }
            let signal = signals[key]
            result.append(Device(id: key, address: ip, state: signal?.state, updatedAt: signal?.updatedAt,
                                 capacity: nil, reading: signal?.state == "fresh" ? watts : nil, towerNumber: nil))
        }
        return result
    }
}
