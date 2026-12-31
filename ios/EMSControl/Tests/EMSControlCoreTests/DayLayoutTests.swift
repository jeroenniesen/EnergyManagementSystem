import Foundation
import XCTest
@testable import EMSControlCore

final class DayLayoutTests: XCTestCase {
    func testBatterySourceHasPriorityOverDisplayLabel() throws {
        let manual = try JSONDecoder.ems.decode(CarSoc.self, from: Data(#"{"source":"manual","source_label":"Manual"}"#.utf8))
        let auto = try JSONDecoder.ems.decode(CarSoc.self, from: Data(#"{"source":"tibber","estimated":false}"#.utf8))
        XCTAssertTrue(manual.isEstimate)
        XCTAssertFalse(auto.isEstimate)
    }

    func testPlanGroupsOnlyConsecutiveChoicesWithoutLosingTheirPreviews() throws {
        let intervals = [("16:15", "17:00"), ("17:00", "21:00"), ("21:00", "21:45"),
                         ("21:45", "22:00"), ("22:15", "22:30"), ("22:30", "23:00")]
        let events = intervals.map { start, end in
            """
            {"at":"2026-12-19T\(start):00Z","until":"2026-12-19T\(end):00Z","date":"2026-12-19",
             "time":"\(start)","day":"Sat","end":"\(end)","title":"House","why":"Stored energy",
             "action":"\(start == "22:30" ? "hold" : "home_supply")","house_w":800,"solar_w":0,"car_w":0}
            """
        }.joined(separator: ",")
        let json = """
        {"mode":"home","title":"Home","detail":"Trial","low_risk":false,"events":[\(events)]}
        """
        let plan = try JSONDecoder.ems.decode(HouseholdPlan.Option.self, from: Data(json.utf8))
        let periods = plan.periods(on: "2026-12-19")
        XCTAssertEqual(periods.map { $0.moments.count }, [4, 1, 1])
        XCTAssertEqual(periods.flatMap(\.moments).map(\.at), plan.events.map(\.at))
        XCTAssertEqual(plan.selection(periods[0].moments[2].id)?.time, "21:00")
        XCTAssertTrue(plan.periods(on: "2026-12-20").isEmpty)
    }

    func testOutlookKeepsSelectionAfterIntervalsMerge() throws {
        let json = """
        {"mode":"economic","title":"Smart","detail":"Trial","low_risk":false,
         "outlook":{"title":"Trial","note":"Friday","source":"Low","assumptions":"Home",
                    "days":{"2027-01-02":{"solar":2,"grid":1,"cost":0.55}}},
         "events":[{"at":"2027-01-01T22:00:00Z","date":"2027-01-01","time":"23:00","day":"Fri",
         "end":"00:00","title":"Home","why":"Home","action":"hold","house_w":700,"solar_w":0,"car_w":0},
         {"at":"2027-01-01T23:00:00Z","until":"2027-01-02T01:00:00Z","date":"2027-01-02",
         "time":"00:00","day":"Sat","end":"02:00","title":"Car","why":"Test","action":"car_grid",
         "levels":{"2027-01-02T00:15:00+00:00":{"home":42,"car":64}},
         "house_w":700,"solar_w":0,"car_w":3000}]}
        """
        let plan = try JSONDecoder.ems.decode(HouseholdPlan.Option.self, from: Data(json.utf8))
        XCTAssertEqual(plan.selection("2027-01-02T00:15:00Z")?.day, "Sat")
        XCTAssertEqual(plan.events.last?.levels(at: "2027-01-02T00:15:00Z")?.home, 42)
        XCTAssertNil(plan.events.last?.levels(at: "2027-01-02T00:16:00Z"))
        XCTAssertEqual(plan.outlook?.days["2027-01-02"]?.total, 3)
    }

    func testReviewIsOptionalAndIndependentOfRecordedHistory() throws {
        func decode(_ review: String) throws -> BatteryDay {
            let json = """
            {"date":"2026-12-18","duration":1440,"points":[],"events":[],"review":\(review)}
            """
            return try JSONDecoder.ems.decode(BatteryDay.self, from: Data(json.utf8))
        }
        let day = try decode("""
        {"summary":"Gisteren","note":"Schatting","coverage":"96",
         "details":[{"kind":"profile","title":"Profiel","text":"Proef"}],"metrics":{"slots":96}}
        """)
        XCTAssertEqual(day.review?.details.first?.kind, "profile")
        XCTAssertNil(try decode(#"{"details":1}"#).review)
        XCTAssertNil(BatteryDay.demo(yesterday: false, dutch: true).review)
    }

    func testOptionalTrialUsesHostKeysAndFailsIndependently() throws {
        func decode(_ trial: String) throws -> BatteryDay {
            let json = """
            {"date":"2026-12-18","duration":1440,"points":[],"events":[],"household":\(trial)}
            """
            return try JSONDecoder.ems.decode(BatteryDay.self, from: Data(json.utf8))
        }
        let day = try decode("""
        {"as_of":"2026-12-18T12:00:00+00:00","provisional":false,"home_target":45,
         "plans":[{"mode":"economic","title":"Slim combineren","detail":"Proef","low_risk":false,
         "solar_kwh":1,"events":[{"at":"2026-12-18T12:15:00+00:00","day":"vr 18","date":"2026-12-18",
         "time":"13:15","end":"vr 18 · 13:30","action":"car_solar","title":"Auto op zon","why":"Zon over",
         "house_w":1000,"solar_w":5000,"battery_w":0,"car_w":4000,"home_pct":40,"car_end":55}]}]}
        """)
        let trial = try XCTUnwrap(day.household)
        XCTAssertEqual(trial.plans.first?.events.first?.carEnd, 55)
        XCTAssertEqual(trial.plans.first?.solarKwh, 1)
        let stamp = try XCTUnwrap(ISOTimestamp.parse("2026-12-18T12:00:00Z"))
        XCTAssertTrue(trial.fresh(at: stamp))
        XCTAssertFalse(trial.fresh(at: stamp.addingTimeInterval(600)))
        XCTAssertNil(try decode(#"{"plans":false}"#).household)
    }

    func testHouseholdTrialDoesNotChangeTheMeasuredDay() throws {
        let plan = try XCTUnwrap(BatteryDay.demo(yesterday: false, dutch: true).household)
        XCTAssertTrue(plan.usable)
        let option = try XCTUnwrap(plan.plans.first)
        XCTAssertEqual(option.days.count, 1)
        let initial = try XCTUnwrap(option.selection(nil))
        let car = try XCTUnwrap(option.selection(option.events.last?.id))
        XCTAssertEqual(EnergyFlow(trial: initial).battery, 1500)
        XCTAssertEqual(EnergyFlow(trial: car).car, 1500)
        XCTAssertEqual(EnergyFlow(trial: car).grid, 0)
        XCTAssertNil(BatteryDay.demo(yesterday: true, dutch: false).household)
    }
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

extension DayLayoutTests {
    func testChargingBreakdownKeepsNegativeExportValuesAndSupportsOlderPlans() throws {
        let json = """
        {"at":"2026-12-19T13:00:00Z","date":"2026-12-19","time":"13:00","day":"Sat","end":"13:15",
         "title":"Car","why":"Solar","action":"car_mixed","house_w":800,"solar_w":3800,"car_w":4000,
         "charge":{"solar_kwh":0.75,"grid_kwh":0.25,"grid_eur":0.05,"export_eur":-0.03}}
        """
        let event = try JSONDecoder.ems.decode(HouseholdPlan.Moment.self, from: Data(json.utf8))
        XCTAssertEqual(event.charge?.solarKwh, 0.75)
        XCTAssertEqual(event.charge?.gridKwh, 0.25)
        XCTAssertEqual(event.charge?.exportEur, -0.03)
        XCTAssertEqual(event.charge?.gridEur, 0.05)
    }
}
