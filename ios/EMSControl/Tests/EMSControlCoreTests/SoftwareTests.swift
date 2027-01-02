import XCTest
@testable import EMSControlCore

final class SoftwareTests: XCTestCase {
    func testPinnedApprovalAndSiteTime() throws {
        let json = """
        {"version":"1","zone":"Europe/Amsterdam","managed":true,"fresh":true,
        "watching":true,"can_manage":true,"alerts":false,"nightly":true,"tibber":true,
        "pending":false,"available":"2","enabled":true,"trusted":true,"revision":7,
        "phase":"idle","observed":1792800000,"sequence":"9223372036854775806"}
        """
        func decode(_ source: String) throws -> SoftwareStatus {
            try JSONDecoder.ems.decode(SoftwareStatus.self, from: Data(source.utf8))
        }
        let state = try decode(json)
        let approval = try XCTUnwrap(SoftwareApproval(.schedule, snapshot: state))
        XCTAssertEqual(approval.sequence, "9223372036854775806")
        XCTAssertEqual(approval.revision, 7)
        for key in ["watching", "fresh", "can_manage", "enabled", "trusted"] {
            let other = try decode(json.replacingOccurrences(of: "\"\(key)\":true", with: "\"\(key)\":false"))
            XCTAssertNil(SoftwareApproval(.schedule, snapshot: other))
        }
        for hour in ["00", "01", "02"] {
            let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-10-25T\(hour):30:00Z"))
            let now = Date(timeIntervalSince1970: 1792800000)
            XCTAssertEqual(state.validTime(date, now: now), hour == "02")
            XCTAssertFalse(state.validTime(date, now: date))
        }
    }
}
