import XCTest
import UIKit

final class DemoModeUITests: XCTestCase {
    @MainActor
    func testResidentScreensInDutch() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        for (tab, element) in [("Inzichten", "insights.report.headline"),
                               ("Auto", "car.trip"), ("Activiteit", "activity.entry.first")] {
            let button = app.tabBars.buttons[tab]
            XCTAssertTrue(button.waitForExistence(timeout: 8))
            button.tap()
            XCTAssertTrue(app.descendants(matching: .any).matching(identifier: element)
                .firstMatch.waitForExistence(timeout: 5))
            let image = XCTAttachment(screenshot: app.screenshot())
            image.name = tab
            image.lifetime = .keepAlways
            add(image)
        }
        let search = app.textFields.firstMatch
        search.tap()
        search.typeText("onvindbaar123")
        XCTAssertTrue(app.staticTexts["Geen resultaten"].waitForExistence(timeout: 4))
    }

    @MainActor
    func testEnergyHome() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let solar = app.buttons["energy.solar"]
        XCTAssertTrue(solar.waitForExistence(timeout: 8))
        for name in ["grid", "battery", "home", "car"] {
            XCTAssertTrue(app.buttons["energy." + name].isHittable)
        }
        let image = XCTAttachment(screenshot: app.screenshot())
        image.name = "Energie"
        image.lifetime = .keepAlways
        add(image)
        solar.tap()
        XCTAssertTrue(app.descendants(matching: .any)["energy.detail"].waitForExistence(timeout: 3))
        solar.tap()
        app.buttons["energy.play"].tap()
        XCTAssertTrue(app.buttons["energy.now"].waitForExistence(timeout: 3))
        app.buttons["energy.now"].tap()
        XCTAssertFalse(app.buttons["energy.now"].exists)
        let chart = app.descendants(matching: .any)["energy.time"].firstMatch
        let start = chart.coordinate(withNormalizedOffset: CGVector(dx: 0.8, dy: 0.5))
        start.tap()
        XCTAssertTrue(app.buttons["energy.now"].waitForExistence(timeout: 3))
        let tapped = chart.value as? String
        let end = chart.coordinate(withNormalizedOffset: CGVector(dx: 0.2, dy: 0.5))
        start.press(forDuration: 0.1, thenDragTo: end)
        XCTAssertNotEqual(chart.value as? String, tapped)
        app.buttons["energy.now"].tap()
        let before = chart.frame.minY
        // swipeUp() on a 50-point chart is short enough to register as a tap.
        // Start on the chart and move a finger a full 200 points up the page.
        let centre = chart.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        centre.press(forDuration: 0.1, thenDragTo: centre.withOffset(CGVector(dx: 0, dy: -200)))
        XCTAssertLessThan(chart.frame.minY, before)
        XCTAssertFalse(app.buttons["energy.now"].exists)
    }

    override func setUpWithError() throws {
        continueAfterFailure = false
    }

    @MainActor
    func testDemoModeWalksAllTabs() throws {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset"]
        app.launch()

        let viewDemo = app.buttons["connection.viewDemo"]
        XCTAssertTrue(viewDemo.waitForExistence(timeout: 5))
        if !viewDemo.isHittable {
            app.swipeUp()
        }
        viewDemo.tap()

        let banner = app.descendants(matching: .any).matching(identifier: "demo.mode.banner").firstMatch
        XCTAssertTrue(banner.waitForExistence(timeout: 5))

        let tabBar = app.tabBars.firstMatch
        XCTAssertTrue(tabBar.waitForExistence(timeout: 3))

        tabBar.buttons["Dashboard"].tap()
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "dashboard.metric.battery").firstMatch
                .waitForExistence(timeout: 3)
        )

        tabBar.buttons["Insights"].tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "insights.report.headline").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabBar.buttons["Car"].tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "car.tab.content").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabBar.buttons["Activity"].tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "activity.entry.first").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabBar.buttons["Chat"].tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "chat.question.field").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabBar.buttons["Dashboard"].tap()
        app.buttons["dashboard.settings"].tap()
        let leaveDemo = app.buttons["settings.leaveDemo"]
        for _ in 0..<3 where !leaveDemo.isHittable { app.swipeUp() }
        XCTAssertTrue(leaveDemo.isHittable)
        leaveDemo.tap()
        app.sheets["Leave demo?"].buttons["Leave Demo"].tap()

        XCTAssertTrue(viewDemo.waitForExistence(timeout: 5))
    }

    @MainActor
    func testDashboardOpensPlanSavingsCarAndNotifications() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()

        let tip = app.buttons["dashboard.washTip"]
        XCTAssertTrue(tip.waitForExistence(timeout: 5))
        tip.tap()
        let washTipBar = app.navigationBars["Wash tip"]
        XCTAssertTrue(washTipBar.waitForExistence(timeout: 3))
        XCTAssertTrue(app.staticTexts["Wash between 12:30 and 14:30"].exists)
        washTipBar.buttons.firstMatch.tap()

        let plan = app.buttons["dashboard.plan"]
        XCTAssertTrue(plan.waitForExistence(timeout: 5))
        if !plan.isHittable { app.swipeUp() }
        XCTAssertTrue(plan.isHittable)
        plan.tap()
        XCTAssertTrue(app.navigationBars["Battery plan"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.staticTexts["Battery charge"].exists)
        app.navigationBars["Battery plan"].buttons.firstMatch.tap()

        app.buttons["dashboard.savings"].tap()
        XCTAssertTrue(app.navigationBars["Insights"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.descendants(matching: .any)["insights.bill.paid"].firstMatch.waitForExistence(timeout: 3))

        app.tabBars.buttons["Dashboard"].tap()
        app.buttons["dashboard.car"].tap()
        XCTAssertTrue(app.navigationBars["Car"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.descendants(matching: .any)["car.tab.content"].firstMatch.exists)

        app.tabBars.buttons["Dashboard"].tap()
        app.buttons["dashboard.notifications"].tap()
        XCTAssertTrue(app.navigationBars["Notifications"].waitForExistence(timeout: 3))
        app.navigationBars["Notifications"].buttons.firstMatch.tap()

        let systemDetails = app.buttons["dashboard.system"]
        if !systemDetails.isHittable { app.swipeUp() }
        systemDetails.tap()
        XCTAssertTrue(app.navigationBars["System details"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.staticTexts["Live readings"].exists)
    }

    @MainActor
    func testBatteryPlanKeepsSingleColumnAndTimeSelectionOnRegularIPhone() throws {
        let simulatorModel = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"]
        guard UIDevice.current.userInterfaceIdiom == .phone, simulatorModel != "iPhone19,4" else {
            throw XCTSkip("This test covers the standard iPhone route.")
        }
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()

        let plan = app.buttons["dashboard.plan"]
        XCTAssertTrue(plan.waitForExistence(timeout: 5))
        plan.tap()
        let readByTime = app.buttons["Read timeline by time"]
        XCTAssertTrue(readByTime.waitForExistence(timeout: 5))
        if !readByTime.isHittable { app.swipeUp() }
        readByTime.tap()
        let nextTime = app.buttons["Next time"]
        XCTAssertTrue(nextTime.waitForExistence(timeout: 3))
        XCTAssertTrue(app.buttons["Previous time"].isEnabled, "Open on the latest measurement, not the first sample.")
        if !nextTime.isHittable { app.swipeUp() }
        nextTime.tap()
        let time = app.staticTexts["dashboard.plan.selectedTime"]
        XCTAssertTrue(time.exists)
        let selected = time.label

        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        let landscape = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            app.frame.width > app.frame.height
        }, object: nil)
        XCTAssertEqual(XCTWaiter.wait(for: [landscape], timeout: 5), .completed)
        XCTAssertTrue(time.waitForExistence(timeout: 5))
        XCTAssertEqual(time.label, selected)
        XCTAssertFalse(app.descendants(matching: .any)["dashboard.plan.columns"].firstMatch.exists)
        XCTAssertFalse(app.descendants(matching: .any)["dashboard.plan.tabletop"].firstMatch.exists)
    }

    @MainActor
    func testDashboardInDutchWithAccessibilityTextSize() {
        let app = XCUIApplication()
        app.launchArguments = [
            "-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL",
            "-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"
        ]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()

        XCTAssertTrue(app.staticTexts["Je huis draait op zonnestroom"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.descendants(matching: .any)["dashboard.metric.battery"].firstMatch.exists)
        let washTip = app.buttons["dashboard.washTip"]
        XCTAssertTrue(washTip.exists)
        XCTAssertTrue(washTip.label.contains("Later vandaag wassen of afwassen"))
        let plan = app.buttons["dashboard.plan"]
        for _ in 0..<3 where !plan.isHittable { app.swipeUp() }
        XCTAssertTrue(plan.isHittable)
        plan.tap()
        XCTAssertTrue(app.navigationBars["Batterijplan"].waitForExistence(timeout: 3))
    }
}
