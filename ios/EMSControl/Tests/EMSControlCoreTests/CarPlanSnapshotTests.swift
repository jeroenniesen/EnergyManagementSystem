import Foundation
import XCTest
@testable import EMSControlCore

// GET /api/car/plan is progressive (see ems/tests/test_car_plan_api.py): `enabled:false`,
// `needs_anchor`, `needs_schedule`, and the full plan. All four must decode tolerantly.
final class CarPlanSnapshotTests: XCTestCase {
    func testReviewRequiresACompleteSplitAndKeepsSignedCredits() throws {
        let days = try JSONDecoder.ems.decode([FinanceDay].self, from: Data(#"""
        [
          {"day":"2026-03-28","has_data":true,"grid_cost_eur":2,"import_cost_eur":1.95,"export_credit_eur":-0.05,"battery_cost_eur":0.1,"baseline_cost_eur":1.75,"saved_eur":-0.35},
          {"day":"2026-03-29","has_data":true,"grid_cost_eur":0,"saved_eur":0}
        ]
        """#.utf8))
        let first = HomeWeek([days[0]])
        XCTAssertEqual(first.buy, 1.95)
        XCTAssertEqual(first.credit, -0.05)
        XCTAssertEqual(first.baseline, 1.75)
        XCTAssertEqual(first.wear, 0.1)
        XCTAssertNil(HomeWeek(days).buy)
        XCTAssertEqual(HomeWeek(days).saved, -0.35)
    }

    func testHomeWeekAddsTheTaxRefundOnlyForDaysThatHaveOne() throws {
        let days = try JSONDecoder.ems.decode([FinanceDay].self, from: Data(#"""
        [
          {"day":"2027-01-03","has_data":true,"grid_cost_eur":1.9,"import_cost_eur":2,"export_credit_eur":0.1,"saved_eur":-0.25},
          {"day":"2027-01-04","has_data":true,"grid_cost_eur":1.7,"import_cost_eur":2,"export_credit_eur":0.1,"tax_refund_eur":0.2,"saved_eur":-0.05}
        ]
        """#.utf8))
        XCTAssertEqual(HomeWeek([days[0]]).refund, 0)
        XCTAssertEqual(HomeWeek(days).refund, 0.2)
    }

    func testHomeWeekUsesMatchingDaysAndPreservesLosses() throws {
        let days = try JSONDecoder.ems.decode([FinanceDay].self, from: Data(#"""
        [
          {"day":"2026-03-28","has_data":true,"grid_cost_eur":10},
          {"day":"2026-03-29","has_data":false,"grid_cost_eur":20,"saved_eur":0},
          {"day":"2026-03-30","has_data":true,"grid_cost_eur":0,"saved_eur":-0.35,"provisional":true,"price_coverage":0.6}
        ]
        """#.utf8))
        let week = HomeWeek(days)
        XCTAssertEqual(week.count, 1)
        XCTAssertEqual(week.grid, 0)
        XCTAssertEqual(week.saved, -0.35)
        XCTAssertTrue(week.provisional)
        XCTAssertTrue(week.partial)
        XCTAssertNil(HomeWeek(Array(days.prefix(2))).saved)
        XCTAssertNil(HomeWeek([]).grid)
    }

    func testHomeWeekArrivalEvidenceUsesSiteMidnightAndVisibleTrips() throws {
        let car = try decode(#"""
        {"enabled":true,"time_zone":"Europe/Amsterdam","parallel":{
          "declared":true,"tracking":true,"source":"tibber","balancing":true,"meter":true,"reader":true,
          "sessions":[
            {"matched":true,"departure":"2026-03-28T23:10:00Z","reached":"2026-03-28T23:10:00Z","target":80,
             "quarters":[{"start":"2026-03-28T23:00:00Z","end":"2026-03-28T23:10:00Z","buy":0.3,"sell":0.2,"measured_kwh":1,"planned_kwh":1,"measured_eur":0.42,"planned_eur":0.42}]},
            {"matched":true,"departure":"2026-03-29T05:00:00Z","reached":"2026-03-29T05:10:00Z","target":75},
            {"matched":false,"departure":"2026-03-29T05:00:00Z","target":80},
            {"matched":true,"departure":"2026-03-29T06:00:00Z","target":80},
            {"matched":true,"departure":"2026-03-28T22:59:00Z","target":80}
          ]}}
        """#)
        let now = try XCTUnwrap(ISOTimestamp.parse("2026-03-29T05:30:00Z"))
        let trips = HomeWeek.departures(car, dates: ["2026-03-29"], now: now)
        XCTAssertEqual(HomeWeek.calendar(car).component(.hour, from: now), 7)
        XCTAssertEqual(trips.map { $0.onTime }, [false, true])
        XCTAssertEqual(trips.first?.target, 75)
        XCTAssertNil(trips.first?.session.quarters)
        XCTAssertEqual(trips.last?.session.quarters?.first?.measuredKwh, 1)
    }

    func testWeekUsesLatestEvidenceEvenAfterEarlyConfirmation() throws {
        let car = try decode(#"""
        {"enabled":true,"time_zone":"Europe/Amsterdam","parallel":{
          "declared":true,"tracking":false,"source":"tibber","balancing":true,"meter":true,"reader":true,
          "sessions":[
            {"matched":true,"departure":"2026-03-29T04:00:00Z","reached":"2026-03-29T03:00:00Z",
             "target":80,"level_pct":79,"departure_status":"below","reason":"goal"},
            {"matched":true,"departure":"2026-03-29T05:00:00Z","target":80,"departure_status":"confirmed"}
          ]}}
        """#)
        let now = try XCTUnwrap(ISOTimestamp.parse("2026-03-29T05:30:00Z"))
        let trips = HomeWeek.departures(car, dates: ["2026-03-29"], now: now)
        XCTAssertEqual(trips.map { $0.onTime }, [true, false])
        XCTAssertNotNil(trips.last?.confirmed)
        XCTAssertEqual(trips.last?.session.comparable, false)
    }

    func testSkippedDepartureDoesNotRequestANewReading() throws {
        let skipped = try decode(#"{"enabled":true,"needs_anchor":true,"skip_today":{"active":true}}"#)
        XCTAssertEqual(skipped.skipToday?.active, true)
        XCTAssertNil(skipped.departureState)
        XCTAssertNil(try decode(#"{"enabled":true,"paused_for_away":true}"#).departureState)
        XCTAssertNil(CarPlanSnapshot.empty.departureState)
        XCTAssertEqual(try decode(#"{"enabled":true,"needs_anchor":true}"#).departureState, .waiting)
    }

    func testReadinessPrioritizesEvidenceOverForecast() {
        let cases: [(String, Double?, Bool, String?, DepartureReadiness)] = [
            ("planned", 42, true, "connected", .planned),
            ("planned", 42, true, "charging", .planned),
            ("planned", 42, true, "unplugged", .plug),
            ("planned", 42, true, nil, .check),
            ("planned", 42, true, "fault", .check),
            ("planned", 42, false, nil, .planned),
            ("planned", nil, true, "connected", .waiting),
            ("met", 82, true, "unplugged", .enough),
            ("met", nil, true, "unplugged", .waiting),
            ("shortfall", 60, true, "charging", .short),
            ("incomplete", 42, true, "connected", .incomplete)
        ]
        for (status, current, charger, state, expected) in cases {
            XCTAssertEqual(DepartureReadiness.evaluate(status: status, current: current, target: 80,
                                                        hasCharger: charger, signal: state), expected)
        }
    }

    private func decode(_ json: String) throws -> CarPlanSnapshot {
        try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: Data(json.utf8))
    }

    func testInstallationCheckAndExpiry() throws {
        XCTAssertNil(try decode(#"{"enabled":true}"#).installationCheck)
        var check = try XCTUnwrap(DemoDataStore().dashboardSnapshot().carPlan.installationCheck)
        XCTAssertEqual(check.items.map(\.id), ["charger", "battery", "meter", "balance", "joulo", "trial"])
        XCTAssertEqual(check.metrics.first?.value.nl, "55%")
        XCTAssertEqual(check.session?.facts.last?.value.en, "3.04 €")
        let start = Date()
        check.receivedAt = start
        XCTAssertTrue(check.isCurrent(at: start))
        XCTAssertFalse(check.isCurrent(at: start.addingTimeInterval(check.validFor)))
    }

    func testNextWindowExcludesPastInvalidAndLaterTrip() throws {
        let plan = try XCTUnwrap(decode("""
        {"enabled":true,"plan":{"windows":[
          {"start":"2026-07-01T22:00:00Z","end":"2026-07-01T23:00:00Z"},
          {"start":"2026-07-01T00:00:00Z","end":"2026-07-01T01:00:00Z"},
          {"start":"2026-07-01T02:00:00Z","end":"2026-07-01T01:45:00Z"},
          {"start":"2026-07-01T03:00:00Z","end":"2026-07-01T03:30:00Z"},
          {"start":"invalid"},
          {"start":"2026-07-01T03:15:00+02:00","end":"2026-07-01T04:30:00+02:00"}
        ]}}
        """).plan)
        let departure = try XCTUnwrap(ISOTimestamp.parse("2026-07-01T06:00:00Z"))
        let now = try XCTUnwrap(ISOTimestamp.parse("2026-07-01T02:10:00Z"))
        XCTAssertEqual(plan.nextWindow(at: now, before: departure)?.start,
                       ISOTimestamp.parse("2026-07-01T01:15:00Z"))
        XCTAssertNil(plan.nextWindow(at: departure.addingTimeInterval(-60), before: departure))
        XCTAssertNil(plan.nextWindow(at: now, before: now))
    }

    func testChargerCannotBecomeCarPercentageOrStayFresh() throws {
        let start = try XCTUnwrap(ISOTimestamp.parse("2026-07-01T18:00:00Z"))
        let response = try decode("""
        {"enabled":false,"charger":{"state":"charging","observed_at":"2026-07-01T18:00:00Z",
         "age_s":10,"power_w":5520,"session_wh":1200,"capacity_w":11040,"limit_ma":16000,
         "recent":[{"end":"2026-07-01T17:00:00Z","peblar_wh":10000,"homewizard_wh":9950}]}}
        """)
        let reading = try XCTUnwrap(response.charger)
        XCTAssertNil(response.soc)
        XCTAssertEqual(reading.sessionWh, 1200)
        XCTAssertEqual(reading.recent.first?.measuredWh, 10000)
        let other = try decode("""
        {"enabled":false,"charger":{"label":"Example","state":"connected",
         "recent":[{"end":"2026-07-01T17:00:00Z","charger_wh":5500}]}}
        """)
        XCTAssertEqual(other.charger?.label, "Example")
        XCTAssertEqual(other.charger?.recent.first?.measuredWh, 5500)
        XCTAssertEqual(reading.recent.first?.homewizardWh, 9950)
        XCTAssertEqual(reading.limitMa, 16000)
        XCTAssertEqual(reading.capacityW, 11040)
        XCTAssertTrue(reading.fresh(at: start))
        XCTAssertFalse(reading.fresh(at: start.addingTimeInterval(90)))
        XCTAssertFalse(reading.fresh(at: start.addingTimeInterval(-30)))
        var skewed = reading
        let arrival = start.addingTimeInterval(120)
        skewed.receivedAt = arrival
        XCTAssertTrue(skewed.fresh(at: arrival))
        XCTAssertFalse(skewed.fresh(at: arrival.addingTimeInterval(80)))
        XCTAssertNil(try decode(#"{"enabled":true}"#).charger)
    }

    func testDisabledStateDecodesToEnabledFalse() throws {
        let plan = try decode(#"{"enabled": false, "plan": null, "soc": null}"#)

        XCTAssertFalse(plan.enabled)
        XCTAssertNil(plan.plan)
        XCTAssertNil(plan.soc)
        XCTAssertNil(plan.needsAnchor)
        XCTAssertNil(plan.needsSchedule)
        XCTAssertNil(plan.car)
        XCTAssertNil(plan.effectiveKw)
        XCTAssertNil(plan.carMeterConfigured)
    }

    func testNeedsAnchorState() throws {
        let plan = try decode(
            #"{"enabled": true, "plan": null, "soc": null, "needs_anchor": true, "car_meter_configured": false}"#
        )

        XCTAssertTrue(plan.enabled)
        XCTAssertEqual(plan.needsAnchor, true)
        XCTAssertNil(plan.soc)
        XCTAssertNil(plan.plan)
        XCTAssertNil(plan.needsSchedule)
        XCTAssertEqual(plan.carMeterConfigured, false)
    }

    func testNeedsScheduleStateCarriesSocButNoPlan() throws {
        let json = """
        {
          "enabled": true,
          "needs_schedule": true,
          "plan": null,
          "soc": {
            "soc_pct": 55.0,
            "anchor_pct": 55,
            "anchor_ts": "2026-07-12T09:00:00+00:00",
            "added_kwh": 0.0,
            "sessions_since_anchor": 0,
            "age_hours": 3.5,
            "stale": false
          }
        }
        """
        let plan = try decode(json)

        XCTAssertTrue(plan.enabled)
        XCTAssertEqual(plan.needsSchedule, true)
        XCTAssertNil(plan.plan)
        XCTAssertNil(plan.needsAnchor)
        XCTAssertEqual(plan.soc?.anchorPct, 55)
        XCTAssertEqual(plan.soc?.socPct, 55.0)
        XCTAssertEqual(plan.soc?.stale, false)
        XCTAssertEqual(plan.soc?.ageHours, 3.5)
    }

    func testFullPlanState() throws {
        let json = """
        {
          "enabled": true,
          "car_meter_configured": true,
          "effective_kw": 11.0,
          "soc": {
            "soc_pct": 20.0,
            "anchor_pct": 20.0,
            "anchor_ts": "2026-07-12T06:00:00+00:00",
            "added_kwh": 0.0,
            "sessions_since_anchor": 0,
            "age_hours": 80.0,
            "stale": true
          },
          "plan": {
            "soc": 20.0,
            "deadlines": [
              {
                "ready_by": "2026-07-13T07:30:00+02:00",
                "min_pct": 80,
                "required_kwh": 34.5,
                "planned_kwh": 34.5,
                "pending_kwh": 34.5,
                "shortfall_kwh": 0.0,
                "already_met": false,
                "feasible": true
              }
            ],
            "slots": [
              {
                "start": "2026-07-13T02:00:00+02:00",
                "kw": 11.0,
                "ac_kwh": 2.75,
                "battery_kwh": 2.48,
                "eur_per_kwh_effective": 0.11,
                "est_cost_eur": 0.30,
                "solar_surplus": false,
                "for_deadline": "2026-07-13T07:30:00+02:00"
              }
            ],
            "windows": [
              {
                "start": "2026-07-13T02:00:00+02:00",
                "end": "2026-07-13T05:30:00+02:00",
                "ac_kwh": 38.3,
                "battery_kwh": 34.5,
                "est_cost_eur": 4.05,
                "solar_share_pct": 25,
                "reason": "Cheapest slots to reach 80% by Mon 07:30 — 25% overlaps expected solar surplus."
              }
            ],
            "advice": "Plug in Mon 02:00–05:30 (34.5 kWh, ≈ €4.05) to reach 80% by Mon 07:30.",
            "negative_price_hint": "Prices go negative Tue 13:00–14:30 — you would be PAID to top up beyond the weekly minimum.",
            "total_est_cost_eur": 4.05,
            "total_planned_kwh": 34.5
          },
          "schedule": {
            "mon": { "enabled": true, "min_pct": 80, "ready_by": "07:30" }
          },
          "car": {
            "id": "tesla-model-y-long-range",
            "brand": "Tesla",
            "model": "Model Y Long Range",
            "battery_net_kwh": 75.0,
            "max_ac_kw": 11.0,
            "years": "2020–present"
          }
        }
        """
        let plan = try decode(json)

        XCTAssertTrue(plan.enabled)
        XCTAssertNil(plan.needsAnchor)
        XCTAssertNil(plan.needsSchedule)
        XCTAssertEqual(plan.effectiveKw, 11.0)
        XCTAssertEqual(plan.carMeterConfigured, true)
        XCTAssertEqual(plan.soc?.socPct, 20.0)
        XCTAssertEqual(plan.soc?.stale, true)

        XCTAssertEqual(plan.car?.id, "tesla-model-y-long-range")
        XCTAssertEqual(plan.car?.maxAcKw, 11.0)
        XCTAssertEqual(plan.car?.batteryNetKwh, 75.0)

        let body = try XCTUnwrap(plan.plan)
        XCTAssertEqual(body.soc, 20.0)
        XCTAssertEqual(body.totalPlannedKwh, 34.5)
        XCTAssertEqual(body.totalEstCostEur, 4.05)
        XCTAssertEqual(body.advice, "Plug in Mon 02:00–05:30 (34.5 kWh, ≈ €4.05) to reach 80% by Mon 07:30.")
        XCTAssertEqual(
            body.negativePriceHint,
            "Prices go negative Tue 13:00–14:30 — you would be PAID to top up beyond the weekly minimum."
        )

        let deadline = try XCTUnwrap(body.deadlines.first)
        XCTAssertEqual(deadline.minPct, 80)
        XCTAssertEqual(deadline.requiredKwh, 34.5)
        XCTAssertEqual(deadline.alreadyMet, false)
        XCTAssertEqual(deadline.feasible, true)
        XCTAssertEqual(deadline.readyBy, "2026-07-13T07:30:00+02:00")

        let window = try XCTUnwrap(body.windows.first)
        XCTAssertEqual(window.batteryKwh, 34.5)
        XCTAssertEqual(window.estCostEur, 4.05)
        XCTAssertEqual(window.solarSharePct, 25)
        XCTAssertEqual(window.start, "2026-07-13T02:00:00+02:00")
        XCTAssertEqual(window.end, "2026-07-13T05:30:00+02:00")
    }

    func testEmptyFallbackIsDisabled() {
        XCTAssertFalse(CarPlanSnapshot.empty.enabled)
        XCTAssertNil(CarPlanSnapshot.empty.plan)
    }

    func testTolerantDecodeWhenPlanArraysMissing() throws {
        // A degraded backend that omits deadlines/windows must degrade to empty arrays, not throw.
        let plan = try decode(#"{"enabled": true, "plan": {"soc": 40.0, "advice": "…"}, "soc": null}"#)
        XCTAssertEqual(plan.plan?.deadlines, [])
        XCTAssertEqual(plan.plan?.windows, [])
        XCTAssertEqual(plan.plan?.soc, 40.0)
    }
}

extension CarPlanSnapshotTests {
    func testChargingCostsAreOptionalAndSeparateMissingFromZero() throws {
        XCTAssertNil(try decode(#"{"enabled":true}"#).chargingCosts)
        let car = try decode("""
        {"enabled":true,"charging_costs":{"access":"ReadWrite","status":"online","year":2026,
        "as_of":"2026-12-21T10:00:00Z","position":{"paid":654,"payable":123,"reserved":0},
        "months":[{"month":"2026-12","wh":2000,"cost":40,"fee":null,"net":null,"sessions":[
          {"end":"2026-12-21T09:00:00Z","state":"matched","charger_wh":1000,
           "homewizard_wh":993,"joulo_wh":1000,"fee":12,"cost":20},
          {"end":"2026-12-20T09:00:00Z","state":"missing","fee":null,"cost":20}
        ]}]}}
        """)
        let report = try XCTUnwrap(car.chargingCosts)
        let m = try XCTUnwrap(report.months.first)
        XCTAssertEqual(report.position?.paid, 654)
        XCTAssertNil(m.net)
        XCTAssertEqual(m.sessions.first?.homewizardWh, 993)
        XCTAssertEqual(m.sessions.first?.net, 8)
        XCTAssertNil(m.sessions.last?.net)
    }
}
