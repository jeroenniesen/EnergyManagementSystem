import Foundation
import XCTest
@testable import EMSControlCore

final class DayLayoutTests: XCTestCase {
    func testPreferencesAreRestorableAndTolerateUnknownValues() {
        var layout = DayLayout("-advice,unknown,advice")
        XCTAssertEqual(layout.order, [.advice, .summary, .decisions, .savings])
        XCTAssertEqual(layout.hidden, [.advice])
        layout.setVisible(.advice, visible: true)
        layout.move(.summary, by: -1)
        layout.move(.summary, by: -1)
        XCTAssertEqual(layout.order.first, .summary)
        XCTAssertEqual(DayLayout(layout.stored), layout)
        XCTAssertTrue(layout.hidden.isEmpty)
    }

    func testTimelinePlacementHonorsHiddenAndReorderedCards() {
        var layout = DayLayout()
        XCTAssertTrue(layout.decisionsAtHome)
        layout.move(.decisions, by: 1)
        XCTAssertFalse(DayLayout(layout.stored).decisionsAtHome)
        layout.move(.decisions, by: -1)
        layout.setVisible(.decisions, visible: false)
        XCTAssertFalse(DayLayout(layout.stored).decisionsAtHome)
        XCTAssertFalse(DayLayout("summary,decisions,advice,savings").decisionsAtHome)
    }

    func testSolarComparisonHandlesRealZeroAndOlderServers() throws {
        let data = Data(#"{"matched_solar":{"samples":3,"actual_kwh":0,"forecast_kwh":0.45}}"#.utf8)
        let result = try JSONDecoder.ems.decode(StoryRecentReview.self, from: data)
        XCTAssertEqual(result.matchedSolar?.actualKwh, 0)
        XCTAssertEqual(result.matchedSolar?.forecastKwh, 0.45)
        XCTAssertNil(try JSONDecoder.ems.decode(StoryRecentReview.self, from: Data("{}".utf8)).matchedSolar)
    }

    func testOnlyValidFuturePlanSteps() throws {
        let now = try XCTUnwrap(ISOTimestamp.parse("2026-06-05T10:00:00Z"))
        let steps = ["15", "10", "xx", "12", "11"].map {
            BatteryPlanActionBlock(start: "2026-06-05T\($0):00:00Z", end: "2026-06-05T14:00:00Z", action: "hold")
        }
        let graph = BatteryPlanGraph(forecastSoc: [], actualSoc: [], reserveLine: [], targetLine: [],
                                     plannedActions: steps, priceWindows: [], solar: [])
        func plan(_ status: String) -> BatteryPlanSnapshot {
            BatteryPlanSnapshot(status: status, summary: "", currentAction: "hold", currentReason: "",
                                windowStart: "", windowEnd: "", currentSocPct: nil, reserveSocPct: 10,
                                targetSocPct: nil, targetDeadline: nil, deviation: .init(status: "ok", message: ""),
                                warnings: [], graph: graph)
        }
        XCTAssertEqual(plan("on_track").nextActions(after: now), [steps[4], steps[3]])
        XCTAssertTrue(plan("data_stale").nextActions(after: now).isEmpty)
    }
}
