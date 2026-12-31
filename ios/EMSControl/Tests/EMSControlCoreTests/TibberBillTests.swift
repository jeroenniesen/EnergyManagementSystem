import Foundation
import XCTest
@testable import EMSControlCore

final class TibberBillTests: XCTestCase {
    func testReconciliationIsOptionalAndPreservesZeroAndMissing() throws {
        let data = Data(#"{"available":true,"comparison":{"matched":0,"excluded":{"tariff":3}}}"#.utf8)
        let comparison = try JSONDecoder.ems.decode(TibberBillSnapshot.self, from: data).comparison
        XCTAssertEqual(comparison?.matched, 0)
        XCTAssertEqual(comparison?.excluded["tariff"], 3)
        XCTAssertNil(comparison?.differenceEur)
    }

    func testDecodesTheBillRoute() throws {
        let json = """
        {"period": "month", "label": "2026-12", "partial": true, "available": true, "error": null,
         "days_in_window": 31, "days_with_data": 14, "through": "2026-12-14",
         "import_kwh": 140.0, "cost_eur": 35.0, "export_kwh": 56.0, "profit_eur": 7.0,
         "net_eur": 28.0, "days": []}
        """.data(using: .utf8)!
        let bill = try JSONDecoder.ems.decode(TibberBillSnapshot.self, from: json)
        XCTAssertEqual(bill.daysWithData, 14)
        XCTAssertEqual(bill.netEur, 28.0)
        XCTAssertEqual(bill.through, "2026-12-14")
        XCTAssertTrue(bill.hasBilledDays)
    }

    func testNotOnTibberShowsNothing() throws {
        let json = #"{"period": "day", "available": false, "error": "no_token"}"#.data(using: .utf8)!
        let bill = try JSONDecoder.ems.decode(TibberBillSnapshot.self, from: json)
        XCTAssertFalse(bill.hasBilledDays)
        XCTAssertFalse(TibberBillSnapshot(available: true, daysWithData: 0, through: "2026-12-14",
                                          netEur: 0).hasBilledDays)
    }
}
