import Foundation
import XCTest
@testable import EMSControlCore

final class APIClientTests: XCTestCase {
    func testPlugReportHonoursDateAndOfflineReadings() async throws {
        let data = Data("""
        {"devices":[{"id":"d","name":"Oven","room":"","kind":"other","platform":"ha","parent":"",
        "watts":null,"value":0,"cost":null,"partial":true,"estimated":false,"offline":true,"series":[]}],
        "editable":false,"conflict":false,"kinds":[],"parents":[]}
        """.utf8)
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        let report = try await client.plugReport(.week, anchor: "2026-12-29")
        XCTAssertEqual(transport.lastRequest?.url?.query, "period=week&date=2026-12-29")
        XCTAssertEqual(report.devices.first?.value, 0)
        XCTAssertNil(report.devices.first?.watts)
        XCTAssertFalse(report.editable)
    }

    func testPlugPairingCarriesOpaqueSelectionOnly() async throws {
        let transport = RecordingTransport(data: Data(#"{"confirm":true}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        var draft = PlugDraft()
        draft.id = "temporary-choice"
        draft.action = "check"
        let reply = try await client.updatePlug(draft)
        XCTAssertEqual(reply.confirm, true)
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/settings/plugs")
        let bytes = try XCTUnwrap(transport.lastRequest?.httpBody)
        let fields = try JSONDecoder().decode([String:String].self, from: bytes)
        XCTAssertEqual(fields["id"], "temporary-choice")
        XCTAssertNil(fields["token"])
    }

    func testDeviceOverviewKeepsUnknownApartFromZero() async throws {
        let data = Data("""
        {"as_of":"2027-01-01T12:00:00+00:00","demo":false,"editable":true,"appliances_pending":false,
        "source_changes":[{"role":"ev","active":[{"nl":"Meter","en":"Meter"}],
        "saved":[{"nl":"Garage","en":"Garage"}]}],"devices":[
        {"id":"plug-a","kind":"plug","name":{"nl":"Droger","en":"Dryer"},"brand":"Shelly","model":"Plug S",
        "room":"","state":"fresh","parts":[],"plug":"a","purpose":"appliance","access_lost":false,
        "settings":[{"key":"led","name":{"nl":"Lampje","en":"Light"},"value":"off","confirm":"","allowed":true,
        "options":[{"key":"off","name":{"nl":"Uit","en":"Off"}}]}],
        "actions":[{"key":"turn_off","name":{"nl":"Zet uit","en":"Turn off"},"confirm":true,"allowed":false}],
        "entities":[{"key":"power","name":{"nl":"Vermogen","en":"Power"},"unit":"W","extra":false,"value":0,
        "text":null,"estimated":false,"state":"fresh","at":"2027-01-01T12:00:00.123456+00:00"},
        {"key":"voltage","name":{"nl":"Spanning","en":"Voltage"},"unit":"V","extra":true,"value":null,
        "text":null,"estimated":false,"state":"missing","at":null}]}]}
        """.utf8)
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        let overview = try await client.deviceOverview()
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/devices")
        XCTAssertEqual(overview.sourceChanges?.first?.active.first?.nl, "Meter")
        XCTAssertEqual(overview.sourceChanges?.first?.saved.first?.en, "Garage")
        let plug = try XCTUnwrap(overview.devices.first)
        XCTAssertEqual(plug.main.first?.value, 0)
        XCTAssertNil(plug.more.first?.value)
        XCTAssertEqual(plug.more.first?.isMissing, true)
        XCTAssertEqual(plug.actions.first?.allowed, false)
        XCTAssertTrue(plug.offered.isEmpty)
        XCTAssertNil(plug.isOn)
        XCTAssertEqual(plug.summary.map(\.key), ["power"])
        XCTAssertEqual(plug.accessLost, false)
        XCTAssertEqual(plug.lastReading, Date(timeIntervalSince1970: 1_798_804_800))
    }

    func testPlugRefusalKeepsItsReason() async throws {
        let transport = RecordingTransport(data: Data(#"{"detail":"locked"}"#.utf8), status: 422)
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        do {
            try await client.runPlug(PlugCommand(id: "a", action: "turn_off", confirm: true))
            XCTFail("A refusal must throw")
        } catch let refusal as PlugRefusal {
            XCTAssertEqual(refusal.detail, "locked")
        }
    }

    func testPowerDirectionDependsOnTheDevice() {
        XCTAssertEqual(PowerDirection(kind: "grid", watts: -420), .exporting)
        XCTAssertEqual(PowerDirection(kind: "battery", watts: -420), .charging)
        XCTAssertNil(PowerDirection(kind: "plug", watts: 85))
        XCTAssertNil(PowerDirection(kind: "grid", watts: nil))
    }

    func testPlugCommandIsOneTap() async throws {
        let transport = RecordingTransport(data: Data(#"{"ok":true}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        try await client.runPlug(PlugCommand(id: "a", action: "turn_off", confirm: true))
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/settings/plugs/command")
        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let fields = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(fields["action"] as? String, "turn_off")
        XCTAssertEqual(fields["confirm"] as? Bool, true)
    }

    func testTrialZIPUsesAuthenticatedLocalReadAndRejectsFallbackHTML() async throws {
        let zip = Data([0x50, 0x4b, 0x03, 0x04, 0x14, 0x00])
        let transport = RecordingTransport(data: zip)
        let url = URL(string: "http://ems.local:8080")!
        let client = APIClient(baseURL: url, token: "test", transport: transport)
        let body = try await client.fetchTrialArchive()
        XCTAssertEqual(body, zip)
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/car/trial-export")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer test")
        let old = RecordingTransport(data: Data("<html>".utf8))
        do {
            _ = try await APIClient(baseURL: url, transport: old).fetchTrialArchive()
            XCTFail("Unexpected HTML saved as ZIP")
        } catch APIClientError.invalidResponse {}
    }

    func testTibberComparisonIsOptionalAndKeepsExclusions() throws {
        let json = #"{"enabled":true,"parallel":{"declared":true,"source":"tibber","tracking":false,"meter":true,"reader":true,"balancing":true,"sessions":[{"departure":"a","target":80,"measured_eur":2,"planned_eur":3,"measured_kwh":10},{"departure":"b","target":80,"reason":"gap"}]}}"#
        let plan = try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: Data(json.utf8))
        XCTAssertEqual(plan.parallel?.sessions.map { $0.comparable }, [true, false])
        XCTAssertEqual(plan.parallel?.sessions.first?.measuredKwh, 10)
        XCTAssertNil(CarPlanSnapshot.empty.parallel)
        var s = InstallationSettings(values: ["ev.tibber_smart_charging": .bool(false)], defaults: [:], access: .admin)
        s.select(.tibberSmart, .bool(true))
        XCTAssertEqual(s.changes(for: .car, winter: true), ["ev.tibber_smart_charging": .bool(true)])
    }

    func testChargingProfilePeriodsAndArchive() throws {
        let json = #"""
        {"enabled":true,"parallel":{"declared":true,"source":"tibber","tracking":false,"meter":true,
        "capture":{"code":"started","summary":{"nl":"Laden","en":"Charging"},"guide":{"nl":"Geen plan","en":"No plan"}},
        "reader":true,"balancing":true,"profile":{"days":28,"review_minimum":10,"minimum":5,
        "samples":5,"comparable":7,"departures":8,"sessions":11,"session_kwh":105.2,"active_w":8500,
        "evaluation":{"confirmed":7,"below":0,"unknown":1,"compared":7,"cheaper":3,"dearer":2,
            "measured_cents":312,"planned_cents":350,"excluded":{"gap":1},
            "candidate":{"count":2,"initial":105,"trial":100,"measured":120,"cheaper":1,"dearer":0,
                "solar_wh":1243,"measured_solar_wh":59,"excluded":{"missing":5}},
            "rolling":{"count":0,"initial":null,"measured":null,"revised":null,"excluded":{"limit":1}}},
        "efficiency_pct":89.1,"learned":true,"review":false},"sessions":[
        {"departure":"a","target":80,"age_days":6,"matched":true,
         "assumptions":{"personal":true,"assumed_w":7200,"efficiency":0.91}},
        {"departure":"b","target":80,"age_days":7,"matched":true},
        {"departure":"c","target":80,"age_days":14,"matched":true,"reason":"gap"},
        {"departure":"d","target":80,"age_days":2,"matched":false}]}}
        """#
        let car = try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: Data(json.utf8))
        let data = try XCTUnwrap(car.parallel)
        XCTAssertEqual(data.sessions.first?.assumptions?.assumedW, 7200)
        XCTAssertEqual(data.capture?.code, "started")
        XCTAssertEqual(data.capture?.guide.en, "No plan")
        XCTAssertEqual(data.profile?.activeW, 8500)
        XCTAssertEqual(data.profile?.reviewMinimum, 10)
        XCTAssertEqual(data.profile?.evaluation?.plannedCents, 350)
        XCTAssertEqual(data.profile?.evaluation?.excluded["gap"], 1)
        let candidate = try XCTUnwrap(data.profile?.evaluation?.candidate)
        XCTAssertEqual(candidate.measuredSolarWh, 59)
        XCTAssertEqual(candidate.trial, 100)
        XCTAssertEqual(candidate.excluded["missing"], 5)
        let rolling = try XCTUnwrap(data.profile?.evaluation?.rolling)
        XCTAssertEqual(rolling.excluded?["limit"], 1)
        XCTAssertNil(rolling.revised)
        XCTAssertEqual(data.history(days: 7).count, 1)
        XCTAssertEqual(data.history(days: 14).count, 2)
        XCTAssertEqual(data.history(days: 28).count, 3)
        XCTAssertEqual(data.history(days: 0).count, 4)
    }

    func testSavedTrialAndActualReceipt() throws {
        let json = #"""
        {"enabled":true,"parallel":{"declared":true,"source":"tibber","tracking":true,"meter":true,
         "reader":true,"balancing":true,"active":{"start":"a","departure":"b","target":80,"soc":40,
         "restored":true,"scenarios":[{"sun_pct":50,"complete":false,"windows":[],"home_kwh":2,
         "generation_kwh":4,"battery_kwh":1,"solar_kwh":1,"grid_kwh":20}]},
         "sessions":[{"departure":"c","target":80,"reached":"d","level_pct":81,
         "measured_windows":[{"start":"e","end":"f","solar":true}],
         "receipt":{"state":"matched","joulo_wh":20000,"transactions":2,"fee":0,"cost":230}}]}}
        """#
        let car = try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: Data(json.utf8))
        let active = try XCTUnwrap(car.parallel?.active)
        XCTAssertTrue(active.restored)
        XCTAssertEqual(active.scenarios.first?.sunPct, 50)
        XCTAssertNil(active.scenarios.first?.costEur)
        let session = try XCTUnwrap(car.parallel?.sessions.first)
        XCTAssertEqual(session.receipt?.fee, 0)
        XCTAssertEqual(session.receipt?.jouloWh, 20000)
        XCTAssertEqual(session.measuredWindows?.first?.solar, true)
        XCTAssertFalse(session.comparable)
    }

    func testTibberRelaySteps() throws {
        func step(_ json: String) throws -> TibberVehicleStatus {
            try JSONDecoder.ems.decode(TibberVehicleStatus.self, from: Data(json.utf8))
        }
        XCTAssertEqual(try step(#"{"relay_callback":"https://example.test/return"}"#).relayCallback, "https://example.test/return")
        let start = try step(#"{"relay":true,"check":"012345","flow":"private"}"#)
        XCTAssertEqual(start.check, "012345")
        XCTAssertEqual(start.relay, true)
        XCTAssertEqual(try step(#"{"waiting":true,"flow":"private"}"#).waiting, true)
        XCTAssertEqual(try step(#"{"resume_flow":"pending"}"#).resumeFlow, "pending")
        let rejected = try step(#"{"failed_flow":"attempt","resume_error":"client_auth"}"#)
        XCTAssertEqual(rejected.resumeError, "client_auth")
        XCTAssertNil(rejected.resumeFlow)
        XCTAssertNil(rejected.diagnostics)
        let report = try step(#"{"diagnostics":{"fields":[{"field":"connector.status","shape":"null","group":"attributes"}],"other":0,"other_dates":0,"contact":"older","missing":[],"retention_days":30,"resolutions":["day"]}}"#)
        let malformed = try step(#"{"status":"current","pct":0,"diagnostics":{"fields":false}}"#)
        XCTAssertNil(malformed.diagnostics)
        XCTAssertEqual(malformed.pct, 0)
        XCTAssertEqual(report.diagnostics?.retentionDays, 30)
        XCTAssertEqual(report.diagnostics?.fields.first?.shape, "null")
        XCTAssertNil(try step(#"{"status":"unlinked"}"#).relayCallback)
    }

    func testTibberVehicleLastKnownIsNotAnAnchor() throws {
        let data = Data(#"{"enabled":true,"needs_anchor":true,"tibber_vehicle":{"status":"older","linked":true,"pct":0,"reported_at":"2026-12-21T09:00:00Z","estimated_pct":9.2}}"#.utf8)
        let car = try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: data)
        XCTAssertNil(car.soc)
        XCTAssertEqual(car.tibberVehicle?.pct, 0)
        XCTAssertEqual(car.tibberVehicle?.estimatedPct, 9.2)
        XCTAssertEqual(car.tibberVehicle?.reportedAt, "2026-12-21T09:00:00Z")
        XCTAssertEqual(car.needsAnchor, true)
    }

    func testVehicleBatteryOptionalSourceAndOfflineReading() throws {
        let reading = Data(#"{"enabled":true,"soc":{"soc_pct":0,"source_label":"Tibber"},"charging_phases":3,"minimum_kw":4.14}"#.utf8)
        let car = try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: reading)
        XCTAssertEqual(car.soc?.sourceLabel, "Tibber")
        XCTAssertEqual(car.soc?.socPct, 0)
        XCTAssertEqual(car.chargingPhases, 3)
        XCTAssertEqual(car.minimumKw, 4.14)
        let unavailable = Data(#"{"enabled":true,"vehicle_issue":"unavailable","needs_anchor":true}"#.utf8)
        let unresolved = try JSONDecoder.ems.decode(CarPlanSnapshot.self, from: unavailable)
        XCTAssertEqual(unresolved.vehicleIssue, "unavailable")
        XCTAssertNil(unresolved.soc)
    }

    func testCarAllowsExactlyOneSource() {
        var settings = InstallationSettings(values: ["ev.soc_source": .string("manual")], defaults: [:], access: .admin)
        settings.select(.carSource, .string("tibber"))
        settings.select(.carSource, .string("home_assistant"))
        settings.select(.carSource, .string("tibber,home_assistant"))
        XCTAssertEqual(settings.changes(for: .car, winter: true), ["ev.soc_source": .string("home_assistant")])
    }

    func testHomePreferencesDoNotSendLayoutOrConnectionDetails() async throws {
        for action in ["appearance", "journey"] {
            let response = action == "appearance" ? #"{"revision":7,"code":"2132"}"# :
                #"{"revision":7,"step":"find","kinds":["p1","battery"]}"#
            let transport = RecordingTransport(data:Data(response.utf8))
            let client = APIClient(baseURL: URL(string:"http://ems.local:8080")!, transport:transport)
            if action == "appearance" {
                let saved = try await client.shareAppearance(.demo,code:"2132",revision:6)
                XCTAssertEqual(saved.code,"2132")
            } else {
                var progress = InstallationJourney()
                progress.revision = 6
                progress.step = "find"
                progress.kinds.append("battery")
                let saved = try await client.saveJourney(.demo,progress:progress)
                XCTAssertEqual(saved.kinds,progress.kinds)
            }
            let request = try XCTUnwrap(transport.lastRequest)
            XCTAssertEqual(request.httpMethod,"POST")
            XCTAssertEqual(request.url?.path,"/api/settings/house")
            let data = try XCTUnwrap(request.httpBody)
            let json = try XCTUnwrap(JSONSerialization.jsonObject(with:data) as? [String:Any])
            XCTAssertEqual(json["revision"] as? Int,6)
            XCTAssertEqual(json["action"] as? String,action)
            XCTAssertEqual(json.keys.sorted(),action == "appearance" ?
                ["action","code","revision"] : ["action","kinds","revision","step"])
        }
    }

    func testHouseMovesClearDetachedScopesAndDoNotCreateCycles() {
        var demo = HouseSnapshot.demo
        var house = demo.layout
        guard let carIndex = house.nodes.firstIndex(where: { $0.id == "car" }) else { return XCTFail() }
        house.nodes[carIndex].scope = "garage"
        let car = house.nodes[carIndex]
        house.move(car, to: "car")
        XCTAssertEqual(house.nodes[carIndex].parent, "garage")
        house.move(car, to: "grid")
        XCTAssertEqual(house.nodes[carIndex].scope, "")
        XCTAssertEqual(house.ordered.count, house.nodes.count)
        demo.demoChange(.preview, to: house)
        XCTAssertTrue(demo.report.issues.contains { $0.code == "overlap" })
        XCTAssertNotEqual(demo.active, demo.layout)
        demo.demoChange(.discard, to: house)
        XCTAssertEqual(demo.report.total, 7000)
        XCTAssertEqual(demo.report.residual["garage"], 400)
    }

    func testHouseDraftRoundTripKeepsRevisionAndLimits() async throws {
        let response = """
        {"layout":{"nodes":[{"id":"grid","kind":"grid","name":"P1","location":"",
          "parent":"","phase":"L123","limits":{"L1":4000},"source":"grid","witness":"",
          "balancing":false,"scope":"","group":false,"external":false}],
          "heating":"pump","water":"boiler","comfort":""},
          "active":null,"draft":false,"revision":7,"editable":true,"fuse":"3x25",
          "power":{"grid":250},"labels":{},"report":{"issues":[],"residual":{"grid":250},"total":250}}
        """
        let transport = RecordingTransport(data: Data(response.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        let home = try await client.houseLayout()
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        var layout = home.layout
        layout.nodes[0].name = "Meterkast"
        _ = try await client.houseLayout(.draft, current: home, layout: layout)
        let request = try XCTUnwrap(transport.lastRequest)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/settings/house")
        struct Saved: Decodable {
            let action: String
            let revision: Int
            let layout: HouseLayout
        }
        let saved = try JSONDecoder().decode(Saved.self, from: XCTUnwrap(request.httpBody))
        XCTAssertEqual(saved.action, "draft")
        XCTAssertEqual(saved.revision, 7)
        XCTAssertEqual(saved.layout, layout)
        XCTAssertEqual(saved.layout.nodes.first?.limits["L1"], 4000)
    }

    func testPeblarPairingIsLocalAndNeverReplaysTheTokenOnDisconnect() async throws {
        let json = #"{"layout":{"nodes":[],"heating":"unknown","water":"unknown","comfort":""},"draft":false,"revision":0,"editable":true,"fuse":"unset","power":{},"labels":{},"report":{"issues":[],"residual":{}},"peblar":{"source":"local","revision":4}}"#
        let transport = RecordingTransport(data: Data(json.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)
        var home = try await client.houseLayout()
        let token = String(repeating: "a", count: 64)
        try await client.changePeblar(home: home, ip: "192.168.10.77", token: token)
        let request = try XCTUnwrap(transport.lastRequest)
        XCTAssertEqual(request.url?.path, "/api/settings/house/peblar")
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertNil(request.url?.query)
        let body = try JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String: Any]
        XCTAssertEqual(body?["token"] as? String, token)
        XCTAssertEqual(body?["revision"] as? Int, 4)
        XCTAssertEqual(body?["observe"] as? Bool, false)
        try await client.changePeblar(home: home, disconnect: true, token: token)
        let unlink = try XCTUnwrap(transport.lastRequest?.httpBody)
        XCTAssertFalse(String(decoding: unlink, as: UTF8.self).contains(token))
        home.editable = false
        do {
            try await client.changePeblar(home: home, token: token)
            XCTFail("Read-only profile accepted")
        } catch { }
        XCTAssertEqual(transport.lastRequest?.httpBody, unlink)
    }

    func testDeviceReviewsPreserveZeroAndUnknown() async throws {
        let home = HouseSnapshot.demo
        let url = URL(string: "http://ems.local")!
        let battery = #"{"towers":[{"ip":"192.168.10.70","soc_pct":0,"ac_limit_w":1800,"capacity_kwh":5.4}],"total_kwh":null,"ems":{"usable_kwh":10.8}}"#
        let transport = RecordingTransport(data: Data(battery.utf8))
        let client = APIClient(baseURL: url, transport: transport)
        let result = try await client.reviewBattery(home)
        XCTAssertNil(result.totalKwh)
        XCTAssertEqual(result.towers.first?.socPct, 0)
        XCTAssertEqual(result.towers.first?.acLimitW, 1800)
        XCTAssertEqual(result.ems.usableKwh, 10.8)
        let meter = #"{"model":"HWE-KWH3","source":"device:homewizard:abc","watts":0}"#
        let second = APIClient(baseURL: url, transport: RecordingTransport(data: Data(meter.utf8)))
        let reading = try await second.checkMeter(home, ip: "192.168.10.77")
        XCTAssertEqual(reading?.watts, 0)
    }

    func testChargerReviewRequiresSeparateConfirmation() async throws {
        let json = #"{"layout":{"nodes":[],"heating":"unknown","water":"unknown","comfort":""},"draft":false,"revision":6,"editable":true,"fuse":"unset","power":{},"labels":{},"report":{"issues":[],"residual":{}},"peblar":{"source":"local","revision":4}}"#
        let home = try JSONDecoder().decode(HouseSnapshot.self, from: Data(json.utf8))
        let payload = #"{"proof":"example","fuse":"3x25","primary":"ev","scope":"","phases":3,"limit_ma":8000,"power_w":0,"circuit_a":16,"balance":false,"ev":true}"#
        let transport = RecordingTransport(data: Data(payload.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)
        let proposal = try await client.changePeblar(home: home, inspect: true)
        XCTAssertEqual(proposal?.limitMa, 8000)
        XCTAssertEqual(proposal?.circuitA, 16)
        try await client.changePeblar(home: home, review: proposal, sameMeter: true)
        let data = try XCTUnwrap(transport.lastRequest?.httpBody)
        let body = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        XCTAssertEqual(body?["action"] as? String, "pair")
        XCTAssertEqual(body?["proof"] as? String, "example")
        XCTAssertEqual(body?["house_revision"] as? Int, 6)
        XCTAssertEqual(body?["same_meter"] as? Bool, true)
    }

    func testHousePreservesMeterKeys() async throws {
        let json = #"{"layout":{"nodes":[],"heating":"unknown","water":"unknown","comfort":""},"draft":false,"revision":0,"editable":false,"fuse":"unset","power":{"device:garage_a":420},"labels":{},"report":{"issues":[],"residual":{}}}"#
        let client = APIClient(baseURL: URL(string:"http://ems.local:8080")!,
                               transport:RecordingTransport(data:Data(json.utf8)))
        let data = try await client.houseLayout()
        XCTAssertEqual(data.power["device:garage_a"], 420)
        do {
            _ = try await client.houseLayout(.activate, current:data, layout:data.layout)
            XCTFail("Read-only profile accepted")
        } catch { }
    }

    func testSampleDayChargingAndTariffComparisonAgreeWithChart() throws {
        let day = BatteryDay.demo(yesterday: false, dutch: true)
        let event = try XCTUnwrap(day.events.first { $0.icon == "grid_charge" })
        let shift = try XCTUnwrap(day.shift)
        XCTAssertEqual(event.time, shift.later)
        XCTAssertEqual(day.nearest(event.minute)?.price, shift.laterRate)
        XCTAssertEqual(day.nearest(event.minute)?.soc, 5)
        XCTAssertGreaterThan(try XCTUnwrap(day.nearest(event.minute + 15)?.soc), 5)
    }

    func testPersonalDayTariffsAndObservations() async throws {
        let json = """
        {"date":"2026-12-15","duration":1440,"points":[],"events":[],
         "pattern":{"days":3,"higher":2,"midday_kwh":1.1,"evening_kwh":1.2},
         "shift":{"first":"10:15","later":"14:00","first_rate":0.23,"later_rate":-0.01}}
        """
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!,
                               transport: RecordingTransport(data: Data(json.utf8)))
        let day = try await client.fetchBatteryDay(yesterday: false, dutch: false)
        XCTAssertEqual(day.pattern?.eveningKwh, 1.2)
        XCTAssertEqual(day.shift?.laterRate, -0.01)
    }

    func testBatteryDayKeepsMissingReadingsAndDistinctGoalEvents() async throws {
        let json = """
        {"date":"2026-12-15","duration":1440,"now":null,
         "points":[{"minute":255,"time":"04:15","soc":null,"price":-0.01,"kind":"missing"},
                   {"minute":270,"time":"04:30","soc":44,"price":0.31,"kind":"actual"}],
         "events":[{"minute":270,"time":"04:30","kind":"outcome","icon":"goal",
                    "title":"Doel gemist","why":"44%","detail":"","measured":44,"target":50}],
         "goal":null}
        """
        let transport = RecordingTransport(data: Data(json.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        let day = try await client.fetchBatteryDay(yesterday: true, dutch: true)
        XCTAssertNil(day.pattern)
        XCTAssertNil(day.shift)
        XCTAssertEqual(day.initial, 270)
        XCTAssertEqual(day.nearest(268)?.soc, 44)
        XCTAssertNil(day.nearest(256)?.soc)
        XCTAssertNil(day.eventIndex(at: 255))
        XCTAssertEqual(day.eventIndex(at: 270), 0)
        XCTAssertEqual(day.events.first?.target, 50)
        XCTAssertEqual(day.events.first?.measured, 44)
        XCTAssertEqual(transport.lastRequest?.url?.query, "day=yesterday&language=nl")
    }

    func testRegisterPushDeviceSendsDeviceMetadataAndBearer() async throws {
        let transport = RecordingTransport(data: Data(#"{"registered":true,"apns_configured":false}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let result = try await client.registerPushDevice(
            token: "00ab", env: "sandbox", topic: "com.jeroenniesen.emscontrol.dev"
        )

        XCTAssertTrue(result.registered)
        XCTAssertFalse(result.apnsConfigured)
        try assertPushRequest(transport.lastRequest, method: "POST", path: "/api/push/devices", body: [
            "token": "00ab", "env": "sandbox", "topic": "com.jeroenniesen.emscontrol.dev"
        ])
    }

    func testHoldBatteryFullIsCappedAtEightHoursAndClearSendsNullIntent() async throws {
        let transport = RecordingTransport(data: Data(#"{"intent":"hold_reserve","active":true,"expires_at":"2026-12-13T20:00:00.123456+00:00","seconds_remaining":60}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let state = try await client.holdBatteryFull(hours: 24)
        XCTAssertTrue(state.isHoldingFull)
        var json = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(transport.lastRequest?.httpBody)) as? [String: Any])
        XCTAssertEqual(json["intent"] as? String, "hold_reserve")
        XCTAssertEqual(json["minutes"] as? Int, 480)

        _ = try await client.chargeNow(targetSoc: 80, deadline: Date(timeIntervalSince1970: 1_800_000_000))
        json = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(transport.lastRequest?.httpBody)) as? [String: Any])
        XCTAssertEqual(json["target_soc"] as? Int, 80)
        XCTAssertEqual(json["keep_until_deadline"] as? Bool, true)
        XCTAssertEqual(json["deadline"] as? String, "2027-01-15T08:00:00Z")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/override/must-charge")
    }

    func testPreviewIsReadOnlyAndNotificationChoicesAreSignedWithGoal() async throws {
        let data = Data(#"{"active":true,"preview":{"state":"risk","reason":"time","suggested_pct":42}}"#.utf8)
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc", transport: transport)
        let date = Date(timeIntervalSince1970: 1_800_000_000)
        let preview = try await client.previewCharge(targetSoc: 80, deadline: date)
        XCTAssertEqual(preview?.suggestedPct, 42)
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertTrue(transport.lastRequest?.url?.query?.contains("target_soc=80") == true)
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/override/must-charge")
        _ = try await client.chargeNow(targetSoc: 42, deadline: date, notifyRisk: false, notifySuccess: true)
        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["notify_risk"] as? Bool, false)
        XCTAssertEqual(json["notify_success"] as? Bool, true)
    }

    func testSelectedGoalKeepsServerDeadlineAndRevision() async throws {
        let data = Data(#"""
        {"active":true,"preview":{"state":"risk","revision":"active-1","options":[
          {"kind":"higher","deadline":"2027-01-15T08:00:00Z","limit":0.35,"cost_eur":0.46,
           "import_kwh":1.35,"forecast":[],"moments":[]}]}}
        """#.utf8)
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc", transport: transport)
        let preview = try await client.previewCharge(targetSoc: 80, deadline: Date())
        let option = try XCTUnwrap(preview?.options?.first)
        _ = try await client.chargeNow(targetSoc: 80, deadline: Date(), option: option, revision: preview?.revision)
        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["price_limit"] as? Double, 0.35)
        XCTAssertEqual(json["choice"] as? String, "higher")
        XCTAssertEqual(json["deadline"] as? String, option.deadline)
        XCTAssertEqual(json["revision"] as? String, "active-1")
    }

    func testGoalPriceExampleKeepsCurrentForecastSeparate() throws {
        let json = #"""
        {"created":"2026-12-16T13:00:00Z","updated":"2026-12-16T14:00:00Z",
         "deadline":"2026-12-16T18:00:00Z","target_soc_pct":80,"state":"risk","reason":"price",
         "actual":[],"original":[],"events":[],"forecast":[{"ts":"2026-12-16T18:00:00Z","soc_pct":68}],
         "price_example":{"current_limit":0.30,"example_limit":0.35,"cost_delta_eur":0.46,
         "import_delta_kwh":1.35,"ready_at":"2026-12-16T17:30:00Z",
         "moment":{"ts":"2026-12-16T16:30:00Z","battery_w":-1350,"grid_w":1650,"load_w":300,"solar_w":0},
         "forecast":[{"ts":"2026-12-16T18:00:00Z","soc_pct":80}]}}
        """#
        let goal = try JSONDecoder.ems.decode(GoalProgress.self, from: Data(json.utf8))
        XCTAssertEqual(goal.forecast.last?.socPct, 68)
        XCTAssertEqual(goal.priceExample?.forecast.last?.socPct, 80)
        XCTAssertEqual(goal.priceExample?.costDeltaEur, 0.46)
        let flow = EnergyFlow(example: try XCTUnwrap(goal.priceExample?.moment))
        XCTAssertEqual(flow.grid, -1650)
        XCTAssertEqual(flow.battery, 1350)
        XCTAssertNil(flow.car)
    }

    func testGoalProgressCanBeMissingOrMalformedOnOlderHosts() throws {
        let graph = try JSONDecoder.ems.decode(BatteryPlanGraph.self, from: Data(
            #"{"goal_progress":{"state":"risk"},"actual_soc":[{"ts":"2026-12-16T13:00:00Z","soc_pct":25}]}"#.utf8))
        XCTAssertNil(graph.goalProgress)
        XCTAssertEqual(graph.actualSoc.first?.socPct, 25)
    }

    func testOvernightGoalSurvivesReachingTargetAndDecodesWarnings() throws {
        let saved = try JSONDecoder.ems.decode(MustChargeState.self, from: Data(
            #"{"active":false,"scheduled":true,"target_met":true,"keep_until_deadline":true,"target_soc":50,"deadline":"2026-12-16T03:30:00Z"}"#.utf8))
        XCTAssertTrue(saved.hasRequest)
        XCTAssertEqual(saved.targetMet, true)
        XCTAssertEqual(saved.keepUntilDeadline, true)
        XCTAssertEqual(saved.targetSoc, 50)
        let blocked = try JSONDecoder.ems.decode(MustChargeState.self, from: Data(
            #"{"active":true,"watch_only":true,"unreachable_reason":"Prijsplafond"}"#.utf8))
        XCTAssertEqual(blocked.planningWarning, "Prijsplafond")
        XCTAssertEqual(blocked.watchOnly, true)
        let old = try JSONDecoder.ems.decode(MustChargeState.self, from: Data(
            #"{"active":true,"warning":"Dagplafond"}"#.utf8))
        XCTAssertTrue(old.hasRequest)
        XCTAssertEqual(old.planningWarning, "Dagplafond")
    }

    func testGoalGraphSeparatesEstimateFromDeadlineAndToleratesOlderServers() throws {
        func graph(_ value: String) throws -> BatteryPlanGraph {
            try JSONDecoder.ems.decode(BatteryPlanGraph.self, from: Data(value.utf8))
        }
        let raw = #"{"charge_goal":{"target_soc_pct":50,"state":"planned","deadline":"2026-12-16T03:30:00Z","charge_start":"2026-12-16T03:00:00Z","ready_at":"2026-12-16T03:24:00Z","points":[{"ts":"2026-12-16T03:24:00Z","soc_pct":50}]}}"#
        let goal = try XCTUnwrap(graph(raw).chargeGoal)
        XCTAssertEqual(goal.points.first?.socPct, 50)
        XCTAssertEqual(try XCTUnwrap(goal.due).timeIntervalSince(try XCTUnwrap(goal.expected)), 360)
        XCTAssertNil(try graph(raw.replacingOccurrences(of: "planned", with: "paused")).chargeGoal?.expected)
        XCTAssertNil(try graph(raw.replacingOccurrences(of: "03:24", with: "03:44")).chargeGoal?.expected)
        XCTAssertNil(try graph(#"{"charge_goal":{"state":"unknown"}}"#).chargeGoal)
        XCTAssertNil(try graph("{}").chargeGoal)
    }

    func testNextOccurrenceRollsAPassedTimeToTomorrow() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Europe/Amsterdam")!
        let now = calendar.date(from: DateComponents(year: 2026, month: 12, day: 13, hour: 20))!
        let picked = calendar.date(from: DateComponents(year: 2026, month: 12, day: 13, hour: 7))!
        let next = APIClient.nextOccurrence(of: picked, after: now, calendar: calendar)
        XCTAssertEqual(calendar.dateComponents([.day, .hour], from: next), DateComponents(day: 14, hour: 7))
    }

    func testRegisterPushDeviceSendsCategoriesAndClearsQuietHoursWithNull() async throws {
        let transport = RecordingTransport(data: Data(#"{"registered":true,"apns_configured":true}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        _ = try await client.registerPushDevice(
            token: "00ab", env: "sandbox", topic: "com.jeroenniesen.emscontrol.dev", alerts: true, tips: false,
            extra: PushExtraChoices(car: true, weekly: false)
        )

        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["car"] as? Bool, true)
        XCTAssertEqual(json["weekly"] as? Bool, false)
        XCTAssertTrue(json["quiet_start"] is NSNull)
        XCTAssertTrue(json["quiet_end"] is NSNull)
    }

    func testUnregisterPushDeviceSendsDeviceTokenAndBearer() async throws {
        let transport = RecordingTransport(data: Data(#"{"removed":true}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let result = try await client.unregisterPushDevice(token: "00ab")

        XCTAssertTrue(result.removed)
        try assertPushRequest(transport.lastRequest, method: "DELETE", path: "/api/push/devices", body: ["token": "00ab"])
    }

    func testPushStatusUsesGetWithBearerAndDecodesConfigurationAndCount() async throws {
        let transport = RecordingTransport(data: Data(#"{"apns_configured":true,"devices":1}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let result = try await client.pushStatus()

        XCTAssertTrue(result.apnsConfigured)
        XCTAssertEqual(result.devices, 1)
        try assertPushRequest(transport.lastRequest, method: "GET", path: "/api/push/status")
    }

    func testSendTestPushUsesPostWithoutBodyAndWithBearer() async throws {
        let transport = RecordingTransport(data: Data(#"{"sent":1,"failed":2,"removed":3}"#.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let result = try await client.sendTestPush()

        XCTAssertEqual(result.sent, 1)
        XCTAssertEqual(result.failed, 2)
        XCTAssertEqual(result.removed, 3)
        try assertPushRequest(transport.lastRequest, method: "POST", path: "/api/push/test")
    }

    func testRegisterPushDeviceSurfacesConflictAndInvalidDevice() async throws {
        for code in [409, 422] {
            let transport = StatusCodeTransport(data: Data(), statusCode: code)
            let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
            do {
                _ = try await client.registerPushDevice(token: "00ab", env: "sandbox", topic: "com.jeroenniesen.emscontrol.dev")
                XCTFail("Expected HTTP \(code)")
            } catch let error as APIClientError {
                XCTAssertEqual(error, .httpStatus(code))
            }
        }
    }

    func testSendTestPushSurfacesConflictAndRateLimit() async throws {
        for code in [409, 429] {
            let transport = StatusCodeTransport(data: Data(), statusCode: code)
            let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
            do {
                _ = try await client.sendTestPush()
                XCTFail("Expected HTTP \(code)")
            } catch let error as APIClientError {
                XCTAssertEqual(error, .httpStatus(code))
            }
        }
    }

    private func assertPushRequest(
        _ recordedRequest: URLRequest?, method: String, path: String, body: [String: String]? = nil
    ) throws {
        let request = try XCTUnwrap(recordedRequest)
        XCTAssertEqual(request.httpMethod, method)
        XCTAssertEqual(request.url?.path, path)
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")
        if let body {
            XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
            XCTAssertEqual(try JSONDecoder().decode([String: String].self, from: XCTUnwrap(request.httpBody)), body)
        } else {
            XCTAssertNil(request.httpBody)
        }
    }

    func testAuthorizationHeaderUsesBearerToken() async throws {
        let transport = RecordingTransport(data: statusJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        _ = try await client.fetchStatus()

        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")
    }

    func testFetchStatusUsesProductionPath() async throws {
        let transport = RecordingTransport(data: statusJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        let response = try await client.fetchStatus()

        XCTAssertEqual(response.socPct, 55.0)
        XCTAssertEqual(response.devMode, "mock")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/status")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
    }

    func testStatusUsesServerWritingStateAndDefaultsToWatching() async throws {
        let cases: [(String, StatusSnapshot.WritingState)] = [
            (#""live_writing": true, "live_writing_state": "yes", "dry_run_cause": null"#, .live),
            (#""live_writing": false, "live_writing_state": "starting", "dry_run_cause": "observing""#, .starting),
            (#""live_writing": false, "live_writing_state": "no""#, .watching),
            (#""live_writing": true, "live_writing_state": "yes", "dry_run_cause": "unarmed""#, .watching),
            (#""soc_pct": 42"#, .watching),
        ]
        for (fields, expected) in cases {
            let body = "{\"dry_run\": false, \"dev_mode\": \"live\", \(fields)}"
            let transport = RecordingTransport(data: Data(body.utf8))
            let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)

            let status = try await client.fetchStatus()

            XCTAssertEqual(status.writingState, expected)
        }
    }

    func testWashAdviceCanRecommendStartingBeforeMidnight() async throws {
        let start = Date(timeIntervalSince1970: 22 * 3600 + 30 * 60)
        let prices = try await washPrices(start: start, rates: Array(repeating: 0.25, count: 16))
        XCTAssertEqual(prices.advice(at: start.addingTimeInterval(8 * 60)), .startNow)
    }

    func testWashAdviceCanRecommendWaitingUntilTomorrow() async throws {
        let start = Date(timeIntervalSince1970: 22 * 3600)
        let prices = try await washPrices(
            start: start, rates: Array(repeating: 0.37, count: 8) + Array(repeating: 0.13, count: 8)
        )
        guard case let .wait(windowStart, windowEnd, saving) = prices.advice(at: start) else {
            return XCTFail("Expected a cheaper start after midnight")
        }
        XCTAssertEqual(windowStart, start.addingTimeInterval(2 * 3600))
        XCTAssertEqual(windowEnd, start.addingTimeInterval(4 * 3600))
        XCTAssertEqual(saving, 0.24, accuracy: 0.00001)
    }

    func testWashAdviceNeedsACompleteBaselineAndRealPrices() async throws {
        let start = Date(timeIntervalSince1970: 22 * 3600)
        let rates = Array(repeating: 0.25, count: 16)
        let withGap = try await washPrices(start: start, rates: rates, backupSlot: 2)
        XCTAssertNil(withGap.advice(at: start))
        let fixed = try await washPrices(start: start, rates: rates, fixedBackup: true)
        XCTAssertNil(fixed.advice(at: start))
    }

    private func washPrices(
        start: Date, rates: [Double], backupSlot: Int? = nil, fixedBackup: Bool = false
    ) async throws -> WashAdvicePrices {
        let slots: [[String: Any]] = rates.enumerated().map { index, rate in
            [
                "start": start.addingTimeInterval(Double(index) * 900).ISO8601Format(),
                "eur_per_kwh": rate, "origin": index == backupSlot ? "fixed_backup" : "live",
            ]
        }
        let data = try JSONSerialization.data(withJSONObject: [
            "slots": slots, "serving_fixed_backup": fixedBackup,
        ])
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)
        let prices = try await client.fetchWashAdvicePrices()
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/prices")
        return prices
    }

    // Dashboard alignment: "Stroom nu" from the same /api/prices fetch as the wash advice.
    func testPersonalDayUsesHomeEveningAndExpiresWithoutChangingPrices() throws {
        let json = #"""
        {"personal_day":{"zone":"Europe/Amsterdam","generated_at":"2026-07-10T15:59:00Z",
         "day":"2026-07-10","weekend":false,"away":false,
         "windows":{"late":{"start":"2026-07-10T16:30:00Z","end":"2026-07-10T18:30:00Z","cost":0.2,"baseline":0.23,"saving":0.03}},
         "tomorrow":{"day":"2026-07-11","weekend":true,"away":true,"windows":{}}}}
        """#
        let prices = try JSONDecoder.ems.decode(PriceOverview.self, from:Data(json.utf8))
        let personal = try XCTUnwrap(prices.personalDay)
        let now = try XCTUnwrap(ISOTimestamp.parse(personal.generatedAt))
        XCTAssertEqual(personal.target(at:now)?.windows["late"]?.cost,0.2)
        XCTAssertEqual(personal.target(at:now.addingTimeInterval(60))?.away,true)
        XCTAssertNil(personal.target(at:now.addingTimeInterval(1200)))
        let holiday = json.replacingOccurrences(of: #""away":false"#, with: #""away":true"#)
        let paused = try JSONDecoder.ems.decode(PriceOverview.self, from:Data(holiday.utf8))
        XCTAssertEqual(paused.personalDay?.target(at:now.addingTimeInterval(60))?.day,personal.day)
        let old = try JSONDecoder.ems.decode(PriceOverview.self,from:Data(#"{"slots":[],"personal_day":{}}"#.utf8))
        XCTAssertNil(old.personalDay)
        XCTAssertEqual(old.slots?.count,0)
    }

    func testPriceOverviewStatusUsesServerTiersAndBands() async throws {
        let start = Date(timeIntervalSince1970: 1_797_026_400) // a quarter-hour boundary
        let iso = { (offset: Int) in start.addingTimeInterval(Double(offset) * 900).ISO8601Format() }
        let data = try JSONSerialization.data(withJSONObject: [
            "serving_fixed_backup": false,
            "slots": [
                ["start": iso(0), "eur_per_kwh": 0.12, "origin": "live", "tier": "normal"],
                ["start": iso(1), "eur_per_kwh": 0.08, "origin": "live", "tier": "cheap"],
                ["start": iso(2), "eur_per_kwh": 0.45, "origin": "live", "tier": "expensive"],
            ],
            "bands": [
                ["start": iso(0), "end": iso(1), "tier": "normal", "min_eur_per_kwh": 0.12, "max_eur_per_kwh": 0.12],
                ["start": iso(1), "end": iso(2), "tier": "cheap", "min_eur_per_kwh": 0.08, "max_eur_per_kwh": 0.08],
                ["start": iso(2), "end": iso(3), "tier": "expensive", "min_eur_per_kwh": 0.45, "max_eur_per_kwh": 0.45],
            ],
        ])
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)
        let prices = try await client.fetchPriceData()
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/prices")

        let now = try XCTUnwrap(prices.overview.status(at: start.addingTimeInterval(60)))
        XCTAssertEqual(now.eurPerKwh, 0.12)
        XCTAssertEqual(now.tier, .normal)
        XCTAssertEqual(now.cheap?.start, start.addingTimeInterval(900))
        XCTAssertEqual(now.cheap?.isNow, false)
        XCTAssertEqual(now.cheap?.minEurPerKwh, 0.08)
        XCTAssertEqual(now.expensive?.start, start.addingTimeInterval(1800))

        let inCheap = try XCTUnwrap(prices.overview.status(at: start.addingTimeInterval(1000)))
        XCTAssertEqual(inCheap.tier, .cheap)
        XCTAssertEqual(inCheap.cheap?.isNow, true)
        XCTAssertEqual(inCheap.cheap?.end, start.addingTimeInterval(1800))

        XCTAssertNil(prices.overview.status(at: start.addingTimeInterval(3 * 900)))

        let windows = prices.overview.bandWindows(in: start.addingTimeInterval(1200)...start.addingTimeInterval(3 * 900))
        XCTAssertEqual(windows.map(\.tier), [.cheap, .expensive])
        XCTAssertEqual(windows.first?.start, start.addingTimeInterval(1200)) // clipped to the range
    }

    func testPriceOverviewFromOlderServerShowsPriceWithoutLabels() async throws {
        let start = Date(timeIntervalSince1970: 1_797_026_400)
        let data = try JSONSerialization.data(withJSONObject: [
            "serving_fixed_backup": false,
            "slots": [["start": start.ISO8601Format(), "eur_per_kwh": 0.21, "origin": "live"]],
        ])
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: RecordingTransport(data: data))
        let overview = try await client.fetchPriceData().overview
        let status = try XCTUnwrap(overview.status(at: start))
        XCTAssertEqual(status.eurPerKwh, 0.21)
        XCTAssertNil(status.tier)
        XCTAssertNil(status.cheap)
        XCTAssertFalse(status.fixedBackup)
    }

    func testPriceOverviewOnFixedBackupHasNoWindows() async throws {
        let start = Date(timeIntervalSince1970: 1_797_026_400)
        let data = try JSONSerialization.data(withJSONObject: [
            "serving_fixed_backup": true,
            "slots": [["start": start.ISO8601Format(), "eur_per_kwh": 0.30, "origin": "fixed_backup"]],
            "bands": [],
        ])
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: RecordingTransport(data: data))
        let overview = try await client.fetchPriceData().overview
        let status = try XCTUnwrap(overview.status(at: start))
        XCTAssertTrue(status.fixedBackup)
        XCTAssertNil(status.tier)
    }

    // Dashboard alignment: one wash advice from the server (?horizon=24h), app estimate as fallback.
    func testApplianceTipAheadDecodesSharedAdvice() async throws {
        let start = Date(timeIntervalSince1970: 1_797_026_400)
        let data = try JSONSerialization.data(withJSONObject: [
            "horizon_hours": 24,
            "advice": [
                "kind": "shift", "start": start.addingTimeInterval(3600).ISO8601Format(),
                "end": start.addingTimeInterval(3 * 3600).ISO8601Format(), "saving_eur": 0.27,
                "avg_eur_per_kwh": 0.08, "assumed_kwh": 2.2, "uses_solar": true,
                "time_zone": "Europe/Amsterdam", "quiet_hours": "22:00-07:00",
            ],
        ])
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)
        let response = try await client.fetchApplianceTipAhead()
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/appliance-tip")
        XCTAssertEqual(transport.lastRequest?.url?.query, "horizon=24h")
        XCTAssertEqual(response.horizonHours, 24)
        let tip = try XCTUnwrap(response.advice)
        XCTAssertTrue(tip.usesSolar)
        XCTAssertTrue(tip.respectsQuietHours)
        XCTAssertEqual(tip.washAdvice(at: start),
                       .wait(start: start.addingTimeInterval(3600), end: start.addingTimeInterval(3 * 3600), savingEUR: 0.27))
        XCTAssertEqual(tip.washAdvice(at: start.addingTimeInterval(4000)), .startNow)
        XCTAssertNil(tip.washAdvice(at: start.addingTimeInterval(3 * 3600)))
    }

    func testApplianceTipFromOlderServerHasNoHorizon() async throws {
        let data = try JSONSerialization.data(withJSONObject: ["advice": NSNull()])
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: RecordingTransport(data: data))
        let response = try await client.fetchApplianceTipAhead()
        XCTAssertNil(response.horizonHours)
        XCTAssertNil(response.advice)
    }

    func testUsageTodaySplitsHouseUseBySource() async throws {
        let data = try JSONSerialization.data(withJSONObject: [
            "date": "2026-12-11", "has_data": true, "home_kwh": 9.6, "car_kwh": 0.0,
            "battery_to_home": 4.8, "solar_to_home": 2.1, "grid_to_home": 2.7,
        ])
        let transport = RecordingTransport(data: data)
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)
        let usage = try await client.fetchUsageToday()
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/energy-distribution")
        XCTAssertEqual(usage.totalKwh, 9.6)
        let parts = try XCTUnwrap(usage.parts)
        XCTAssertEqual(parts.map(\.source), [.battery, .solar, .grid])
        XCTAssertEqual(parts[0].share, 0.5, accuracy: 0.001)

        let empty = UsageToday(hasData: false, homeKwh: nil, carKwh: nil, solarToHome: nil,
                               batteryToHome: nil, gridToHome: nil)
        XCTAssertNil(empty.parts)
    }

    // Yesterday's total must not stay under "today" after midnight until the next refresh.
    @MainActor
    func testUsageTodayIsHiddenOnceTheDayTurns() async throws {
        let data = try JSONSerialization.data(withJSONObject: [
            "date": "2026-12-11", "has_data": true, "home_kwh": 9.6,
            "battery_to_home": 4.8, "solar_to_home": 2.1, "grid_to_home": 2.7,
        ])
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: RecordingTransport(data: data))
        let store = DashboardStore(client: client)
        await store.refreshUsageToday()
        XCTAssertNotNil(store.usageTodayIfCurrent(at: Date()))
        let tomorrow = try XCTUnwrap(Calendar.current.date(byAdding: .day, value: 1, to: Date()))
        XCTAssertNil(store.usageTodayIfCurrent(at: tomorrow))
    }

    func testFetchDecisionDecodesHomeState() async throws {
        let transport = RecordingTransport(data: decisionJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        let response = try await client.fetchDecision()

        XCTAssertEqual(response.intent, "allow_self_consumption")
        XCTAssertEqual(response.homeState?.headline, "Watching - the battery is running the house")
        XCTAssertEqual(response.homeState?.tone, "watching")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/decision")
    }

    func testFetchEnergyStoryUsesNextWindowQuery() async throws {
        let transport = RecordingTransport(data: energyStoryJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        let response = try await client.fetchEnergyStory()

        XCTAssertEqual(response.headline, "Next 24h - your solar fills the battery.")
        XCTAssertEqual(response.slots.count, 3)
        XCTAssertEqual(response.recent.count, 2)
        XCTAssertEqual(response.slots[1].action, "grid_charge")
        XCTAssertEqual(response.slots[2].socPct, 64.0)
        XCTAssertEqual(response.recent[0].solarW, 6200.0)
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/energy-story")
        XCTAssertEqual(transport.lastRequest?.url?.query, "window=next")
    }

    func testFetchBatteryPlanUsesSharedContract() async throws {
        let transport = RecordingTransport(data: batteryPlanJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        let response = try await client.fetchBatteryPlan()

        XCTAssertEqual(response.status, "on_track")
        XCTAssertEqual(response.currentAction, "self_consumption")
        XCTAssertEqual(response.plannedGridTopupKwh, 0.0)
        XCTAssertEqual(response.graph.forecastSoc.count, 2)
        XCTAssertEqual(response.graph.plannedActions[0].action, "solar_charge")
        XCTAssertEqual(response.deviation.status, "ok")
        XCTAssertEqual(response.reason?.summary, "Charging in the cheap night window.")
        XCTAssertEqual(response.reason?.chosenWindow?.label, "cheap charge window")
        XCTAssertEqual(response.reason?.safetyConstraint.action, "proceed")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/battery-plan")
    }

    func testFetchReportAndFinanceUseDayPeriod() async throws {
        let reportTransport = RecordingTransport(data: reportJSON())
        let financeTransport = RecordingTransport(data: financeJSON())
        let baseURL = URL(string: "http://ems.local:8080")!

        let report = try await APIClient(baseURL: baseURL, transport: reportTransport).fetchReport()
        let finance = try await APIClient(baseURL: baseURL, transport: financeTransport).fetchFinance()

        XCTAssertEqual(report.scores.map(\.key), ["self_consumption", "co2", "best_price"])
        XCTAssertEqual(finance.totals.savedEur, 0.01)
        XCTAssertEqual(reportTransport.lastRequest?.url?.path, "/api/report")
        XCTAssertEqual(reportTransport.lastRequest?.url?.query, "period=day")
        XCTAssertEqual(financeTransport.lastRequest?.url?.path, "/api/finance")
        XCTAssertEqual(financeTransport.lastRequest?.url?.query, "period=day")
    }

    func testFetchReportAndFinanceUseSelectedPeriodAndDate() async throws {
        let reportTransport = RecordingTransport(data: reportJSON())
        let financeTransport = RecordingTransport(data: financeJSON())
        let baseURL = URL(string: "http://ems.local:8080")!

        _ = try await APIClient(baseURL: baseURL, transport: reportTransport)
            .fetchReport(period: .month, anchor: "2026-06-15")
        _ = try await APIClient(baseURL: baseURL, transport: financeTransport)
            .fetchFinance(period: .month, anchor: "2026-06-15")

        XCTAssertEqual(reportTransport.lastRequest?.url?.path, "/api/report")
        XCTAssertEqual(reportTransport.lastRequest?.url?.query, "period=month&date=2026-06-15")
        XCTAssertEqual(financeTransport.lastRequest?.url?.path, "/api/finance")
        XCTAssertEqual(financeTransport.lastRequest?.url?.query, "period=month&date=2026-06-15")
    }

    func testFinanceDecodesProvisionalDaysAndSignedBillBreakdown() async throws {
        let body = """
        {
          "period": "month", "partial": true,
          "days": [{"day": "2026-12-01", "has_data": true, "provisional": true}],
          "totals": {
            "baseline_cost_eur": 2, "saved_eur": 3.5, "grid_cost_eur": -2, "battery_cost_eur": 0.5,
            "solar_self_use_eur": 4, "avoided_expensive_eur": -0.5, "battery_contribution_eur": 0
          }
        }
        """
        let transport = RecordingTransport(data: Data(body.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)

        let finance = try await client.fetchFinance(period: .month)
        let steps = finance.totals.billBreakdown

        XCTAssertEqual(transport.lastRequest?.url?.query, "period=month")
        XCTAssertEqual(finance.days.first?.provisional, true)
        XCTAssertEqual(steps.map(\.kind), [.baseline, .solar, .shifted, .cost])
        XCTAssertEqual(steps.map(\.start), [0, 2, -2, 0])
        XCTAssertEqual(steps.map(\.end), [2, -2, -1.5, -1.5])
        XCTAssertTrue(FinanceSnapshot.empty.totals.billBreakdown.isEmpty)
    }

    func testFetchOpportunitiesDecodesChecksAndSimulatedSavings() async throws {
        let body = """
        {
          "window_days": 14, "simulation": true, "tried": [],
          "items": [
            {"id": "export_model_unconfirmed", "kind": "check", "annual_eur": null},
            {"id": "solar_confidence_up", "kind": "setting", "delta_eur": 0.6,
             "days_used": 3, "annual_eur": 75, "confidence": "low", "trade_off": "forecast_risk"}
          ]
        }
        """
        let transport = RecordingTransport(data: Data(body.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, token: "view-token", transport: transport)

        let result = try await client.fetchOpportunities()

        XCTAssertEqual(result.windowDays, 14)
        XCTAssertEqual(result.items.map(\.kind), ["check", "setting"])
        XCTAssertNil(result.items.first?.annualEur)
        XCTAssertEqual(result.items.last?.deltaEur, 0.6)
        XCTAssertEqual(result.items.last?.tradeOff, "forecast_risk")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/opportunities")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer view-token")
    }

    func testDashboardCompositionKeepsCoreStatusWhenOptionalEndpointFails() async throws {
        let transport = PartiallyFailingDashboardTransport(failingPath: "/api/finance")
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        let snapshot = try await client.fetchDashboard()

        XCTAssertEqual(snapshot.status.socPct, 55.0)
        XCTAssertEqual(snapshot.decision.homeState?.tone, "watching")
        XCTAssertEqual(snapshot.batteryPlan.status, "on_track")
        XCTAssertEqual(snapshot.batteryPlan.graph.priceWindows.count, 1)
        XCTAssertNil(snapshot.finance.totals.savedEur)
        XCTAssertTrue(snapshot.carPlan.enabled)
        XCTAssertEqual(snapshot.carPlan.plan?.deadlines.first?.minPct, 80)
    }

    func testDashboardUsesAtomicStatusWhenAlertsAreUnavailable() async throws {
        let body = """
        {"api_version": 1, "degraded_sections": ["alerts"], "alerts": null,
         "status": {"soc_pct": 62, "dry_run": false, "dev_mode": "live",
                    "live_writing": false, "live_writing_state": "starting", "prices_kind": "fixed_backup"},
         "freshness": {"soc": "fresh"}}
        """
        let transport = PartiallyFailingDashboardTransport(failingPath: "/api/status", dashboard: Data(body.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, transport: transport)

        let snapshot = try await client.fetchDashboard()

        XCTAssertEqual(snapshot.status.socPct, 62)
        XCTAssertEqual(snapshot.status.writingState, .starting)
        XCTAssertEqual(snapshot.status.pricesKind, "fixed_backup")
        XCTAssertEqual(snapshot.freshness.values, ["soc": "fresh"])
        XCTAssertEqual(snapshot.alerts.dataQuality, "complete")
    }

    func testFetchFAQUsesExpectedPathAndAuthorizationHeader() async throws {
        let transport = RecordingTransport(data: faqJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let response = try await client.fetchFAQ()

        XCTAssertEqual(response.items.count, 1)
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/faq")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")
    }

    func testFetchAuthStatusUsesExpectedPathAndAuthorizationHeader() async throws {
        let transport = RecordingTransport(data: authJSON(required: true, authenticated: true))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let response = try await client.fetchAuthStatus()

        XCTAssertEqual(response, AuthStatus(required: true, authenticated: true))
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/auth")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")
    }

    func testFetchHealthUsesExpectedPaths() async throws {
        let liveTransport = RecordingTransport(data: healthJSON(status: "alive"))
        let readyTransport = RecordingTransport(data: healthJSON(status: "ready"))

        let live = try await APIClient(
            baseURL: URL(string: "http://ems.local:8080")!,
            transport: liveTransport
        ).fetchLiveHealth()
        let ready = try await APIClient(
            baseURL: URL(string: "http://ems.local:8080")!,
            transport: readyTransport
        ).fetchReadyHealth()

        XCTAssertEqual(live, HealthStatus(status: "alive"))
        XCTAssertEqual(ready, HealthStatus(status: "ready"))
        XCTAssertEqual(liveTransport.lastRequest?.url?.path, "/health/live")
        XCTAssertEqual(readyTransport.lastRequest?.url?.path, "/health/ready")
    }

    func testLoginPostsCredentialsWithoutAuthHeaderAndDecodesResponse() async throws {
        let transport = RecordingTransport(data: loginJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        let response = try await client.login(username: "jeroen", password: "hunter2000")

        XCTAssertEqual(response.token, "session-xyz")
        XCTAssertEqual(response.user, AuthUser(username: "jeroen", role: "admin"))
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/auth/login")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "POST")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        // Login is auth-exempt: it must NOT carry a leftover/stale bearer.
        XCTAssertNil(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"))

        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let json = try JSONSerialization.jsonObject(with: body) as? [String: Any]
        XCTAssertEqual(json?["username"] as? String, "jeroen")
        XCTAssertEqual(json?["password"] as? String, "hunter2000")
    }

    func testLoginSurfacesUnauthorizedAsHTTPStatus() async throws {
        let transport = StatusCodeTransport(data: Data(#"{"detail":"invalid credentials"}"#.utf8), statusCode: 401)
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        do {
            _ = try await client.login(username: "jeroen", password: "wrong")
            XCTFail("Expected login to throw on 401")
        } catch let error as APIClientError {
            XCTAssertEqual(error, .httpStatus(401))
        }
    }

    func testProvisionWidgetTokenSendsReplaceAndNameWithBearer() async throws {
        let transport = RecordingTransport(data: tokenJSON(name: "iOS widget · Jeroen's iPhone"))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "session-xyz", transport: transport)

        let response = try await client.provisionWidgetToken(name: "iOS widget · Jeroen's iPhone")

        XCTAssertEqual(response.token, "access-abc")
        XCTAssertEqual(response.name, "iOS widget · Jeroen's iPhone")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/auth/tokens")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "POST")
        // Provisioning REQUIRES the session bearer.
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer session-xyz")

        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let json = try JSONSerialization.jsonObject(with: body) as? [String: Any]
        XCTAssertEqual(json?["name"] as? String, "iOS widget · Jeroen's iPhone")
        XCTAssertEqual(json?["replace"] as? Bool, true)
    }

    func testProvisionWidgetTokenSendsViewTier() async throws {
        let transport = RecordingTransport(data: tokenJSON(name: "iOS widget"))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "session-xyz", transport: transport)

        _ = try await client.provisionWidgetToken(name: "iOS widget")

        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let json = try JSONSerialization.jsonObject(with: body) as? [String: Any]
        XCTAssertEqual(json?["tier"] as? String, "view")
        XCTAssertEqual(json?["replace"] as? Bool, true)
    }

    func testFetchExplainerUsesExpectedPathAndAuthorizationHeader() async throws {
        let transport = RecordingTransport(data: explainerJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let response = try await client.fetchExplainer()

        XCTAssertEqual(response, ExplainerStatus(mode: "external_llm", active: true, language: "nl"))
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/explainer")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")
    }

    func testSendChatUsesJSONBodyAndAuthorizationHeader() async throws {
        let transport = RecordingTransport(data: chatJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let response = try await client.sendChat(question: "Why is the battery charging?")

        XCTAssertEqual(response.answer, "Because prices are low.")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/chat")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "POST")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(
            transport.lastRequest?.httpBody,
            try JSONEncoder.ems.encode(ChatRequest(question: "Why is the battery charging?"))
        )
    }

    func testCarPreviewIsReadOnlyAndFlowsBalance() async throws {
        let json = #"""
        {"version":"abc","option":{"status":"planned","ready_by":"tomorrow","end_pct":80,
         "target_pct":80,"solar_kwh":2,"grid_kwh":0,"windows":[
         {"start":"a","end":"b","power_w":2000,"source":"solar","end_pct":79,"pv_w":3000,"house_w":700,"battery_w":300},
         {"start":"b","end":"c","power_w":3000,"source":"grid","end_pct":80,"pv_w":0,"house_w":700}]}}
        """#
        let transport = RecordingTransport(data: Data(json.utf8))
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "test", transport: transport)
        let result = try await client.previewCharging(sun: 50, away: ["2026-06-18"])
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.url?.query, "sun_pct=50&away=2026-06-18")
        _ = try await client.previewCharging(sun: 50, away: ["2026-06-18"], earlier: 120)
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.url?.query, "sun_pct=50&away=2026-06-18&earlier=120")
        let house = EnergyFlow(window: result.option.windows[0])
        XCTAssertEqual(house.solar, -3000)
        XCTAssertEqual(house.grid, 0)
        XCTAssertNil(EnergyFlow(window: result.option.windows[1]).grid)
    }

    func testFetchCarPlanUsesExpectedPathAndAuthorizationHeader() async throws {
        let transport = RecordingTransport(data: carPlanFullJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let response = try await client.fetchCarPlan()

        XCTAssertTrue(response.enabled)
        XCTAssertEqual(response.effectiveKw, 11.0)
        XCTAssertEqual(response.plan?.deadlines.first?.minPct, 80)
        XCTAssertEqual(response.car?.id, "tesla-model-y-long-range")
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/car/plan")
        XCTAssertNil(transport.lastRequest?.url?.query)
        _ = try await client.fetchCarPlan(review: true)
        XCTAssertEqual(transport.lastRequest?.url?.query, "review=true")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "GET")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")
    }

    func testSetCarSocPostsPctBodyAndParsesReturnedSoc() async throws {
        let transport = RecordingTransport(data: carSocResponseJSON())
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, token: "abc123", transport: transport)

        let soc = try await client.setCarSoc(pct: 55)

        XCTAssertEqual(soc?.socPct, 55.0)
        XCTAssertEqual(soc?.anchorPct, 55.0)
        XCTAssertEqual(transport.lastRequest?.url?.path, "/api/car/soc")
        XCTAssertEqual(transport.lastRequest?.httpMethod, "POST")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(transport.lastRequest?.value(forHTTPHeaderField: "Authorization"), "Bearer abc123")

        let body = try XCTUnwrap(transport.lastRequest?.httpBody)
        let json = try JSONSerialization.jsonObject(with: body) as? [String: Any]
        XCTAssertEqual(json?["pct"] as? Int, 55)
    }

    func testSetCarSocSurfacesUnauthorized() async throws {
        let transport = StatusCodeTransport(data: Data("{\"detail\":\"unauthorized\"}".utf8), statusCode: 401)
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        do {
            _ = try await client.setCarSoc(pct: 50)
            XCTFail("Expected setCarSoc to throw on 401")
        } catch let error as APIClientError {
            XCTAssertEqual(error, .httpStatus(401))
        }
    }

    func testDashboardCarPlanFallsBackToEmptyWhenCarPlanEndpointFails() async throws {
        let transport = PartiallyFailingDashboardTransport(failingPath: "/api/car/plan")
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)

        let snapshot = try await client.fetchDashboard()

        XCTAssertFalse(snapshot.carPlan.enabled)
        XCTAssertNil(snapshot.carPlan.plan)
        XCTAssertEqual(snapshot.status.socPct, 55.0)
    }
}

private final class RecordingTransport: HTTPTransport, @unchecked Sendable {
    var lastRequest: URLRequest?
    let data: Data
    let status: Int

    init(data: Data, status: Int = 200) {
        self.data = data
        self.status = status
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        lastRequest = request
        return (data, HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
    }
}

private final class PartiallyFailingDashboardTransport: HTTPTransport, @unchecked Sendable {
    let failingPath: String
    let dashboard: Data?

    init(failingPath: String, dashboard: Data? = nil) {
        self.failingPath = failingPath
        self.dashboard = dashboard
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let path = request.url?.path ?? ""
        if path == failingPath {
            return (
                #"{"detail":"temporary failure"}"#.data(using: .utf8)!,
                HTTPURLResponse(url: request.url!, statusCode: 503, httpVersion: nil, headerFields: nil)!
            )
        }

        let data: Data
        switch path {
        case "/api/dashboard":
            guard let dashboard else {
                return (Data(), HTTPURLResponse(url: request.url!, statusCode: 404, httpVersion: nil, headerFields: nil)!)
            }
            data = dashboard
        case "/api/status":
            data = statusJSON()
        case "/api/freshness":
            data = #"{"battery":"fresh","ev":"fresh","grid":"fresh","soc":"fresh","solar":"fresh"}"#.data(using: .utf8)!
        case "/api/decision":
            data = decisionJSON()
        case "/api/alerts":
            data = #"{"data_quality":"complete","alerts":[]}"#.data(using: .utf8)!
        case "/api/battery":
            data = #"{"current_mode":"auto","capabilities":null,"towers":[],"aggregate":null}"#.data(using: .utf8)!
        case "/api/charge-need":
            data = #"{"usable_kwh":10.8,"current_soc_pct":55.0,"current_kwh":5.94,"reserve_kwh":1.08,"target_kwh":9.51,"target_soc_pct":88.1,"deficit_kwh":3.57,"on_track":false,"reason":"Need more charge."}"#.data(using: .utf8)!
        case "/api/savings":
            data = #"{"today_eur":0.0}"#.data(using: .utf8)!
        case "/api/energy-story":
            data = energyStoryJSON()
        case "/api/battery-plan":
            data = batteryPlanJSON()
        case "/api/report":
            data = reportJSON()
        case "/api/finance":
            data = financeJSON()
        case "/api/car/plan":
            data = carPlanFullJSON()
        default:
            data = #"{"detail":"unexpected path"}"#.data(using: .utf8)!
            return (data, HTTPURLResponse(url: request.url!, statusCode: 404, httpVersion: nil, headerFields: nil)!)
        }
        return (data, HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
    }
}

private final class StatusCodeTransport: HTTPTransport, @unchecked Sendable {
    var lastRequest: URLRequest?
    let data: Data
    let statusCode: Int

    init(data: Data, statusCode: Int) {
        self.data = data
        self.statusCode = statusCode
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        lastRequest = request
        return (data, HTTPURLResponse(url: request.url!, statusCode: statusCode, httpVersion: nil, headerFields: nil)!)
    }
}

private func carPlanFullJSON() -> Data {
    """
    {
      "enabled": true,
      "effective_kw": 11.0,
      "soc": {
        "soc_pct": 20.0,
        "anchor_pct": 20.0,
        "anchor_ts": "2026-07-12T06:00:00+00:00",
        "added_kwh": 0.0,
        "sessions_since_anchor": 0,
        "age_hours": 5.0,
        "stale": false
      },
      "plan": {
        "soc": 20.0,
        "deadlines": [
          {"ready_by": "2026-07-13T07:30:00+02:00", "min_pct": 80, "required_kwh": 34.5, "planned_kwh": 34.5, "pending_kwh": 34.5, "shortfall_kwh": 0.0, "already_met": false, "feasible": true}
        ],
        "slots": [],
        "windows": [
          {"start": "2026-07-13T02:00:00+02:00", "end": "2026-07-13T05:30:00+02:00", "ac_kwh": 38.3, "battery_kwh": 34.5, "est_cost_eur": 4.05, "solar_share_pct": 0, "reason": "Cheapest slots."}
        ],
        "advice": "Plug in overnight to reach 80%.",
        "total_est_cost_eur": 4.05,
        "total_planned_kwh": 34.5
      },
      "car": {"id": "tesla-model-y-long-range", "brand": "Tesla", "model": "Model Y Long Range", "battery_net_kwh": 75.0, "max_ac_kw": 11.0, "years": "2020–present"}
    }
    """.data(using: .utf8)!
}

private func carSocResponseJSON() -> Data {
    """
    {
      "soc": {
        "soc_pct": 55.0,
        "anchor_pct": 55.0,
        "anchor_ts": "2026-07-12T12:00:00+00:00",
        "added_kwh": 0.0,
        "sessions_since_anchor": 0,
        "age_hours": 0.0,
        "stale": false
      }
    }
    """.data(using: .utf8)!
}

private func batteryPlanJSON() -> Data {
    """
    {
      "status": "on_track",
      "summary": "Tonight is covered.",
      "current_action": "self_consumption",
      "current_reason": "Battery is following the current plan.",
      "window_start": "2026-07-03T21:15:00+02:00",
      "window_end": "2026-07-03T21:45:00+02:00",
      "current_soc_pct": 55.0,
      "reserve_soc_pct": 10.0,
      "target_soc_pct": 88.1,
      "target_deadline": "2026-07-04T20:45:00+02:00",
      "planned_grid_topup_kwh": 0.0,
      "deviation": {"status": "ok", "message": "Actual battery level is close to plan."},
      "warnings": [],
      "graph": {
        "forecast_soc": [
          {"ts": "2026-07-03T21:15:00+02:00", "soc_pct": 58.0},
          {"ts": "2026-07-03T21:30:00+02:00", "soc_pct": 61.0}
        ],
        "actual_soc": [
          {"ts": "2026-07-03T21:00:00+02:00", "soc_pct": 55.0}
        ],
        "reserve_line": [
          {"ts": "2026-07-03T21:15:00+02:00", "soc_pct": 10.0},
          {"ts": "2026-07-03T21:45:00+02:00", "soc_pct": 10.0}
        ],
        "target_line": [
          {"ts": "2026-07-03T21:15:00+02:00", "soc_pct": 88.1},
          {"ts": "2026-07-03T21:45:00+02:00", "soc_pct": 88.1}
        ],
        "planned_actions": [
          {"start": "2026-07-03T21:15:00+02:00", "end": "2026-07-03T21:30:00+02:00", "action": "solar_charge"}
        ],
        "price_windows": [
          {"start": "2026-07-03T21:30:00+02:00", "end": "2026-07-03T21:45:00+02:00", "min_eur_per_kwh": 0.45, "max_eur_per_kwh": 0.45}
        ],
        "solar": [
          {"ts": "2026-07-03T21:15:00+02:00", "forecast_w": 1500.0, "actual_w": null}
        ]
      },
      "reason": {
        "chosen_window": {
          "start": "2026-09-30T01:00:00+00:00",
          "end": "2026-09-30T04:00:00+00:00",
          "intent": "grid_charge_to_target",
          "label": "cheap charge window",
          "eur_per_kwh_min": 0.05,
          "eur_per_kwh_max": 0.08
        },
        "rejected_alternative": {
          "intent": "allow_self_consumption",
          "reason": "self-consumption only — rejected in favour of the selected charge window",
          "window_start": null,
          "window_end": null
        },
        "expected_benefit": { "eur": 0.85, "summary": "Estimated net benefit ≈ €0.85." },
        "risk": { "margin_eur_per_kwh": 0.02, "summary": "Risk margin €0.020/kWh applied to break-even." },
        "safety_constraint": { "code": null, "message": null, "action": "proceed" },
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
    """.data(using: .utf8)!
}

private func statusJSON() -> Data {
    """
    {
      "dry_run": true,
      "dev_mode": "mock",
      "soc_pct": 55.0,
      "grid_power_w": 200.0,
      "solar_power_w": 0.0,
      "battery_power_w": 800.0,
      "house_load_w": 1000.0,
      "non_ev_load_w": 1000.0
    }
    """.data(using: .utf8)!
}

private func decisionJSON() -> Data {
    """
    {
      "intent": "allow_self_consumption",
      "desired_mode": "auto",
      "applied": false,
      "outcome": "dry_run",
      "reason": "dry-run: would set auto",
      "plan_reason": "running the house on the battery",
      "plan_reason_explained": "running the house on the battery",
      "override_active": false,
      "car_charging": false,
      "target_soc": null,
      "home_state": {
        "headline": "Watching - the battery is running the house",
        "tone": "watching",
        "simulated": true
      }
    }
    """.data(using: .utf8)!
}

private func energyStoryJSON() -> Data {
    """
    {
      "window": "next",
      "now": "2026-07-03T19:18:31.519577+00:00",
      "current_soc_pct": 55.0,
      "reserve_soc_pct": 10.0,
      "target_soc_pct": 88.1,
      "target_kwh": 9.5,
      "target_deadline": "2026-07-04T20:45:00+02:00",
      "current_price_eur_per_kwh": 0.12,
      "slots": [
        { "start": "2026-07-03T21:15:00+02:00", "soc_pct": 58.0, "grid_w": 0.0, "solar_w": 1500.0, "battery_w": -900.0, "load_w": 600.0, "eur_per_kwh": 0.12, "action": "solar_charge" },
        { "start": "2026-07-03T21:30:00+02:00", "soc_pct": 61.0, "grid_w": 1000.0, "solar_w": 0.0, "battery_w": -1000.0, "load_w": 600.0, "eur_per_kwh": 0.08, "action": "grid_charge" },
        { "start": "2026-07-03T21:45:00+02:00", "soc_pct": 64.0, "grid_w": 0.0, "solar_w": 0.0, "battery_w": 800.0, "load_w": 800.0, "eur_per_kwh": 0.45, "action": "discharge" }
      ],
      "totals": {
        "import_kwh": 0.0,
        "export_kwh": 3.26,
        "solar_kwh": 17.97,
        "charge_kwh": 8.72,
        "grid_charge_kwh": 0.0,
        "solar_charge_kwh": 8.71,
        "discharge_kwh": 5.16,
        "load_kwh": 11.15,
        "grid_cost_eur": -0.62,
        "self_sufficiency_pct": 100.0,
        "soc_start_pct": 52.8,
        "soc_end_pct": 81.2,
        "soc_min_pct": 23.4,
        "soc_max_pct": 100.0
      },
      "headline": "Next 24h - your solar fills the battery.",
      "trust_markers": ["Reserve respected"],
      "recent": [
        { "start": "2026-07-03T20:45:00+02:00", "soc_pct": 52.0, "grid_w": 0.0, "solar_w": 6200.0, "battery_w": -2500.0, "load_w": 900.0, "eur_per_kwh": 0.12, "action": "solar_charge" },
        { "start": "2026-07-03T21:00:00+02:00", "soc_pct": 55.0, "grid_w": 0.0, "solar_w": 5800.0, "battery_w": -2400.0, "load_w": 900.0, "eur_per_kwh": 0.12, "action": "solar_charge" }
      ],
      "recent_hours": 3,
      "on_track": {
        "status": "ahead",
        "actual_soc_pct": 55.0,
        "target_soc_pct": 88.1,
        "deficit_kwh": 3.6,
        "message": "On track."
      },
      "recent_review": {
        "hours": 3,
        "solar_actual_kwh": 0.0,
        "solar_forecast_kwh": 0.0,
        "solar_pct_of_forecast": null,
        "battery_charged_kwh": 0.0,
        "battery_discharged_kwh": 0.2,
        "message": "Last 3h: battery -0.2 kWh."
      }
    }
    """.data(using: .utf8)!
}

private func reportJSON() -> Data {
    """
    {
      "period": "day",
      "label": "2026-07-03",
      "partial": true,
      "flows": {"has_data": true, "self_sufficiency_pct": 80.0},
      "scores": [
        {"key": "self_consumption", "label": "Self-consumption", "value": 80.0, "raw": 80.0, "unit": "%", "explanation": "No solar this period."},
        {"key": "co2", "label": "CO2", "value": 80.0, "raw": 0.0, "unit": "kg", "explanation": "Avoided CO2."},
        {"key": "best_price", "label": "Best price", "value": 100.0, "raw": 0.12, "unit": "EUR/kWh", "explanation": "Prices were flat."}
      ],
      "series": []
    }
    """.data(using: .utf8)!
}

private func financeJSON() -> Data {
    """
    {
      "period": "day",
      "label": "2026-07-03",
      "partial": true,
      "days": [],
      "totals": {
        "grid_cost_eur": 0.01,
        "battery_cost_eur": 0.01,
        "saved_eur": 0.01,
        "grid_import_kwh": 0.05,
        "grid_export_kwh": 0.0,
        "days_with_prices": 1,
        "days_with_data": 1
      }
    }
    """.data(using: .utf8)!
}

private func faqJSON() -> Data {
    """
    {
      "ai_on": true,
      "items": [
        { "key": "plan", "question": "What is the plan?", "answer": "Charge before sunset." }
      ]
    }
    """.data(using: .utf8)!
}

private func explainerJSON() -> Data {
    """
    {
      "mode": "external_llm",
      "active": true,
      "language": "nl"
    }
    """.data(using: .utf8)!
}

private func chatJSON() -> Data {
    """
    {
      "answer": "Because prices are low.",
      "source": "faq"
    }
    """.data(using: .utf8)!
}

private func loginJSON() -> Data {
    """
    {
      "token": "session-xyz",
      "user": { "username": "jeroen", "role": "admin" }
    }
    """.data(using: .utf8)!
}

private func tokenJSON(name: String) -> Data {
    try! JSONSerialization.data(withJSONObject: ["token": "access-abc", "name": name])
}

private func authJSON(required: Bool, authenticated: Bool) -> Data {
    """
    {
      "required": \(required),
      "authenticated": \(authenticated)
    }
    """.data(using: .utf8)!
}

private func healthJSON(status: String) -> Data {
    """
    {
      "status": "\(status)"
    }
    """.data(using: .utf8)!
}

final class ResidentViewTests: XCTestCase {
    func testDepartureRevisionAndCost() async throws {
        let reply = Data(#"""
        {"enabled":true,"time_zone":"Europe/Amsterdam","trip_revision":3,
         "plan":{"deadlines":[{"cost_eur":1.2,"expected_pct":78.5,"solar_overlap_pct":40}],"windows":[]}}
        """#.utf8)
        let transport = RecordingTransport(data: reply)
        let client = APIClient(baseURL: URL(string:"https://ems.test")!, token:"test", transport:transport)
        let result = try await client.fetchCarPlan()
        XCTAssertEqual(result.plan?.deadlines.first?.expectedPct, 78.5)
        XCTAssertEqual(result.plan?.deadlines.first?.solarOverlapPct, 40)
        _ = try await client.clearCarNextTrip(revision: result.tripRevision)
        let request = try XCTUnwrap(transport.lastRequest)
        XCTAssertEqual(request.httpMethod, "DELETE")
        XCTAssertEqual(request.url?.query, "revision=3")
    }

    func testActivityAndSavingsContract() throws {
        let log = try JSONDecoder.ems.decode(AuditResponse.self, from: Data(#"""
        {"time_zone":"Europe/Amsterdam","upcoming":[{"start":"10","end":"11","action":"car"}],
         "entries":[{"id":1,"ts":"09","category":"battery_decision","summary":"Hold",
                     "state":"not_applied","explanation":"Waiting","detail":{"outcome":"deferred"}}]}
        """#.utf8))
        XCTAssertEqual(log.upcoming?.first?.action, "car")
        XCTAssertEqual(log.entries.first?.state, "not_applied")
        XCTAssertEqual(log.entries.first?.detail?["outcome"]?.string, "deferred")
        let finance = try JSONDecoder.ems.decode(FinanceSnapshot.self, from: Data(#"""
        {"outlook":{"days_used":7,"days_total":31,"projection_eur":-1.5},"days":[],"totals":{}}
        """#.utf8))
        XCTAssertEqual(finance.outlook?.projectionEur, -1.5)
    }
}
