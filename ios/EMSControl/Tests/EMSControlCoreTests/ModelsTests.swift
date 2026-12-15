import XCTest
import EMSControlCore

final class ModelsTests: XCTestCase {
    func testExportChangeDecodesFromSnakeCase() throws {
        let json = Data("""
        {"date": "2027-01-01", "days_left": 12, "phase": "upcoming", "will_switch": true,
         "show_on_home": true, "export_model": "net_metering", "energy_tax_eur_per_kwh": 0.1065,
         "export_fee_eur_per_kwh": 0, "battery_tax_refund": false}
        """.utf8)
        let change = try JSONDecoder.ems.decode(ExportChangeSnapshot.self, from: json)
        XCTAssertEqual(change.phase, .upcoming)
        XCTAssertEqual(change.daysLeft, 12)
        XCTAssertEqual(change.willSwitch, true)
        XCTAssertEqual(change.energyTaxEurPerKwh, 0.1065)
        XCTAssertTrue(change.isVisibleOnHome)
        let hidden = ExportChangeSnapshot(daysLeft: 30, phase: .upcoming, willSwitch: false,
                                          showOnHome: false)
        XCTAssertFalse(hidden.isVisibleOnHome)
    }

    func testPublicModelsCanBeConstructedByExternalConsumers() {
        let faqItem = FAQItem(key: "battery-health", question: "What affects battery health?", answer: "Heat and deep discharge.")
        let faqResponse = FAQResponse(aiOn: true, items: [faqItem])
        let chatRequest = ChatRequest(question: "How can I reduce import costs tonight?")
        let chatResponse = ChatResponse(answer: "Charge after midnight.", source: "tariff-engine")
        let explainerStatus = ExplainerStatus(mode: "automatic", active: true, language: "en")
        let planPoint = BatteryPlanPoint(ts: "2026-07-05T12:00:00+02:00", socPct: 64)
        let planGraph = BatteryPlanGraph(
            forecastSoc: [planPoint],
            actualSoc: [planPoint],
            reserveLine: [BatteryPlanPoint(ts: planPoint.ts, socPct: 10)],
            targetLine: [BatteryPlanPoint(ts: planPoint.ts, socPct: 88)],
            plannedActions: [
                BatteryPlanActionBlock(
                    start: "2026-07-05T12:00:00+02:00",
                    end: "2026-07-05T12:15:00+02:00",
                    action: "self_consume"
                )
            ],
            priceWindows: [
                BatteryPlanPriceWindow(
                    start: "2026-07-05T12:00:00+02:00",
                    end: "2026-07-05T12:15:00+02:00",
                    minEurPerKwh: 0.12,
                    maxEurPerKwh: 0.14
                )
            ],
            solar: [BatteryPlanSolarPoint(ts: planPoint.ts, forecastW: 1400, actualW: nil)]
        )
        let batteryPlan = BatteryPlanSnapshot(
            status: "on_track",
            summary: "Battery is on plan.",
            currentAction: "self_consume",
            currentReason: "Solar covers the home.",
            windowStart: "2026-07-05T12:00:00+02:00",
            windowEnd: "2026-07-06T12:00:00+02:00",
            currentSocPct: 64,
            reserveSocPct: 10,
            targetSocPct: 88,
            targetDeadline: "2026-07-05T22:00:00+02:00",
            plannedGridTopupKwh: 0,
            deviation: BatteryPlanDeviation(status: "ok", message: "Actual battery level is close to plan."),
            warnings: [],
            graph: planGraph
        )

        XCTAssertEqual(faqItem.id, "battery-health")
        XCTAssertEqual(faqResponse.items, [faqItem])
        XCTAssertEqual(chatRequest.question, "How can I reduce import costs tonight?")
        XCTAssertEqual(chatResponse.source, "tariff-engine")
        XCTAssertEqual(explainerStatus.mode, "automatic")
        XCTAssertEqual(batteryPlan.graph.priceWindows[0].minEurPerKwh, 0.12)
    }

    func testDashboardSnapshotDecodesVersionedContract() throws {
        let json = """
        {
          "api_version": 1,
          "generated_at": "2026-06-29T12:00:00+00:00",
          "server_time": "2026-06-29T12:00:01+00:00",
          "server_name": "Home EMS",
          "cache_ttl_seconds": 10,
          "degraded_sections": ["battery"],
          "readiness": {"dashboard_ready": true},
          "status": {"soc_pct": 64.0},
          "freshness": {},
          "strategy": {},
          "decision": {},
          "alerts": {"alerts": []},
          "battery": {"state": "degraded", "message": "Battery details are temporarily unavailable.", "updated_at": "2026-06-29T12:00:00+00:00"},
          "charge_need": {},
          "savings": {},
          "energy_story": {},
          "ai_validation": {"latest": null, "active": false}
        }
        """.data(using: .utf8)!

        let snapshot = try JSONDecoder.ems.decode(DashboardSnapshot.self, from: json)

        XCTAssertEqual(snapshot.apiVersion, 1)
        XCTAssertEqual(snapshot.serverName, "Home EMS")
        XCTAssertEqual(snapshot.cacheTTLSeconds, 10)
        XCTAssertEqual(snapshot.degradedSections, ["battery"])
        XCTAssertEqual(snapshot.battery.state, .degraded)
    }

    func testMobileDashboardSnapshotDecodesBatteryPlanWhenPresent() throws {
        let json = """
        {
          "generated_at": "2026-07-05T12:00:00+00:00",
          "server_name": "Home EMS",
          "cache_ttl_seconds": 10,
          "status": {
            "dry_run": false,
            "dev_mode": "live",
            "soc_pct": 64.0,
            "grid_power_w": 0.0,
            "solar_power_w": 1200.0,
            "battery_power_w": 200.0,
            "house_load_w": 900.0,
            "non_ev_load_w": 900.0
          },
          "battery_plan": {
            "status": "on_track",
            "summary": "Battery is on plan.",
            "current_action": "self_consume",
            "current_reason": "Solar covers the home.",
            "window_start": "2026-07-05T12:00:00+02:00",
            "window_end": "2026-07-06T12:00:00+02:00",
            "current_soc_pct": 64.0,
            "reserve_soc_pct": 10.0,
            "target_soc_pct": 88.0,
            "target_deadline": "2026-07-05T22:00:00+02:00",
            "planned_grid_topup_kwh": 2.5,
            "deviation": {"status": "ok", "message": "Actual battery level is close to plan."},
            "warnings": [],
            "graph": {
              "forecast_soc": [{"ts": "2026-07-05T12:00:00+02:00", "soc_pct": 64.0}],
              "actual_soc": [{"ts": "2026-07-05T12:00:00+02:00", "soc_pct": 64.0}],
              "reserve_line": [{"ts": "2026-07-05T12:00:00+02:00", "soc_pct": 10.0}],
              "target_line": [{"ts": "2026-07-05T12:00:00+02:00", "soc_pct": 88.0}],
              "planned_actions": [],
              "price_windows": [],
              "solar": []
            }
          }
        }
        """.data(using: .utf8)!

        let snapshot = try JSONDecoder.ems.decode(MobileDashboardSnapshot.self, from: json)

        XCTAssertEqual(snapshot.batteryPlan.status, "on_track")
        XCTAssertEqual(snapshot.batteryPlan.currentSocPct, 64.0)
        XCTAssertEqual(snapshot.batteryPlan.plannedGridTopupKwh, 2.5)
        XCTAssertEqual(snapshot.batteryPlan.graph.forecastSoc.count, 1)
        XCTAssertNil(snapshot.batteryPlan.reason)
    }

    func testMobileDashboardSnapshotDecodesBatteryPlanReason() throws {
        let json = """
        {
          "generated_at": "2026-07-05T12:00:00+00:00",
          "server_name": "Home EMS",
          "cache_ttl_seconds": 10,
          "status": {
            "dry_run": true,
            "dev_mode": "mock",
            "soc_pct": 64.0,
            "grid_power_w": 0.0,
            "solar_power_w": 1200.0,
            "battery_power_w": 200.0,
            "house_load_w": 900.0,
            "non_ev_load_w": 900.0
          },
          "battery_plan": {
            "status": "behind_target",
            "summary": "Battery is behind.",
            "current_action": "grid_charge",
            "current_reason": "Cheap window.",
            "window_start": "2026-07-05T12:00:00+02:00",
            "window_end": "2026-07-06T12:00:00+02:00",
            "current_soc_pct": 51.0,
            "reserve_soc_pct": 10.0,
            "target_soc_pct": 88.0,
            "target_deadline": "2026-07-05T22:00:00+02:00",
            "planned_grid_topup_kwh": 5.0,
            "deviation": {"status": "behind_forecast", "message": "Behind."},
            "warnings": [],
            "graph": {},
            "reason": {
              "chosen_window": {
                "start": "2026-09-30T01:00:00+00:00",
                "end": "2026-09-30T04:00:00+00:00",
                "intent": "grid_charge_to_target",
                "label": "cheap charge window",
                "eur_per_kwh_min": 0.05,
                "eur_per_kwh_max": 0.08
              },
              "rejected_alternative": null,
              "expected_benefit": {"eur": 0.85, "summary": "Estimated net benefit ≈ €0.85."},
              "risk": {"margin_eur_per_kwh": 0.02, "summary": "Risk margin."},
              "safety_constraint": {"code": null, "message": null, "action": "proceed"},
              "gates": {
                "validator_code": null,
                "failsafe": false,
                "dwell": false,
                "cap_reached": false,
                "unconfirmed": false
              },
              "summary": "Charging in the cheap night window."
            }
          }
        }
        """.data(using: .utf8)!

        let snapshot = try JSONDecoder.ems.decode(MobileDashboardSnapshot.self, from: json)
        XCTAssertEqual(snapshot.batteryPlan.reason?.summary, "Charging in the cheap night window.")
        let rows = DecisionReasonFormatting.detailRows(from: snapshot.batteryPlan.reason)
        XCTAssertTrue(rows.contains { $0.title == "Chosen window" && $0.detail.contains("cheap charge window") })
        XCTAssertTrue(rows.contains { $0.title == "Safety" && $0.detail == "Proceed — no safety hold" })
    }

    func testBatteryPlanGraphToleratesMissingSubArrays() throws {
        // A partial graph (an older/degraded backend omits some arrays) must decode to empty
        // arrays, NOT throw — otherwise it would fail the whole MobileDashboardSnapshot decode and
        // blank the dashboard instead of just degrading the plan panel.
        let json = #"{"forecast_soc": [{"ts": "2026-07-05T12:00:00+02:00", "soc_pct": 64.0}]}"#
            .data(using: .utf8)!
        let graph = try JSONDecoder.ems.decode(BatteryPlanGraph.self, from: json)
        XCTAssertEqual(graph.forecastSoc.count, 1)
        XCTAssertTrue(graph.actualSoc.isEmpty)
        XCTAssertTrue(graph.plannedActions.isEmpty)
        XCTAssertTrue(graph.priceWindows.isEmpty)
        XCTAssertTrue(graph.solar.isEmpty)
    }

    func testBatteryPlanDecodesEnoughUntilAndToleratesItsAbsence() throws {
        func plan(_ extra: String) -> Data {
            """
            {"status": "on_track", "summary": "s", "current_action": "discharge", "current_reason": "r",
             "window_start": "a", "window_end": "b", "current_soc_pct": 55.0, "reserve_soc_pct": 10.0,
             "deviation": {"status": "ok", "message": "m"}, "warnings": [] \(extra)}
            """.data(using: .utf8)!
        }
        let with = try JSONDecoder.ems.decode(
            BatteryPlanSnapshot.self,
            from: plan(#", "enough_until": {"at": "2026-12-14T07:00:00+01:00", "kind": "refill"}"#))
        XCTAssertEqual(with.enoughUntil, EnoughUntil(at: "2026-12-14T07:00:00+01:00", kind: "refill"))
        XCTAssertNil(try JSONDecoder.ems.decode(BatteryPlanSnapshot.self, from: plan("")).enoughUntil)
        XCTAssertNil(try JSONDecoder.ems.decode(BatteryPlanSnapshot.self,
                                                from: plan(#", "enough_until": null"#)).enoughUntil)
        XCTAssertNil(try JSONDecoder.ems.decode(BatteryPlanSnapshot.self,
                                                from: plan(#", "enough_until": {"at": 3}"#)).enoughUntil)
    }

    func testReportSnapshotDecodesInsightsFlowsAndSeries() throws {
        let json = """
        {
          "period": "day",
          "label": "2026-07-03",
          "partial": true,
          "flows": {
            "has_data": true,
            "partial": true,
            "solar_kwh": 12.4,
            "grid_import_kwh": 2.1,
            "grid_export_kwh": 0.4,
            "battery_charge_kwh": 4.2,
            "battery_discharge_kwh": 3.8,
            "home_kwh": 9.6,
            "car_kwh": 1.2,
            "car_guard_leak_kwh": 0.0,
            "self_sufficiency_pct": 80.0,
            "solar_self_consumption_pct": 91.0
          },
          "scores": [
            {"key": "self_consumption", "label": "Self-consumption", "value": 80.0, "raw": 80.0, "unit": "%", "explanation": "Most load was local."}
          ],
          "series": [
            {"start": "2026-07-03T10:00:00+02:00", "grid_import_kwh": 0.2, "grid_export_kwh": 0.0, "house_kwh": 0.5, "car_kwh": 0.1, "solar_kwh": 0.8, "samples": 4}
          ]
        }
        """.data(using: .utf8)!

        let report = try JSONDecoder.ems.decode(ReportSnapshot.self, from: json)

        XCTAssertEqual(report.flows.hasData, true)
        XCTAssertEqual(report.flows.solarKwh, 12.4)
        XCTAssertEqual(report.flows.selfSufficiencyPct, 80.0)
        XCTAssertEqual(report.series.count, 1)
        XCTAssertEqual(report.series[0].houseKwh, 0.5)
        XCTAssertEqual(report.series[0].samples, 4)
        XCTAssertNil(report.costs)  // older servers send no costs block
        XCTAssertNil(report.gas)
    }

    func testReportSnapshotDecodesCostsAndGas() throws {
        let json = """
        {
          "period": "week",
          "flows": {"has_data": true, "solar_kwh": 1, "grid_import_kwh": 1, "grid_export_kwh": 0,
                    "battery_charge_kwh": 0, "battery_discharge_kwh": 0, "home_kwh": 2, "car_kwh": 8,
                    "car_guard_leak_kwh": 0},
          "scores": [],
          "series": [],
          "gas": {"m3": 38.0, "kwh_eq": 371, "eur": 49.4, "co2_kg": 67.6},
          "costs": {
            "has_prices": true, "price_coverage": 1.0, "used_kwh": 92, "used_eur": 17.85,
            "eur_per_kwh": 0.194, "base_load_w": 125,
            "by_consumer": [{"key": "car", "kwh": 34, "eur": 6.9}, {"key": "base", "kwh": 21, "eur": 4.05}],
            "expensive_moments": [{"source": "car", "start": "2026-12-08T16:45:00+00:00",
              "end": "2026-12-08T18:30:00+00:00", "kwh": 8.2, "eur": 3.12, "eur_per_kwh": 0.38,
              "alt_start": "2026-12-08T22:00:00+00:00", "alt_eur": 1.64, "alt_eur_per_kwh": 0.2,
              "delta_eur": 1.48}],
            "tips": [{"id": "base_load", "base_load_w": 125, "year_eur": 270, "per_10w_year_eur": 21.9}]
          }
        }
        """.data(using: .utf8)!

        let report = try JSONDecoder.ems.decode(ReportSnapshot.self, from: json)

        XCTAssertEqual(report.gas?.eur, 49.4)
        XCTAssertEqual(report.gas?.co2Kg, 67.6)
        let costs = try XCTUnwrap(report.costs)
        XCTAssertTrue(costs.hasPrices)
        XCTAssertEqual(costs.baseLoadW, 125)
        XCTAssertEqual(costs.byConsumer.map(\.key), ["car", "base"])
        XCTAssertEqual(costs.expensiveMoments.first?.deltaEur, 1.48)
        XCTAssertEqual(costs.expensiveMoments.first?.altStart, "2026-12-08T22:00:00+00:00")
        XCTAssertEqual(costs.tips.first?.per10wYearEur, 21.9)
    }

    func testFinanceSnapshotDecodesDaysAndTotals() throws {
        let json = """
        {
          "period": "week",
          "label": "2026-W27",
          "partial": false,
          "days": [
            {
              "day": "2026-07-01",
              "has_data": true,
              "price_coverage": 1.0,
              "grid_cost_eur": 1.20,
              "battery_cost_eur": 0.14,
              "baseline_cost_eur": 1.80,
              "saved_eur": 0.46,
              "grid_import_kwh": 5.2,
              "grid_export_kwh": 0.2
            }
          ],
          "totals": {
            "grid_cost_eur": 1.20,
            "battery_cost_eur": 0.14,
            "saved_eur": 0.46,
            "days_with_prices": 1,
            "days_with_data": 1
          }
        }
        """.data(using: .utf8)!

        let finance = try JSONDecoder.ems.decode(FinanceSnapshot.self, from: json)

        XCTAssertEqual(finance.days.count, 1)
        XCTAssertEqual(finance.days[0].savedEur, 0.46)
        XCTAssertEqual(finance.totals.daysWithData, 1)
        XCTAssertEqual(finance.totals.savedEur, 0.46)
    }
}
