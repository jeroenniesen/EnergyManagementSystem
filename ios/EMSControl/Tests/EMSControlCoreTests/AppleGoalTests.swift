import Foundation
import XCTest
@testable import EMSControlCore

final class AppleGoalTests: XCTestCase {
    let now = Date(timeIntervalSince1970: 1_800_000_000)

    private func car(_ source: String = "tibber", revision: Int = 1) throws -> GoalReading {
        let data = Data("""
        {"enabled":true, "trip_revision":\(revision),
         "soc":{"source":"\(source)","anchor_ts":"2027-01-15T08:00:00Z","stale":false,"soc_pct":72},
         "next_trip":{"ready_by":"2027-01-15T09:00:00Z","min_pct":80}}
        """.utf8)
        let plan = try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: data)
        return try XCTUnwrap(GoalReading.car(plan, now: now))
    }

    func testFreshnessAndCableHaveIndependentClocks() throws {
        var r = try car()
        r.plug = "unplugged"
        r.plugAt = now
        XCTAssertEqual(r.level(now), 72)
        XCTAssertEqual(r.nextChange(now), now.addingTimeInterval(90))
        XCTAssertEqual(r.verdict(now, nl: true), "Sluit de auto aan")
        XCTAssertEqual(r.verdict(now.addingTimeInterval(90), nl: false), "Goal not reached yet")
        XCTAssertNil(r.level(now.addingTimeInterval(-1)))
        XCTAssertNil(r.level(now.addingTimeInterval(900)))
        XCTAssertFalse(r.summary(now.addingTimeInterval(900), nl: true).contains("72%"))
        XCTAssertNil(try car("manual").level(now))
        XCTAssertNil(try car("unknown").level(now))
        XCTAssertEqual(try car("home_assistant").level(now), 72)
        XCTAssertFalse(r.hasGoal(now.addingTimeInterval(3600)))
    }

    func testLinkAndNotificationDistinguishReplacedTrip() throws {
        let r = try car()
        let scope = UUID().uuidString
        let link = GoalLink(r, scope: scope)
        let url = try XCTUnwrap(link.url("ems"))
        XCTAssertEqual(GoalLink(url: url, scheme: "ems"), link)
        XCTAssertNil(GoalLink(url: url, scheme: "other"))
        XCTAssertNil(GoalLink(url: url.appending(queryItems: [URLQueryItem(name: "start", value: "1")]), scheme: "ems"))
        XCTAssertNotEqual(link, GoalLink(r, scope: UUID().uuidString))
        XCTAssertNotEqual(link, GoalLink(try car(revision: 2), scope: scope))
        XCTAssertNotEqual(r.notificationReference, try car(revision: 2).notificationReference)
        XCTAssertEqual(r.notificationReference, "f7a8632cb7bfe94723a9e489be0a2f8e6d413d0c34f4debdc9858bc0ddf0cdc1")
        XCTAssertEqual(try JSONDecoder().decode(GoalReading.self, from: JSONEncoder().encode(r)), r)
    }

    func testWidgetScopeDoesNotReviveAfterLogout() throws {
        let suite = "test.apple.goals." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let cache = AppGroupConfigStore(defaults: defaults)
        let url = try XCTUnwrap(URL(string: "https://home.example"))
        cache.save(WidgetServerConfig(baseURL: url, token: "first"))
        let original = try XCTUnwrap(cache.goalScope)
        XCTAssertEqual(cache.goalScope, original)
        cache.clear()
        XCTAssertNil(cache.goalScope)
        XCTAssertNil(cache.load())
        cache.save(WidgetServerConfig(baseURL: url, token: "second"))
        XCTAssertNotEqual(cache.goalScope, original)
    }

    func testHouseDoesNotRejuvenateMissingTelemetry() throws {
        let snapshot = try DemoDataStore(bundle: .module).dashboardSnapshot()
        var status = snapshot.status
        status.socObservedAt = nil
        status.socValidUntil = nil
        let r = GoalReading.home(status, snapshot.batteryPlan, zone: nil, now: now)
        XCTAssertNil(r.level(now))
        XCTAssertEqual(r.verdict(now, nl: false), "Level unknown")
    }
}
