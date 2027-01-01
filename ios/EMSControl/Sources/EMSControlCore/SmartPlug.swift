import Foundation

public enum PlugPeriod: String, CaseIterable, Sendable {
    case now, day, week, month, year
}

public struct PlugReport: Decodable, Sendable {
    public struct Kind: Decodable, Identifiable, Sendable {
        public let id, nl, en: String
    }
    public struct Parent: Decodable, Identifiable, Sendable {
        public let id, name: String
    }
    public struct Bucket: Decodable, Sendable {
        public let label: String
        public let value: Double
    }
    public struct Device: Decodable, Identifiable, Sendable {
        public let id, name, platform, kind, room, parent: String
        public let watts, value, cost: Double?
        public let estimated, partial, offline: Bool
        public let series: [Bucket]
        public let credentialError: Bool?
        // Absent on an older EMS.
        public let purpose: String?
        public let switching: Bool?
        public let archived: Bool?
    }
    public let devices: [Device]
    /// Plugs that measure the car or solar panels. Absent on an older EMS.
    public let others: [Device]?
    public let parents: [Parent]
    public let kinds: [Kind]
    public let house, other: Double?
    public let editable, conflict: Bool
}

public struct PlugReply: Decodable, Sendable {
    public struct Option: Decodable, Identifiable, Sendable {
        public let id, name: String
        public let watts, kwh: Double?
        public let used, usable: Bool
        public let linked: String?
    }
    public let options: [Option]?
    public let confirm: Bool?
    public let password: Bool?
    public let restartRequired: Bool?
    public let watts, kwh: Double?
}

public struct PlugDraft: Encodable, Sendable {
    public var platform: String
    public var id, name, kind, room, parent: String
    public var action = ""
    // Only sent when set, because an older EMS refuses fields it does not know.
    public var password: String?
    public var purpose: String?
    public var switching: Bool?
    public var target: String?
    public var keep_history: Bool?
    public init(_ device: PlugReport.Device? = nil) {
        platform = device?.platform ?? "homewizard"
        id = device?.id ?? ""
        name = device?.name ?? ""
        kind = device?.kind ?? "other"
        room = device?.room ?? ""
        parent = device?.parent ?? ""
        purpose = device?.purpose
        switching = device?.switching
    }
}
