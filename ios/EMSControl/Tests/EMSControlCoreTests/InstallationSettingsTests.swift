import Foundation
import XCTest
@testable import EMSControlCore

final class InstallationSettingsTests: XCTestCase {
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

    func testReadOnlyRoleAndOnlyChangedKeysOverHTTP() async throws {
        for role in ["reader", "unknown", "user", "admin"] {
            let transport = InstallationTransport(role: role)
            let client = APIClient(baseURL: URL(string: "http://ems.local")!, token: "test", transport: transport)
            var draft = try await client.fetchInstallation()
            XCTAssertEqual(draft.access, role == "admin" ? .admin : role == "user" ? .operate : .readOnly)
            XCTAssertTrue(draft.matchesDefaultLocation)
            draft.edit(.capacity, text: "12,5", winter: false)
            if draft.access == .readOnly {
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

    func testRejectedAndIncompleteSavesLeaveTheDraftAvailable() async throws {
        for status in [403, 422, 200] {
            let transport = InstallationTransport(role: "user", rejectedSaveStatus: status)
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
            json = #"{"values":{"battery.usable_kwh":10.8,"site.lat":0,"site.lon":3},"schema":[{"key":"site.lat","default":0},{"key":"site.lon","default":3}]}"#
        case ("POST", "/api/settings"):
            body = try JSONDecoder().decode([String: JSONValue].self, from: XCTUnwrap(request.httpBody))
            json = rejectedSaveStatus == nil
                ? #"{"values":{"battery.usable_kwh":12.5,"site.lat":0,"site.lon":3}}"#
                : #"{"values":{"site.lat":0}}"#
        default: throw APIClientError.invalidResponse
        }
        let status = request.httpMethod == "POST" ? (rejectedSaveStatus ?? 200) : 200
        let response = try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
        return (Data(json.utf8), response)
    }
}
