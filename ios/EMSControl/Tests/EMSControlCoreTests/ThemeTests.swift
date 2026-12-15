import XCTest
import EMSControlCore

final class ThemeTests: XCTestCase {
    func testDarkThemeTokensMatchWebPalette() {
        XCTAssertEqual(EMSTheme.dark.background.hex, "#111b1d")
        XCTAssertEqual(EMSTheme.dark.panel.hex, "#19272c")
        XCTAssertEqual(EMSTheme.dark.secondaryPanel.hex, "#223338")
        XCTAssertEqual(EMSTheme.dark.line.hex, "#324548")
        XCTAssertEqual(EMSTheme.dark.text.hex, "#f0f6f7")
        XCTAssertEqual(EMSTheme.dark.muted.hex, "#a1b5b9")
        XCTAssertEqual(EMSTheme.dark.accent.hex, "#61e2bd")
        XCTAssertEqual(EMSTheme.dark.amber.hex, "#e0a23a")
        XCTAssertEqual(EMSTheme.dark.error.hex, "#f4b0b0")
        XCTAssertEqual(EMSTheme.dark.winter.hex, "#5aa2e0")
    }

    func testLightThemeTokensMatchWebPalette() {
        XCTAssertEqual(EMSTheme.light.background.hex, "#f4f7f8")
        XCTAssertEqual(EMSTheme.light.panel.hex, "#ffffff")
        XCTAssertEqual(EMSTheme.light.secondaryPanel.hex, "#ecf2f3")
        XCTAssertEqual(EMSTheme.light.line.hex, "#dce5e7")
        XCTAssertEqual(EMSTheme.light.text.hex, "#142b33")
        XCTAssertEqual(EMSTheme.light.muted.hex, "#546873")
        XCTAssertEqual(EMSTheme.light.accent.hex, "#00725e")
        XCTAssertEqual(EMSTheme.light.amber.hex, "#b07410")
        XCTAssertEqual(EMSTheme.light.error.hex, "#c0392b")
        XCTAssertEqual(EMSTheme.light.winter.hex, "#2f7fc4")
        XCTAssertEqual(EMSTheme.light.priceCheap.hex, "#2f7fc4")
        XCTAssertEqual(EMSTheme.light.priceExpensive.hex, "#d9603f")
        XCTAssertEqual(EMSTheme.dark.priceCheap.hex, "#5aa2e0")
        XCTAssertEqual(EMSTheme.dark.priceExpensive.hex, "#f08a72")
        XCTAssertNotEqual(EMSTheme.light.priceCheap, EMSTheme.light.accent)
    }

    // Dashboard redesign phase 2: the status band's sky.
    func testSkyPhaseFollowsTheSun() {
        let sunrise = Date(timeIntervalSince1970: 1_800_000_000)
        let sunset = sunrise.addingTimeInterval(8 * 3600)
        XCTAssertEqual(SkyPhase.at(sunrise.addingTimeInterval(-2 * 3600), sunrise: sunrise, sunset: sunset), .night)
        XCTAssertEqual(SkyPhase.at(sunrise.addingTimeInterval(10 * 60), sunrise: sunrise, sunset: sunset), .dawn)
        XCTAssertEqual(SkyPhase.at(sunrise.addingTimeInterval(4 * 3600), sunrise: sunrise, sunset: sunset), .day)
        XCTAssertEqual(SkyPhase.at(sunset.addingTimeInterval(-10 * 60), sunrise: sunrise, sunset: sunset), .dusk)
        XCTAssertEqual(SkyPhase.at(sunset.addingTimeInterval(2 * 3600), sunrise: sunrise, sunset: sunset), .night)
    }

    func testSkyPhaseFallsBackToTheClock() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Europe/Amsterdam")!
        func at(_ hour: Int) -> Date {
            calendar.date(from: DateComponents(year: 2026, month: 12, day: 13, hour: hour))!
        }
        XCTAssertEqual(SkyPhase.at(at(3), sunrise: nil, sunset: nil, calendar: calendar), .night)
        XCTAssertEqual(SkyPhase.at(at(7), sunrise: nil, sunset: nil, calendar: calendar), .dawn)
        XCTAssertEqual(SkyPhase.at(at(12), sunrise: nil, sunset: nil, calendar: calendar), .day)
        XCTAssertEqual(SkyPhase.at(at(19), sunrise: nil, sunset: nil, calendar: calendar), .dusk)
        XCTAssertEqual(SkyPhase.at(at(22), sunrise: nil, sunset: nil, calendar: calendar), .night)
    }

    private func luminance(_ color: HexColor) -> Double {
        let hex = color.hex.dropFirst()
        let channels = stride(from: 0, to: 6, by: 2).map { offset -> Double in
            let start = hex.index(hex.startIndex, offsetBy: offset)
            let value = Double(Int(hex[start..<hex.index(start, offsetBy: 2)], radix: 16)!) / 255
            return value <= 0.03928 ? value / 12.92 : pow((value + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    }

    func testResidentTextContrastOnDashboardAndCards() {
        for theme in [EMSTheme.light, .dark] {
            for surface in [theme.background, theme.panel, theme.secondaryPanel] {
                for ink in [theme.text, theme.muted, theme.accent, theme.warningText, theme.informationText, theme.error] {
                    let a = luminance(surface)
                    let b = luminance(ink)
                    XCTAssertGreaterThanOrEqual((max(a, b) + 0.05) / (min(a, b) + 0.05), 4.5,
                                                "\(ink.hex) on \(surface.hex)")
                }
            }
        }
    }

    func testSkyKeepsWhiteTextReadableAndAvoidsDataColours() {
        let dataColours = [EMSTheme.light.winter, EMSTheme.light.accent, EMSTheme.dark.accent,
                           EMSTheme.light.amber, EMSTheme.dark.amber]
        for phase in SkyPhase.allCases {
            for colour in [phase.colors.top, phase.colors.bottom] {
                XCTAssertGreaterThanOrEqual(1.05 / (luminance(colour) + 0.05), 4.5, "\(phase) \(colour.hex)")
                XCTAssertFalse(dataColours.contains(colour), "\(phase) reuses a data colour")
            }
        }
    }

    func testDailyMomentDecodesAndToleratesNoMoment() throws {
        let price = try JSONDecoder.ems.decode(DailyMomentResponse.self, from: Data(
            #"{"moment":{"kind":"negative_price","price_eur_per_kwh":-0.03}}"#.utf8))
        XCTAssertEqual(price.moment, DailyMoment(kind: "negative_price", priceEurPerKwh: -0.03))
        let sun = try JSONDecoder.ems.decode(DailyMomentResponse.self, from: Data(
            #"{"moment":{"kind":"slept_on_sun","battery_kwh":3.4}}"#.utf8))
        XCTAssertEqual(sun.moment?.batteryKwh, 3.4)
        let none = try JSONDecoder.ems.decode(DailyMomentResponse.self, from: Data(#"{"moment":null}"#.utf8))
        XCTAssertNil(none.moment)
    }

    func testPlanRibbonColoursMatchTheWeb() {
        XCTAssertEqual(EMSTheme.dark.gridCharge, HexColor("#e27bbf"))
        XCTAssertEqual(EMSTheme.light.gridCharge, HexColor("#b23a86"))
        XCTAssertEqual(EMSTheme.dark.house, HexColor("#a583e0"))
        XCTAssertEqual(EMSTheme.light.house, HexColor("#7c5cc4"))
    }
}
