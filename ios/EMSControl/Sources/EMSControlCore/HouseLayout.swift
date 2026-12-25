import Foundation

public struct HouseNode: Codable, Identifiable, Equatable, Sendable {
    public var id: String
    public var kind: String
    public var name = ""
    public var location = ""
    public var parent: String
    public var phase = "unknown"
    public var limits: [String:Int] = [:]
    public var source = ""
    public var witness = ""
    public var scope = ""
    public var balancing = false
    public var external = false
    public var group = false

    public init(kind: String, parent: String, id: String = UUID().uuidString, source: String = "") {
        self.id = id
        self.kind = kind
        self.parent = parent
        self.source = source
    }
}

public struct HouseLayout: Codable, Equatable, Sendable {
    public var nodes: [HouseNode]
    public var heating = "unknown"
    public var water = "unknown"
    public var comfort = ""

    public init(nodes: [HouseNode] = []) { self.nodes = nodes }

    public func ancestors(_ node: HouseNode) -> [HouseNode] {
        var path = [HouseNode]()
        var key = node.parent
        while let parent = nodes.first(where: { $0.id == key }), !path.contains(parent) {
            path.append(parent)
            key = parent.parent
        }
        return path
    }

    public func parents(_ node: HouseNode) -> [HouseNode] {
        nodes.filter { ["grid", "meter"].contains($0.kind) && $0.id != node.id
            && !ancestors($0).contains(where: { $0.id == node.id }) }
    }

    public mutating func move(_ node: HouseNode, to id: String) {
        guard let i = nodes.firstIndex(where: { $0.id == node.id }),
              parents(nodes[i]).contains(where: { $0.id == id }) else { return }
        nodes[i].parent = id
        for j in nodes.indices {
            let scope = nodes[j].scope
            if !scope.isEmpty && !ancestors(nodes[j]).contains(where: { $0.id == scope }) {
                nodes[j].scope = ""
            }
        }
    }

    public var ordered: [HouseNode] {
        var result = [HouseNode]()
        func appendChildren(_ id: String) {
            for node in nodes where node.parent == id && !result.contains(node) {
                result.append(node)
                appendChildren(node.id)
            }
        }
        appendChildren("")
        return result
    }
}

public enum HouseAction: String, Codable, Sendable {
    case draft, preview, discard, activate
}

public struct HouseAppearance: Codable, Equatable, Sendable {
    public let revision: Int
    public let code: String
}

public struct InstallationJourney: Codable, Equatable, Sendable {
    public var revision = 0
    public var step = "choose"
    public var kinds = ["p1"]
    public init() {}
}

public struct HouseSnapshot: Decodable, Sendable {
    public struct Report: Decodable, Sendable {
        public struct Issue: Decodable, Sendable {
            public let node: String
            public let code: String
        }
        public var issues: [Issue] = []
        public var residual: [String: Int] = [:]
        public struct Suggestion: Decodable, Sendable {
            public let node: String
            public let parent: String
        }
        public var total: Int?
        public var suggestion: Suggestion?
    }
    public var layout: HouseLayout
    public var active: HouseLayout?
    public var draft: Bool
    public var revision: Int
    public var appearance: HouseAppearance?
    public var journey: InstallationJourney?
    public var editable: Bool
    public var fuse: String
    public var at: String?
    public struct Peblar: Decodable, Sendable {
        public let source: String
        public let revision: Int?
        public let ip: String?
        public let state: String?
    }
    public var peblar: Peblar?
    public var charger: String?
    public var power: [String: Int]
    public var labels: [String: String]
    public var report: Report

    public static var demo: Self {
        var car = HouseNode(kind: "charger", parent: "garage", id: "car", source: "ev")
        car.name = "Peblar Business"
        car.witness = "charger"
        car.balancing = true
        car.scope = "grid"
        var garage = HouseNode(kind: "meter", parent: "grid", id: "garage", source: "meter")
        garage.name = "Garage"
        var plan = HouseLayout(nodes: [
            HouseNode(kind: "grid", parent: "", id: "grid", source: "grid"),
            garage, car, HouseNode(kind: "heat", parent: "grid", id: "heat", source: "pump"),
            HouseNode(kind: "battery", parent: "grid", id: "battery", source: "battery"),
            HouseNode(kind: "solar", parent: "grid", id: "solar", source: "solar")
        ])
        plan.heating = "pump"
        return Self(layout: plan, active: plan, draft: false, revision: 0, editable: true,
                    fuse: "3x25", peblar: Peblar(source: "demo", revision: nil, ip: nil, state: nil),
                    charger: car.name,
                    power: ["grid":7000, "meter":4000, "ev":3600, "charger":3600,
                            "pump":2000, "solar":0, "battery":0],
                    labels: ["meter":"HomeWizard kWh", "pump":"kWh"],
                    report: Report(residual:["grid":1000,"garage":400], total:7000))
    }

    // The demo uses local fixtures only. A real home always receives the server's assessment.
    public mutating func demoChange(_ action: HouseAction, to proposal: HouseLayout) {
        layout = action == .discard ? active ?? Self.demo.layout : proposal
        report = Report()
        var used = Set<String>()
        for n in layout.nodes {
            for source in [n.source,n.witness] where !source.isEmpty && !used.insert(source).inserted {
                report.issues.append(.init(node:n.id,code:"duplicate"))
            }
            if power[n.source] == nil && !(n.source.isEmpty && ["heat","load"].contains(n.kind)) {
                report.issues.append(.init(node:n.id,code:"missing"))
            }
            if n.balancing && n.scope.isEmpty { report.issues.append(.init(node:n.id,code:"scope")) }
        }
        for n in layout.nodes where n.kind == "grid" || n.kind == "meter" {
            guard let reading = power[n.source] else { continue }
            let diff = reading - layout.nodes.filter { $0.parent == n.id }.reduce(0) { $0 + (power[$1.source] ?? 0) }
            report.residual[n.id] = diff
            if diff < -50 { report.issues.append(.init(node:n.id,code:"overlap")) }
        }
        if report.issues.count == 1, report.issues.first?.code == "overlap",
           let car = layout.nodes.first(where: { $0.id == "car" && $0.parent == "grid" }),
           let garage = layout.nodes.first(where: { $0.id == "garage" && $0.parent == "grid" }),
           let w = power[car.source], let remaining = report.residual[garage.id], w <= remaining {
            report.suggestion = .init(node:car.id, parent:garage.id)
        }
        if report.issues.isEmpty { report.total = power["grid"] }
        if action == .activate && report.issues.isEmpty { active = layout }
        if action != .preview { draft = action == .draft }
    }
}

public struct ChargerReview: Decodable, Sendable {
    public let proof, fuse, primary, scope: String
    public let phases, limitMa, powerW: Int
    public let circuitA: Double?
    public let balance, ev: Bool
    public let conflict: String?
}

public struct BatteryReview: Decodable, Sendable {
    public struct Tower: Decodable, Sendable {
        public let ip: String
        public let role: String?
        public let capacityKwh, socPct, chargeW, acLimitW, outputW, backupSoc: Double?
        public let meterConnected: Bool?
    }
    public struct Settings: Decodable, Sendable {
        public let usableKwh, maxChargeW, maxDischargeW, minReserveSoc: Double?
    }
    public let towers: [Tower]
    public let totalKwh: Double?
    public let ems: Settings

    public static var demo: Self {
        Self(towers: [Tower(ip: "192.0.2.20", role: "none", capacityKwh: 5.4, socPct: 60,
                            chargeW: 2000, acLimitW: 1600, outputW: 2000, backupSoc: 10,
                            meterConnected: true)],
             totalKwh: 5.4, ems: Settings(usableKwh: 5.4, maxChargeW: 1600,
                                         maxDischargeW: 1600, minReserveSoc: 5))
    }
}

public struct MeterReview: Decodable, Sendable {
    public let model, source: String
    public let watts: Int
}

public struct HomeDiscovery: Decodable, Sendable {
    public struct Device: Decodable, Sendable {
        public let kind, ip, brand, model, detail: String
        public let needsLocalApi: Bool?
    }
    public let devices: [Device]
}
