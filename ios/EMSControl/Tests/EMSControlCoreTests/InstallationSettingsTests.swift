import Foundation
import XCTest
@testable import EMSControlCore

final class InstallationSettingsTests: XCTestCase {
    func testNightlyFullIsAnIndependentBatterySetting() {
        for access in [InstallationSettings.Access.readOnly, .operate, .admin] {
            var model = InstallationSettings(values: ["strategy.nightly_full": .bool(false)],
                                             defaults: [:], access: access)
            model.select(.nightlyFull, .bool(true))
            XCTAssertFalse(model.controlChanged)
            guard access == .admin else { XCTAssertFalse(model.dirty(.battery)); continue }
            XCTAssertEqual(model.changes(for: .battery, winter: true), ["strategy.nightly_full": .bool(true)])
            model.discard(.battery)
            XCTAssertEqual(model.selection(.nightlyFull), .bool(false))
        }
        let legacy = InstallationSettings(values: [:], defaults: [:], access: .admin)
        XCTAssertNil(legacy.selection(.nightlyFull))
        XCTAssertFalse(legacy.editable(.nightlyFull))
    }

    func testModelAndCapacityAreOneDraftAndOnlyAnAdminCanChangeIt() throws {
        let json = #"{"id":"leaf","brand":"Nissan","model":"Leaf","battery_net_kwh":36,"max_ac_kw":6.6,"years":"2018","ac_profiles":[{"phases":1,"min_kw":1.38,"max_kw":6.6}]}"#
        let leaf = try JSONDecoder.ems.decode(CarModel.self, from: Data(json.utf8))
        XCTAssertEqual(leaf.acProfiles?.first?.minKw, 1.38)
        for access in [InstallationSettings.Access.readOnly, .operate, .admin] {
            var model = InstallationSettings(values: ["ev.car_id": .string(""), "ev.battery_kwh": .number(60)],
                                             defaults: [:], access: access)
            model.pickCar(leaf)
            guard access == .admin else { XCTAssertFalse(model.dirty(.car)); continue }
            let draft = try XCTUnwrap(model.changes(for: .car, winter: true))
            XCTAssertEqual(draft, ["ev.car_id": .string("leaf"), "ev.battery_kwh": .number(36)])
            model.accept(draft, for: .car)
            XCTAssertEqual(model.carCapacity, 36)
            model.pickCar(nil)
            XCTAssertEqual(model.changes(for: .car, winter: true), ["ev.car_id": .string("")])
            model.edit(.carBattery, text: "54,5", winter: true)
            XCTAssertEqual(model.carCapacity, 54.5)
            model.discard(.car)
            XCTAssertEqual(model.carCapacity, 36)
            XCTAssertEqual(model.selection(.carModel), .string("leaf"))
        }
    }

    func testLimitsCompareStoredValuesAndIgnoreInferredOnes() {
        var model = InstallationSettings(values: [
            "ev.circuit_a": .number(0), "control.grid_limit_w": .number(17250),
            "control.grid_fuse": .string("3x25"), "ev.charger_kw": .number(11)
        ], defaults: [:], access: .admin, configuredLimits: ["control.grid_limit_w"])
        model.edit(.circuit, text: "16", winter: true)
        XCTAssertEqual(model.limitBaseline(for: .meters), [
            "ev.circuit_a": .null, "control.grid_fuse": .null, "control.grid_limit_w": .number(17250)
        ])
        model.accept(["ev.circuit_a": .number(16)], for: .meters)
        XCTAssertEqual(model.limitBaseline(for: .meters)?["ev.circuit_a"], .number(16))
        XCTAssertNil(model.limitBaseline(for: .charger)?["ev.circuit_a"])
        XCTAssertNil(model.limitBaseline(for: .car))
    }

    func testGridAndCircuitLimitsDoNotLeakBetweenDrafts() {
        var model = InstallationSettings.demo
        model.select(.gridFuse, .string("custom"))
        model.edit(.gridLimit, text: "0", winter: false)
        XCTAssertNil(model.changes(for: .meters, winter: false))
        model.edit(.gridLimit, text: "7200", winter: false)
        XCTAssertEqual(model.changes(for: .meters, winter: false)?["control.grid_limit_w"], .number(7200))
        model.select(.gridFuse, .string("1x25"))
        model.edit(.circuit, text: "1.5", winter: false)
        XCTAssertNil(model.changes(for: .meters, winter: false))
        model.edit(.circuit, text: "20", winter: false)
        XCTAssertEqual(model.changes(for: .meters, winter: false),
                       ["control.grid_fuse": .string("1x25"), "ev.circuit_a": .number(20)])
        XCTAssertFalse(model.dirty(.car))
        model.discard(.meters)
        XCTAssertFalse(model.dirty(.meters))
    }

    func testChargerAndCircuitSaveOnlyTheirOwnChanges() {
        var data = InstallationSettings.demo
        data.edit(.chargerPower, text: "7", winter: true)
        data.edit(.circuit, text: "13", winter: true)
        XCTAssertEqual(data.changes(for: .charger, winter: true), ["ev.charger_kw": .number(7)])
        XCTAssertEqual(data.changes(for: .meters, winter: true), ["ev.circuit_a": .number(13)])
        data.discard(.charger)
        XCTAssertTrue(data.dirty(.meters))
        XCTAssertFalse(data.dirty(.car))
    }

    func testLoadBalancingIsAnOptionalAdminSettingForTheHome() {
        let key = "house.charger_load_balancing"
        let older = InstallationSettings(values: [:], defaults: [:], access: .admin)
        XCTAssertNil(older.selection(.loadBalancing))
        for role in [InstallationSettings.Access.readOnly, .operate, .admin] {
            var data = InstallationSettings(values: [key: .bool(false)], defaults: [:], access: role)
            data.select(.loadBalancing, .bool(true))
            XCTAssertEqual(data.dirty(.charger), role == .admin)
            XCTAssertFalse(data.dirty(.car))
            XCTAssertFalse(data.controlChanged)
            if role == .admin {
                XCTAssertEqual(data.changes(for: .charger, winter: true)?[key]?.bool, true)
            }
            data.discard(.charger)
            XCTAssertEqual(data.selection(.loadBalancing)?.bool, false)
        }
    }

    func testTowerHealthAndMissingReadingsAreIndependent() throws {
        let json = #"{"signals":{"grid":{"state":"fresh"},"ev":{"state":"stale"}},"towers":[{"ip":"192.0.2.21","online":false,"soc_pct":22},{"ip":"192.0.2.20","online":true,"soc_pct":60}]}"#
        let diagnostics = try JSONDecoder.ems.decode(InstallationDiagnostics.self, from: Data(json.utf8))
        let rows = diagnostics.devices(.demo, status: nil)
        XCTAssertEqual(rows.map(\.state), ["fresh", "missing", "fresh", nil, "stale"])
        XCTAssertEqual(rows.map(\.reading), [60, nil, nil, nil, nil])
        let old = InstallationDiagnostics(states: ["battery": "fresh"])
        XCTAssertNil(old.devices(.demo, status: nil)[0].state)
    }

    func testSettingsCapabilitiesAndPageScopedChanges() {
        let values: [String: JSONValue] = [
            "control.dry_run": .bool(true), "control.operational": .bool(false),
            "ev.advice_enabled": .bool(false), "prices.export_price_model": .string("fixed"),
            "planner.max_daily_grid_charge_kwh": .number(12)
        ]
        for role in [InstallationSettings.Access.readOnly, .operate, .admin] {
            var data = InstallationSettings(values: values, defaults: [:], access: role,
                                            disabledExports: ["net_metering"])
            data.select(.watch, .bool(false))
            data.select(.operate, .bool(true))
            data.select(.export, .string("net_metering"))
            data.select(.advice, .bool(true))
            XCTAssertEqual(data.controlChanged, role == .admin)
            XCTAssertFalse(data.dirty(.contract))
            XCTAssertEqual(data.dirty(.car), role == .admin)
            data.discard(.battery)
            XCTAssertFalse(data.controlChanged)
            data.edit(.gridCap, text: "0", winter: true)
            // Two-role model: only an admin edits installation settings.
            if role == .admin {
                XCTAssertNil(data.changes(for: .battery, winter: true))
                XCTAssertEqual(data.changes(for: .car, winter: true), ["ev.advice_enabled": .bool(true)])
            }
        }
    }

    func testSavedExportFeeStaysApartFromTheMarkup() throws {
        var data = InstallationSettings.demo
        data.edit(.exportFee, text: "0.015", winter: false)
        let saved = try XCTUnwrap(data.changes(for: .contract, winter: false))
        XCTAssertEqual(saved["grid_fees.export_fee_eur_per_kwh"], .number(0.035))
        data.accept(saved, for: .contract)
        XCTAssertEqual(try XCTUnwrap(data.value(.exportFee)), 0.015, accuracy: 0.00001)
        data.edit(.markup, text: "0.025", winter: false)
        XCTAssertEqual(data.changes(for: .contract, winter: false)?["grid_fees.export_fee_eur_per_kwh"], .number(0.04))
    }

    func testExampleTracksFeesAndExportModel() throws {
        var data = InstallationSettings.demo
        data.select(.export, .string("fixed"))
        XCTAssertEqual(try XCTUnwrap(data.tariffExample).sell, 0.08, accuracy: 0.00001)
        data.edit(.markup, text: "0,05", winter: false)
        XCTAssertEqual(try XCTUnwrap(data.tariffExample).buy, 0.29, accuracy: 0.00001)
        XCTAssertEqual(try XCTUnwrap(data.value(.exportFee)), 0.01, accuracy: 0.00001)
        XCTAssertEqual(data.changes(for: .contract, winter: false)?["grid_fees.export_fee_eur_per_kwh"], .number(0.06))
        data.edit(.exportFee, text: "0.04", winter: false)
        data.edit(.markup, text: "0.04", winter: false)
        XCTAssertEqual(data.value(.exportFee), 0.04)
        data.edit(.exportFee, text: "2", winter: false)
        XCTAssertNil(data.tariffExample)
        XCTAssertNil(data.changes(for: .contract, winter: false))
        data.discard(.contract)
        XCTAssertFalse(data.dirty(.contract))
    }

    func testConnectionsOnlyExposeExpectedSettings() {
        let data = InstallationSettings(values: [
            "battery.indevolt_ip": .string(" 192.0.2.1 "),
            "battery.indevolt_ips_extra": .string(" 192.0.2.2, ,192.0.2.3,"),
            "meters.car_ip": .string(" "), "solar.solcast_api_key": .string("private"),
            "site.lat": .number(0), "site.lon": .number(-4.1)
        ], defaults: ["site.lat": .number(0), "site.lon": .number(-4.1)], access: .readOnly)
        XCTAssertEqual(data.extraTowers, ["192.0.2.2", "192.0.2.3"])
        XCTAssertEqual(data.addresses, ["battery.indevolt_ip": "192.0.2.1", "meters.car_ip": ""])
        XCTAssertTrue(data.matchesDefaultLocation)
        XCTAssertEqual(data.latitude, 0)
        XCTAssertFalse(data.canEdit(.capacity, winter: false))
    }

    func testLocalizedValuesRangeAndPartialEdits() {
        var data = InstallationSettings.demo
        data.edit(.minimum, text: "4", winter: false)
        XCTAssertNil(data.changes(for: .battery, winter: false))
        data.edit(.minimum, text: "10,0", winter: false)
        XCTAssertFalse(data.dirty(.battery))
        data.edit(.capacity, text: "11,2", winter: false)
        data.edit(.azimuth, text: "−90", winter: false)
        XCTAssertEqual(data.changes(for: .battery, winter: false), ["battery.usable_kwh": .number(11.2)])
        data.accept(["battery.usable_kwh": .number(11.2)], for: .battery)
        XCTAssertEqual(data.numbers[.capacity], 11.2)
        XCTAssertFalse(data.dirty(.battery))
        XCTAssertEqual(data.changes(for: .solar, winter: false), ["site.azimuth": .number(-90)])
        data.discard(.solar)
        XCTAssertFalse(data.dirty(.solar))
        for bad in ["", "3,4.2", "NaN", "1e2", "999"] {
            XCTAssertNil(InstallationField.peak.parse(bad))
        }
    }

    func testWinterAndMissingSettingsCannotBeWritten() {
        var data = InstallationSettings.demo
        data.edit(.night, text: "3.5", winter: true)
        XCTAssertFalse(data.dirty(.battery))
        data.edit(.night, text: "3.5", winter: false)
        XCTAssertNil(data.changes(for: .battery, winter: true))
        var sparse = InstallationSettings(values: [:], defaults: [:], access: .admin)
        sparse.edit(.minimum, text: "15", winter: false)
        XCTAssertFalse(sparse.dirty(.battery))
        XCTAssertFalse(sparse.matchesDefaultLocation)
    }

    func testControlCannotLeaveTheAppWithoutConfirmation() async throws {
        let transport = InstallationTransport(role: "admin")
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, token: "test", transport: transport)
        var draft = InstallationSettings.demo
        draft.select(.operate, .bool(true))
        do {
            _ = try await client.saveInstallation(draft, page: .battery, winter: false)
            XCTFail("Unconfirmed control change")
        } catch APIClientError.invalidResponse {}
        let sent = await transport.body
        XCTAssertNil(sent)
        XCTAssertTrue(draft.dirty(.battery))
    }

    func testReadOnlyRoleAndOnlyChangedKeysOverHTTP() async throws {
        for role in ["reader", "unknown", "user", "admin"] {
            let transport = InstallationTransport(role: role)
            let client = APIClient(baseURL: URL(string: "http://ems.local")!, token: "test", transport: transport)
            var draft = try await client.fetchInstallation()
            XCTAssertEqual(draft.access, role == "admin" ? .admin : role == "user" ? .operate : .readOnly)
            XCTAssertTrue(draft.matchesDefaultLocation)
            draft.edit(.capacity, text: "12,5", winter: false)
            if draft.access != .admin {
                XCTAssertFalse(draft.dirty(.battery))
                do {
                    _ = try await client.saveInstallation(draft, page: .battery, winter: false)
                    XCTFail("Read-only settings cannot be submitted")
                } catch APIClientError.invalidResponse {}
                let body = await transport.body
                XCTAssertNil(body)
                continue
            }
            let saved = try await client.saveInstallation(draft, page: .battery, winter: false)
            XCTAssertEqual(saved, ["battery.usable_kwh": .number(12.5)])
            let body = await transport.body
            XCTAssertEqual(body, saved)
        }
    }

    func testFuseSaveUsesStoredBaselineAndIncludesDerivedWatts() async throws {
        let transport = InstallationTransport(role: "admin")
        let client = APIClient(baseURL: URL(string: "http://ems.local")!, token: "test", transport: transport)
        var draft = try await client.fetchInstallation()
        draft.select(.gridFuse, .string("1x25"))
        let response = try await client.saveInstallation(draft, page: .meters, winter: false)
        let baseline = await transport.baseline
        XCTAssertEqual(baseline, ["control.grid_fuse": .null, "ev.circuit_a": .number(16),
                                  "control.grid_limit_w": .null])
        draft.accept(response, for: .meters)
        XCTAssertEqual(draft.limitBaseline(for: .meters)?["control.grid_limit_w"], .number(5750))
        XCTAssertEqual(draft.limitBaseline(for: .meters)?["control.grid_fuse"], .string("1x25"))
    }

    func testRejectedAndIncompleteSavesLeaveTheDraftAvailable() async throws {
        for status in [403, 422, 200] {
            let transport = InstallationTransport(role: "admin", rejectedSaveStatus: status)
            let client = APIClient(baseURL: URL(string: "http://ems.local")!, token: "test", transport: transport)
            var draft = try await client.fetchInstallation()
            draft.edit(.capacity, text: "12,5", winter: false)
            do {
                _ = try await client.saveInstallation(draft, page: .battery, winter: false)
                XCTFail("A save needs confirmation of every submitted value")
            } catch let error as APIClientError {
                XCTAssertEqual(error, status == 200 ? .invalidResponse : .httpStatus(status))
            }
            XCTAssertTrue(draft.dirty(.battery))
            XCTAssertEqual(draft.numbers[.capacity], 10.8)
        }
    }
}

private actor InstallationTransport: HTTPTransport {
    let role: String
    var baseline: [String: JSONValue]?
    var body: [String: JSONValue]?
    let rejectedSaveStatus: Int?
    init(role: String, rejectedSaveStatus: Int? = nil) {
        self.role = role
        self.rejectedSaveStatus = rejectedSaveStatus
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let url = try XCTUnwrap(request.url)
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test")
        let json: String
        switch (request.httpMethod, url.path) {
        case ("GET", "/api/auth"):
            json = #"{"required":true,"authenticated":true,"user":{"username":"demo","role":"\#(role)"}}"#
        case ("GET", "/api/settings"):
            json = #"{"configured_limits":["ev.circuit_a"],"values":{"ev.circuit_a":16,"control.grid_fuse":"3x25","control.grid_limit_w":17250,"battery.usable_kwh":10.8,"site.lat":0,"site.lon":3},"schema":[{"key":"site.lat","default":0},{"key":"site.lon","default":3}]}"#
        case ("POST", "/api/settings"):
            body = try JSONDecoder().decode([String: JSONValue].self, from: XCTUnwrap(request.httpBody))
            if let header = request.value(forHTTPHeaderField: "X-EMS-Expected-Limits") {
                baseline = try JSONDecoder().decode([String: JSONValue].self, from: Data(header.utf8))
            }
            json = rejectedSaveStatus == nil
                ? #"{"values":{"control.grid_fuse":"1x25","control.grid_limit_w":5750,"battery.usable_kwh":12.5,"site.lat":0,"site.lon":3}}"#
                : #"{"values":{"site.lat":0}}"#
        default: throw APIClientError.invalidResponse
        }
        let status = request.httpMethod == "POST" ? (rejectedSaveStatus ?? 200) : 200
        let response = try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
        return (Data(json.utf8), response)
    }
}
