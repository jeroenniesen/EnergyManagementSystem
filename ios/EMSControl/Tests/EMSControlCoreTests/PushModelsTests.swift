import Foundation
import XCTest
@testable import EMSControlCore

final class PushModelsTests: XCTestCase {
    func testDeviceTokenHexPreservesLeadingZeroesAndUsesLowercase() {
        XCTAssertEqual(APNSDeviceToken.hexString(from: Data([0x00, 0x03, 0x0f, 0x10, 0xab, 0xff])), "00030f10abff")
    }

    func testEnvironmentUsesInfoPlistValue() {
        XCTAssertEqual(APNSEnvironment(infoDictionary: ["APS_ENVIRONMENT": "sandbox"]), .sandbox)
        XCTAssertEqual(APNSEnvironment(infoDictionary: ["APS_ENVIRONMENT": "production"]), .production)
    }

    func testEnvironmentRejectsMissingOrInvalidConfiguration() {
        XCTAssertNil(APNSEnvironment(infoDictionary: [:]))
        XCTAssertNil(APNSEnvironment(infoDictionary: ["APS_ENVIRONMENT": "development"]))
        XCTAssertNil(APNSEnvironment(infoDictionary: ["APS_ENVIRONMENT": "$(APS_ENVIRONMENT)"]))
        XCTAssertNil(APNSEnvironment(infoDictionary: ["APS_ENVIRONMENT": true]))
    }
}
