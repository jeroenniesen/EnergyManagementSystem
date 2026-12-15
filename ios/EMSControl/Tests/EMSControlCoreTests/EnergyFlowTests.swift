import XCTest
@testable import EMSControlCore

final class EnergyFlowTests: XCTestCase {
    func testMeterSignsAndVehicleSplit() throws {
        let demo = try DemoDataStore().dashboardSnapshot()
        let flow = EnergyFlow(status: demo.status, freshness: demo.freshness)
        XCTAssertEqual(flow.solar, -1450)
        XCTAssertEqual(flow.grid, 320)
        XCTAssertEqual(flow.battery, 280)
        XCTAssertEqual(flow.car, 0)
        XCTAssertEqual(flow.home, 850)
        let status = StatusSnapshot(dryRun: true, devMode: "mock", socPct: 60, gridPowerW: 9000,
                                    solarPowerW: 0, batteryPowerW: 800, houseLoadW: 9800, nonEvLoadW: 800)
        let evening = EnergyFlow(status: status, freshness: .empty)
        XCTAssertEqual(evening.grid, -9000)
        XCTAssertEqual(evening.battery, -800)
        XCTAssertEqual(evening.car, 9000)
        XCTAssertEqual(evening.home, 800)
        let partial = EnergyFlow(status: status, freshness: .init(values: ["ev": "missing"]))
        XCTAssertNil(partial.car)
        XCTAssertEqual(partial.home, 9800)
        let stale = EnergyFlow(status: status, freshness: .init(values: ["battery": "stale"]))
        XCTAssertNil(stale.battery)
        XCTAssertNil(stale.home)
        XCTAssertNil(stale.car)
    }

    func testFramesUseActualTimestampsAndCombinedDemand() throws {
        let story = try DemoDataStore().dashboardSnapshot().energyStory
        let frames = EnergyFlow.frames(story)
        XCTAssertGreaterThan(frames.count, 1)
        XCTAssertTrue(zip(frames, frames.dropFirst()).allSatisfy { $0.time < $1.time })
        XCTAssertTrue(frames.allSatisfy { $0.flow.car == nil })
        for slot in story.recent + story.slots {
            XCTAssertEqual(slot.gridW + slot.solarW + slot.batteryW, slot.loadW, accuracy: 0.2)
        }
        XCTAssertEqual(EnergyFlow.frames(.empty), [])
    }
}
