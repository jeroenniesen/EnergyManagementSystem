import XCTest
@testable import EMSControlCore

final class EnergyFlowTests: XCTestCase {
    func testBatteryReadingsPreserveTenthsWithoutCrossingATarget() {
        let en = Locale(identifier: "en_US")
        XCTAssertEqual(EnergyFlow.batteryPercent(77.8, locale: en), "77.8%")
        XCTAssertEqual(EnergyFlow.batteryPercent(79.99, locale: en), "79.9%")
        XCTAssertEqual(EnergyFlow.batteryPercent(80, locale: en), "80%")
        XCTAssertEqual(EnergyFlow.batteryPercent(77.9, locale: Locale(identifier: "nl_NL")), "77,9%")
        for value: Double? in [nil, .nan, -1, 101] {
            XCTAssertEqual(EnergyFlow.batteryPercent(value), "—")
        }
    }

    func testWireKeepsPositionWhenSpeedChangesOrDirectionReverses() {
        var pulse = EnergyFlow.Pulse()
        let t = 813_000_000.0
        pulse.update(watts: -500, at: t)
        let first = pulse.offset(at: t + 0.25)
        XCTAssertGreaterThan(first, 0)
        pulse.update(watts: -3000, at: t + 0.25)
        XCTAssertEqual(pulse.offset(at: t + 0.25), first)
        let second = pulse.offset(at: t + 0.5)
        XCTAssertGreaterThan(second - first, first)
        pulse.update(watts: 1000, at: t + 0.5)
        XCTAssertEqual(pulse.offset(at: t + 0.5), second)
        XCTAssertLessThan(pulse.offset(at: t + 0.75), second)
        pulse.update(watts: 0, at: t + 0.75)
        XCTAssertEqual(pulse.offset(at: t + 0.75), pulse.offset(at: t + 3600))
    }

    func testOnlySuggestUsingSurplusFromSolar() {
        func flow(_ grid: Double, _ battery: Double, _ fresh: FreshnessSnapshot = .empty) -> EnergyFlow {
            let status = StatusSnapshot(dryRun: true, devMode: "mock", socPct: 60, gridPowerW: grid,
                                        solarPowerW: 2500, batteryPowerW: battery, houseLoadW: 1100, nonEvLoadW: 1100)
            return EnergyFlow(status: status, freshness: fresh)
        }
        XCTAssertTrue(flow(-1200, -200).exportingSolar)
        XCTAssertFalse(flow(-1600, 200).exportingSolar)
        XCTAssertFalse(flow(1200, 0).exportingSolar)
        XCTAssertFalse(flow(-1200, -200, .init(values: ["battery": "stale"])).exportingSolar)
    }

    func testForecastCoverageKeepsMissingBatteryErrorUnknown() throws {
        let data = Data(#"{"slots":96,"matched":1,"battery_samples":0,"tip":"coverage","expected_home":0.5}"#.utf8)
        let check = try JSONDecoder.ems.decode(WeekCheck.self, from: data)
        XCTAssertEqual(check.expectedHome, 0.5)
        XCTAssertNil(check.batteryError)
    }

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

    func testHouseUsesStartOfQuarterCharge() throws {
        let data = Data(#"""
        {"window":"next","now":"2026-12-17T14:02:00Z","currentSocPct":42,"recent":[],"slots":[
          {"start":"2026-12-17T14:00:00Z","socPct":49,"gridW":4000,"solarW":0,"batteryW":-3500,"loadW":500,"action":"grid_charge"},
          {"start":"2026-12-17T14:15:00Z","socPct":57,"gridW":4000,"solarW":0,"batteryW":-3500,"loadW":500,"action":"grid_charge"},
          {"start":"2026-12-17T14:45:00Z","socPct":70,"gridW":4000,"solarW":0,"batteryW":-3500,"loadW":500,"action":"grid_charge"}
        ]}
        """#.utf8)
        let story = try JSONDecoder().decode(EnergyStorySnapshot.self, from: data)
        XCTAssertEqual(EnergyFlow.frames(story).map { $0.soc }, [42, 49, nil])
    }

    func testPlanStepsRequireExactTimeSourceAndAction() throws {
        let story = try DemoDataStore().dashboardSnapshot().energyStory
        let frames = EnergyFlow.frames(story)
        let measured = try XCTUnwrap(frames.first(where: { $0.measured }))
        let forecast = try XCTUnwrap(frames.first(where: { !$0.measured }))
        XCTAssertTrue(EnergyFlow.Step.recorded(measured.time).matches(measured))
        XCTAssertFalse(EnergyFlow.Step.recorded(forecast.time).matches(forecast))
        XCTAssertFalse(EnergyFlow.Step.target(measured.time).matches(measured))
        XCTAssertTrue(EnergyFlow.Step.target(forecast.time).matches(forecast))
        XCTAssertFalse(EnergyFlow.Step.planned(forecast.time..<forecast.time.addingTimeInterval(60), action: "wrong").matches(forecast))
        let start = forecast.time.addingTimeInterval(-60)
        let interval = start..<forecast.time.addingTimeInterval(60)
        let ongoing = EnergyFlow.Step.planned(interval, action: forecast.action)
        XCTAssertFalse(ongoing.matches(forecast))
        XCTAssertTrue(ongoing.contains(forecast))
        XCTAssertFalse(EnergyFlow.Step.planned(start..<forecast.time, action: forecast.action).contains(forecast))
        XCTAssertFalse(EnergyFlow.Step.planned(measured.time..<measured.time.addingTimeInterval(60), action: measured.action).matches(measured))
        let blocks = DemoDataStore.houseActions(story)
        XCTAssertEqual(blocks.count, 3)
        for block in blocks {
            let time = try XCTUnwrap(ISOTimestamp.parse(block.start))
            let end = try XCTUnwrap(ISOTimestamp.parse(block.end))
            XCTAssertTrue(frames.contains(where: EnergyFlow.Step.planned(time..<end, action: block.action).matches))
        }
        for frame in frames {
            XCTAssertEqual(EnergyFlow.Step.charging(frame.time).matches(frame),
                           !frame.measured && (frame.flow.battery ?? 0) > 0)
        }
    }

    func testPreviewRingUsesGoalCurveOnlyForMatchingForecast() throws {
        let frames = EnergyFlow.frames(try DemoDataStore().dashboardSnapshot().energyStory)
        let forecast = try XCTUnwrap(frames.first(where: { !$0.measured }))
        let recorded = try XCTUnwrap(frames.first(where: { $0.measured }))
        let stamp = ISO8601DateFormatter()
        let deadline = stamp.string(from: forecast.time)
        let goal = ChargeGoal(targetSocPct: 91, deadline: deadline, chargeStart: nil, readyAt: nil,
                              state: "planned", points: [.init(ts: deadline, socPct: 91),
                                                        .init(ts: stamp.string(from: recorded.time), socPct: 90)])
        XCTAssertEqual(forecast.batteryLevel(goal: goal), 91)
        XCTAssertEqual(recorded.batteryLevel(goal: goal), recorded.soc)
        XCTAssertEqual(forecast.batteryLevel(goal: nil), forecast.soc)
    }
}
