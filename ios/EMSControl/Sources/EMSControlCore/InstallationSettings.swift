import Foundation

/// Only these numeric controls may be sent from the installation pages.
/// Network addresses, coordinates and provider credentials belong to Setup.
public enum InstallationField: String, CaseIterable, Sendable {
    case capacity = "battery.usable_kwh"
    case minimum = "battery.min_reserve_soc"
    case night = "battery.night_reserve_kwh"
    case peak = "site.kwp"
    case tilt = "site.tilt"
    case azimuth = "site.azimuth"

    public var unit: String {
        switch self {
        case .capacity, .night: "kWh"
        case .minimum: "%"
        case .peak: "kWp"
        case .tilt, .azimuth: "°"
        }
    }

    public var limits: ClosedRange<Double> {
        switch self {
        case .capacity: 1...50
        case .minimum: 5...50
        case .night: 0...20
        case .peak: 0.5...30
        case .tilt: 0...90
        case .azimuth: -180...180
        }
    }

    public func parse(_ text: String) -> Double? {
        let input = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: ",", with: ".").replacingOccurrences(of: "−", with: "-")
        guard input.allSatisfy({ "-0123456789.".contains($0) }),
              let value = Double(input), limits.contains(value) else { return nil }
        return value
    }
}

public enum InstallationPage: String, CaseIterable, Sendable {
    case battery, meters, solar, notifications

    public var primary: [InstallationField] {
        switch self {
        case .battery: [.capacity, .minimum]
        case .solar: [.peak]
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
    public let addresses: [String: String]
    public let extraTowers: [String]
    public let latitude: Double?
    public let longitude: Double?
    public let matchesDefaultLocation: Bool
    public let provider: String?
    public private(set) var numbers: [InstallationField: Double]
    public private(set) var edits: [InstallationField: String] = [:]

    init(values: [String: JSONValue], defaults: [String: JSONValue], access: Access) {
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
    }

    public func canEdit(_ field: InstallationField, winter: Bool) -> Bool {
        access != .readOnly && numbers[field] != nil && !(field == .night && winter)
    }

    public mutating func edit(_ field: InstallationField, text: String, winter: Bool) {
        guard canEdit(field, winter: winter) else { return }
        edits[field] = text
    }

    public func dirty(_ page: InstallationPage) -> Bool {
        (page.primary + page.advanced).contains { field in
            guard let text = edits[field] else { return false }
            return field.parse(text) != numbers[field]
        }
    }

    /// nil means a field is invalid or has become locked since editing began.
    public func changes(for page: InstallationPage, winter: Bool) -> [String: JSONValue]? {
        var result = [String: JSONValue]()
        for field in page.primary + page.advanced {
            guard let input = edits[field] else { continue }
            guard let number = field.parse(input) else { return nil }
            if number == numbers[field] { continue }
            guard canEdit(field, winter: winter) else { return nil }
            result[field.rawValue] = .number(number)
        }
        return result
    }

    public mutating func discard(_ page: InstallationPage) {
        for field in page.primary + page.advanced { edits[field] = nil }
    }

    public mutating func accept(_ saved: [String: JSONValue], for page: InstallationPage) {
        for field in page.primary + page.advanced {
            if let value = saved[field.rawValue]?.number { numbers[field] = value }
        }
        discard(page)
    }

    public static let demo = InstallationSettings(values: [
        "battery.indevolt_ip": .string("192.0.2.20"), "battery.indevolt_ips_extra": .string("192.0.2.21"),
        "battery.indevolt_port": .number(8080), "battery.usable_kwh": .number(10.8),
        "battery.min_reserve_soc": .number(10), "battery.night_reserve_kwh": .number(2),
        "meters.p1_ip": .string("192.0.2.10"), "meters.solar_ip": .string("192.0.2.11"),
        "meters.car_ip": .string("192.0.2.12"), "site.lat": .number(52.37), "site.lon": .number(4.89),
        "site.kwp": .number(3.9), "site.tilt": .number(35), "site.azimuth": .number(5),
        "solar.forecast_provider": .string("solcast")
    ], defaults: [:], access: .operate)
}
