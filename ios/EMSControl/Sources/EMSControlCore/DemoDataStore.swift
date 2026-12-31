import Foundation

public struct DemoDataStore {
    private let bundle: Bundle

    public init(bundle: Bundle? = nil) {
        self.bundle = bundle ?? Self.defaultBundle
    }

    public func dashboardSnapshot() throws -> MobileDashboardSnapshot {
        var snapshot: MobileDashboardSnapshot
        do {
            snapshot = try decode(MobileDashboardSnapshot.self, resource: "demo-dashboard")
        } catch {
            snapshot = try MobileDashboardSnapshot(legacy: decode(DashboardSnapshot.self, resource: "demo-dashboard"))
        }
        if snapshot.batteryPlan.graph.forecastSoc.isEmpty {
            snapshot.batteryPlan = BatteryPlanSnapshot.demoScenarios[0]
        }
        #if targetEnvironment(simulator)
        if ProcessInfo.processInfo.arguments.contains("-UITestAdviceOff") {
            snapshot.carPlan = .empty
        }
        if let fixture = ProcessInfo.processInfo.environment["EMS_UI_CAR_TRIAL"] {
            snapshot.carPlan.parallel = try JSONDecoder.ems.decode(CarComparison.self, from: Data(fixture.utf8))
            snapshot.carPlan.installationCheck?.receivedAt = Date()
        }
        #endif
        return snapshot
    }

    // The sample plan graph and the sample house use different dates. Drive
    // the demo timeline from the house's own slots, never from a nearby date.
    public static func houseActions(_ story: EnergyStorySnapshot) -> [BatteryPlanActionBlock] {
        let slots = story.slots
        var blocks: [BatteryPlanActionBlock] = []
        guard var first = slots.first else { return [] }
        for slot in slots.dropFirst() where slot.action != first.action {
            blocks.append(.init(start: first.start, end: slot.start, action: first.action))
            first = slot
            if blocks.count == 3 { break }
        }
        return blocks
    }

    public func faq() throws -> FAQResponse {
        try decode(FAQResponse.self, resource: "demo-faq")
    }

    public func explainerStatus() throws -> ExplainerStatus {
        try decode(ExplainerStatus.self, resource: "demo-explainer")
    }

    public func chatResponse() throws -> ChatResponse {
        try decode(ChatResponse.self, resource: "demo-chat")
    }

    private func decode<T: Decodable>(_ type: T.Type, resource: String) throws -> T {
        guard let url = bundle.url(forResource: resource, withExtension: "json")
            ?? bundle.url(forResource: resource, withExtension: "json", subdirectory: "Resources") else {
            throw CocoaError(.fileNoSuchFile)
        }
        return try JSONDecoder.ems.decode(type, from: Data(contentsOf: url))
    }
}

private extension DemoDataStore {
    static var defaultBundle: Bundle {
#if SWIFT_PACKAGE
        .module
#else
        let frameworkBundle = Bundle(for: BundleToken.self)
        if frameworkBundle.url(forResource: "demo-dashboard", withExtension: "json") != nil {
            return frameworkBundle
        }
        return .main
#endif
    }
}

private final class BundleToken {}
