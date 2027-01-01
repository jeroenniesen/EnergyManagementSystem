import Foundation

/// Every device EMS reads, from `GET /api/devices`. The server names and translates each reading,
/// so a new device or reading needs no app update.
public struct DeviceOverview: Decodable, Sendable {
    public struct Words: Decodable, Sendable, Equatable {
        public let nl, en: String
    }

    public struct Entity: Decodable, Identifiable, Sendable {
        public let key: String
        public let name: Words
        public let unit: String
        public let extra: Bool
        public let value: Double?
        public let text: Words?
        public let estimated: Bool
        public let state: String
        public let at: String?
        public var id: String { key }
        public var isMissing: Bool { state == "missing" }
    }

    public struct Option: Decodable, Identifiable, Sendable {
        public let key: String
        public let name: Words
        public var id: String { key }
    }

    public struct Setting: Decodable, Identifiable, Sendable {
        public let key: String
        public let name: Words
        public let value: String
        public let options: [Option]
        /// The value that needs a second tap. Empty when none does.
        public let confirm: String
        public let allowed: Bool
        public var id: String { key }
    }

    public struct Action: Decodable, Identifiable, Sendable {
        public let key: String
        public let name: Words
        public let confirm, allowed: Bool
        public var id: String { key }
    }

    public struct Device: Decodable, Identifiable, Sendable {
        public let id, kind, brand, model, room, state: String
        public let name: Words
        public let entities: [Entity]
        public let parts: [Device]
        public let settings: [Setting]
        public let actions: [Action]
        public let plug, purpose: String?
        public let accessLost: Bool?
        public var main: [Entity] { entities.filter { !$0.extra } }
        public var more: [Entity] { entities.filter(\.extra) }
        /// What matters now. Totals have no room for their name in a list.
        public var summary: [Entity] {
            main.filter { ["soc", "state", "power"].contains($0.key) && !$0.isMissing }
        }
        /// When the newest reading came in.
        public var lastReading: Date? {
            let parser = ISO8601DateFormatter()
            // Python may add microseconds, which this parser does not take.
            return entities.compactMap(\.at).compactMap {
                parser.date(from: $0.replacingOccurrences(of: "\\.\\d+", with: "", options: .regularExpression))
            }.max()
        }
        /// Nil when the plug does not say whether it is on.
        public var isOn: Bool? {
            switch entities.first(where: { $0.key == "switch" && $0.state == "fresh" })?.text?.en {
            case "On": true
            case "Off": false
            default: nil
            }
        }
        /// Only the actions that change something.
        public var offered: [Action] {
            actions.filter {
                $0.allowed && !(isOn == true && $0.key == "turn_on") && !(isOn == false && $0.key == "turn_off")
            }
        }
        public var isSmall: Bool { kind == "plug" || kind == "appliance" }
    }

    public struct SourceChange: Decodable, Identifiable, Sendable {
        public let role: String
        public let active, saved: [Words]
        public var id: String { role }
    }

    public let sourceChanges: [SourceChange]?
    public let demo, editable, appliancesPending: Bool
    public let devices: [Device]
}

/// Which way the power goes. A minus sign means something else for each device.
public enum PowerDirection: Sendable, Equatable {
    case importing, exporting, charging, discharging

    public init?(kind: String, watts: Double?) {
        guard let watts, abs(watts) >= 1 else { return nil }
        switch kind {
        case "grid": self = watts > 0 ? .importing : .exporting
        case "battery", "tower": self = watts > 0 ? .discharging : .charging
        default: return nil
        }
    }
}

/// Why EMS refused a tap on a plug, such as `locked`.
public struct PlugRefusal: Error, Decodable, Sendable {
    public let detail: String
}

/// One tap on a plug: an action, or a setting that lives in the plug itself.
public struct PlugCommand: Encodable, Sendable {
    public let id: String
    public var action = ""
    public var setting = ""
    public var value = ""
    public var confirm = false

    public init(id: String, action: String, confirm: Bool) {
        self.id = id
        self.action = action
        self.confirm = confirm
    }

    public init(id: String, setting: String, value: String, confirm: Bool) {
        self.id = id
        self.setting = setting
        self.value = value
        self.confirm = confirm
    }
}
