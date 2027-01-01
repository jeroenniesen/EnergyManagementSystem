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
        public let credential_error: Bool?
    }
    public let devices: [Device]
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
    }
    public let options: [Option]?
    public let confirm: Bool?
    public let watts, kwh: Double?
}

public struct PlugDraft: Encodable, Sendable {
    public var platform: String
    public var id, name, kind, room, parent: String
    public var action = ""
    public init(_ device: PlugReport.Device? = nil) {
        platform = device?.platform ?? "homewizard"
        id = device?.id ?? ""
        name = device?.name ?? ""
        kind = device?.kind ?? "other"
        room = device?.room ?? ""
        parent = device?.parent ?? ""
    }
}
