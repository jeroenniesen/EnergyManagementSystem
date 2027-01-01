import XCTest
@testable import EMSControlCore

/// The same cases as the web's energyDestinations.test.ts.
final class EnergyDestinationsTests: XCTestCase {
    private func flows(_ values: [String: Any] = [
        "period": "day", "unit": "kWh", "has_data": true,
        "solar_to_home": 3.6, "solar_to_car": 0.6, "solar_to_battery": 4.8, "solar_to_grid": 2.2,
        "battery_to_home": 4.6, "battery_to_car": 0.0, "battery_to_grid": 0.0,
        "grid_to_home": 2.2, "grid_to_car": 6.9, "grid_to_battery": 0.3,
    ]) throws -> EnergyFlows {
        try decode(values)
    }

    private func decode<T: Decodable>(_ object: Any) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: JSONSerialization.data(withJSONObject: object))
    }

    private func plug(_ name: String, _ value: Double?, partial: Bool = false) throws -> PlugReport.Device {
        try decode([
            "id": name, "name": name, "platform": "shelly", "kind": "other", "room": "", "parent": "",
            "value": value.map { $0 as Any } ?? NSNull(), "estimated": false, "partial": partial,
            "offline": value == nil, "series": [Any](),
        ] as [String: Any])
    }

    func testBothSidesAddUpWithTheBiggestDeviceFirstAndTheRestLast() throws {
        let model = try XCTUnwrap(EnergyDestinations(
            flows: flows(), devices: [plug("TV", 0.5), plug("Droger", 2.1)], conflict: false))
        XCTAssertEqual(model.homeRows.map(\.id), ["device:Droger", "device:TV", "rest"])
        XCTAssertEqual(model.storedRows.map(\.id), ["battery", "grid"])
        let from = model.sources.reduce(0) { $0 + $1.value }
        let to = (model.homeRows + model.carRows + model.storedRows).reduce(0) { $0 + $1.value }
        XCTAssertEqual(from, 25.2, accuracy: 0.001)
        XCTAssertEqual(to, from, accuracy: 0.001)
        XCTAssertEqual(model.biggest?.id, "car")
        XCTAssertEqual(try XCTUnwrap(model.carRows.first).fromGrid, 0.92, accuracy: 0.001)
    }

    func testWithoutPlugsTheHomeIsOneWholeAndNothingIsCompared() throws {
        let model = try XCTUnwrap(EnergyDestinations(flows: flows(), devices: [], conflict: false))
        XCTAssertEqual(model.homeRows.map(\.id), ["home"])
        XCTAssertNil(model.biggest)
    }

    func testImpossibleAndPartialPlugReadingsAreNamed() throws {
        let over = try XCTUnwrap(EnergyDestinations(flows: flows(), devices: [plug("Droger", 14)], conflict: true))
        XCTAssertEqual(over.note, .over)
        XCTAssertEqual(over.homeRows.map(\.id), ["home"])
        XCTAssertEqual(over.deviceShare, 0)
        let partial = try XCTUnwrap(EnergyDestinations(
            flows: flows(), devices: [plug("Droger", 2, partial: true), plug("TV", nil)], conflict: false))
        XCTAssertEqual(partial.note, .partial)
        XCTAssertEqual(partial.homeRows.first?.atLeast, true)
        XCTAssertEqual(partial.silent, ["TV"])
    }

    func testSmallDevicesFoldAndOpen() throws {
        let nine = try (0..<9).map { try plug("D\($0)", 1 - Double($0) / 10) }
        let folded = try XCTUnwrap(EnergyDestinations(flows: flows(), devices: nine, conflict: false))
        XCTAssertEqual(folded.homeRows.map(\.id).suffix(2), ["more", "rest"])
        XCTAssertEqual(folded.homeRows.count, 8)
        let open = try XCTUnwrap(EnergyDestinations(flows: flows(), devices: nine, conflict: false, expanded: true))
        XCTAssertEqual(open.homeRows.count, 10)
    }

    func testNothingMeasuredShowsNothingAndNowIsInWatts() throws {
        XCTAssertNil(EnergyDestinations(flows: try flows(["has_data": false]), devices: [], conflict: false))
        XCTAssertNil(EnergyDestinations(flows: try flows(["has_data": true, "grid_to_home": 0.01]), devices: [], conflict: false))
        let now = try XCTUnwrap(EnergyDestinations(
            flows: flows(["has_data": true, "period": "now", "unit": "W", "grid_to_home": 180]), devices: [], conflict: false))
        XCTAssertTrue(now.live)
        XCTAssertEqual(now.home, 180)
        let started = try XCTUnwrap(EnergyDestinations(
            flows: flows(["has_data": true, "unit": "W", "grid_to_home": 300]), devices: [plug("Droger", 2400)], conflict: true))
        XCTAssertEqual(started.note, .apart)
    }
}
