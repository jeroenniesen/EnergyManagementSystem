import XCTest
import UIKit

final class DemoModeUITests: XCTestCase {
    @MainActor
    func testSoftwareAcrossPoses() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        for (pose, flags) in [("Phone", []), ("Book", ["-UITestDivision"]),
                              ("Table", ["-UITestDivision", "-UITestHorizontal"]),
                              ("Flat", ["-UITestDivision", "-UITestFlat"]),
                              ("Narrow", ["-UITestDivision", "-UITestNarrowPane"])] {
            app.launchArguments = ["-UITestSoftware", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            let orientation: UIDeviceOrientation = ["Book", "Flat"].contains(pose) ? .landscapeLeft : .portrait
            XCUIDevice.shared.orientation = orientation
            app.launch()
            XCUIDevice.shared.orientation = orientation
            let review = app.buttons["Review update"].firstMatch
            XCTAssertTrue(review.waitForExistence(timeout: 12), pose)
            review.tap()
            let schedule = app.buttons["Schedule"].firstMatch
            XCTAssertTrue(schedule.waitForExistence(timeout: 4), pose)
            schedule.tap()
            let confirm = app.buttons["Confirm schedule"].firstMatch
            XCTAssertTrue(confirm.waitForExistence(timeout: 4), pose)
            if pose == "Phone" {
                XCUIDevice.shared.orientation = .landscapeRight
                XCTAssertTrue(confirm.waitForExistence(timeout: 4))
            }
            capturePage(app, name: "Updates-" + pose)
            app.buttons["Back"].firstMatch.tap()
            app.buttons["Recovery"].firstMatch.tap()
            XCTAssertTrue(app.staticTexts["Recent events"].firstMatch.waitForExistence(timeout: 4), pose)
        }
    }

    @MainActor
    func testHomeGuide() {
        XCUIDevice.shared.orientation = .portrait
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let guide = app.buttons["myDay.guide"].firstMatch
        XCTAssertTrue(guide.waitForExistence(timeout: 12))
        for _ in 0..<4 where !guide.isHittable { app.swipeUp() }
        guide.tap()
        let topic = app.buttons["guide.topic"].firstMatch
        XCTAssertTrue(topic.waitForExistence(timeout: 6))
        capturePage(app, name: "GuideStart")
        for page in ["Help", "Today", "Your week"] {
            topic.tap()
            let choice = app.buttons[page].firstMatch
            guard choice.waitForExistence(timeout: 4) else { return XCTFail(page) }
            choice.tap()
            if page == "Help" {
                let link = app.buttons.matching(NSPredicate(format: "label IN %@", ["View installation", "Open Tibber settings"])).firstMatch
                XCTAssertTrue(link.waitForExistence(timeout: 5))
                for _ in 0..<4 where !link.isHittable { app.swipeUp() }
                link.tap()
                XCTAssertTrue(app.buttons["settings.back"].firstMatch.waitForExistence(timeout: 6))
                app.buttons["Close"].firstMatch.tap()
                XCTAssertTrue(topic.waitForExistence(timeout: 5))
            }
            if page == "Your week" {
                XCTAssertTrue(app.staticTexts["The last seven days"].firstMatch.waitForExistence(timeout: 5))
                let coverage = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "1/7 days with amounts"))
                XCTAssertTrue(coverage.firstMatch.waitForExistence(timeout: 5))
                XCUIDevice.shared.orientation = .landscapeLeft
                XCTAssertTrue(app.staticTexts["The last seven days"].firstMatch.waitForExistence(timeout: 5))
                XCTAssertTrue(coverage.firstMatch.waitForExistence(timeout: 5))
                if app.frame.width >= 800 && app.frame.height < 500 {
                    XCTAssertTrue(coverage.firstMatch.frame.intersects(app.frame))
                }
                let landscape = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
                landscape.name = "GuideLandscape"
                landscape.lifetime = .keepAlways
                add(landscape)
                XCUIDevice.shared.orientation = .portrait
                XCTAssertTrue(topic.waitForExistence(timeout: 5))
                XCTAssertTrue(coverage.firstMatch.waitForExistence(timeout: 5))
                let review = app.buttons["week.review"].firstMatch
                XCTAssertTrue(review.waitForExistence(timeout: 5))
                for _ in 0..<4 where !review.isHittable { app.swipeUp() }
                review.tap()
                let day = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'week.day.'")).firstMatch
                XCTAssertTrue(day.waitForExistence(timeout: 6))
                let dayID = day.identifier
                day.tap()
                XCTAssertTrue(day.isSelected)
                XCUIDevice.shared.orientation = .landscapeLeft
                // The first accessible bar can change after rotation. Follow the selected date.
                let sameDay = app.buttons[dayID].firstMatch
                XCTAssertTrue(sameDay.waitForExistence(timeout: 5))
                XCTAssertTrue(sameDay.wait(for: \.isSelected, toEqual: true, timeout: 5))
                let details = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
                details.name = "WeekReviewLandscape"
                details.lifetime = .keepAlways
                add(details)
                app.buttons["week.done"].firstMatch.tap()
                XCUIDevice.shared.orientation = .portrait
                XCTAssertTrue(topic.waitForExistence(timeout: 5))
            }
            capturePage(app, name: "Guide" + page)
        }
        app.buttons["Close"].firstMatch.tap()
        XCTAssertTrue(guide.waitForExistence(timeout: 5))
    }

    @MainActor
    func testBatteryProgramsAcrossPoses() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchEnvironment["EMS_UI_BATTERY_OPTIONS"] = #"""
        {"revision":"test","watch":true,"editable":false,"trial":true,"history":[],
         "active":{"mode":"auto","value":0},"saved":{"mode":"safe","value":65,"reserve":2,"advice":false},
         "current":{"state":"planned","pct":40},
         "preview":{"state":"planned","pct":65,"cost":0.31,"kwh":2,"soc":45,
          "points":[{"time":"02:00","buy":true,"price":0.15,"pct":45},{"time":"07:00","buy":false,"pct":65}]}}
        """#
        defer { XCUIDevice.shared.orientation = .portrait }
        for (pose, flags) in [("Phone", []), ("Book", ["-UITestDivision"]),
                              ("Table", ["-UITestDivision","-UITestHorizontal"]),
                              ("Flat", ["-UITestDivision","-UITestFlat"]),
                              ("Narrow", ["-UITestDivision","-UITestNarrowPane"])] {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            let orientation: UIDeviceOrientation = pose == "Book" || pose == "Flat" ? .landscapeLeft : .portrait
            XCUIDevice.shared.orientation = .portrait
            app.launch()
            XCTAssertTrue(app.buttons["dashboard.settings"].waitForExistence(timeout: 10))
            XCUIDevice.shared.orientation = orientation
            for id in ["dashboard.settings", "settings.battery", "battery.compare"] {
                let button = app.buttons[id].firstMatch
                guard button.waitForExistence(timeout: 10) else { return XCTFail(pose + " " + id) }
                button.tap()
            }
            XCTAssertTrue(app.staticTexts["65%"].firstMatch.waitForExistence(timeout: 5), pose)
            XCTAssertTrue(app.staticTexts["Trial · inactive"].firstMatch.exists)
            let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            image.name = "Battery modes " + pose
            image.lifetime = .keepAlways
            add(image)
            app.buttons["Close"].firstMatch.tap()
            app.terminate()
        }
    }

    @MainActor
    func testReviewAcrossPoses() throws {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        for (pose, flags) in [("Phone", []), ("Book", ["-UITestDivision"]),
                              ("Table", ["-UITestDivision","-UITestHorizontal"]),
                              ("Flat", ["-UITestDivision","-UITestFlat"]),
                              ("Narrow", ["-UITestDivision","-UITestNarrowPane"])] {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            let position: UIDeviceOrientation = pose == "Book" || pose == "Flat" ? .landscapeLeft : .portrait
            XCUIDevice.shared.orientation = position
            app.launch()
            XCUIDevice.shared.orientation = position
            tabButton(app, "My day").tap()
            let yesterday = app.buttons["Yesterday"].firstMatch
            XCTAssertTrue(yesterday.waitForExistence(timeout: 6))
            yesterday.tap()
            let toggle = app.buttons["dayReview.details"].firstMatch
            XCTAssertTrue(toggle.waitForExistence(timeout: 6))
            toggle.tap()
            XCTAssertTrue(app.staticTexts["Solar output"].firstMatch.waitForExistence(timeout: 5)
                || app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "Solar output")).firstMatch.exists)
            capturePage(app, name: "Review-" + pose)
            app.buttons["Today"].firstMatch.tap()
            XCTAssertTrue(toggle.waitForNonExistence(timeout: 5))
            app.terminate()
        }
    }

    @MainActor
    func testUnavailableTrialKeepsTheDayPicker() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchEnvironment["EMS_UI_HOUSEHOLD"] = "{}"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
        tabButton(app, "My day").tap()
        let pages = app.descendants(matching: .any)["batteryDay.pages"].firstMatch
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        app.buttons["Energy plan"].firstMatch.tap()
        XCTAssertTrue(app.staticTexts["No current energy plan"].waitForExistence(timeout: 5))
        app.buttons["Try again"].firstMatch.tap()
        XCTAssertTrue(app.buttons["Energy plan"].firstMatch.isSelected)
        pages.buttons["Yesterday"].tap()
        XCTAssertTrue(app.buttons["dayReview.details"].waitForExistence(timeout: 5))
        XCTAssertEqual(pages.buttons.count, 2)
    }

    @MainActor
    func testDuoBatteryReadingAndGroupedPlan() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchEnvironment["EMS_UI_GOAL"] = #"""
        {"created":"2026-12-18T21:00:00Z","deadline":"2026-12-19T06:00:00Z","updated":"2026-12-19T06:00:32Z",
         "target_soc_pct":80,"state":"missed","soc_pct":79.4,"original":[{"ts":"2026-12-19T06:00:00Z","soc_pct":80}],
         "actual":[],"forecast":[],"events":[]}
        """#
        let intervals = [("12:29","16:15",78,78,0), ("16:15","17:00",78,69,-1200),
                         ("17:00","21:00",69,15,-1450), ("21:00","21:45",15,7,-1150),
                         ("21:45","22:00",7,5,-840), ("22:00","00:00",5,5,0)]
        let events = intervals.map { start,end,from,to,watts in
            """
            {"at":"2026-12-19T\(start):00Z","until":"2026-12-\(end == "00:00" ? "20" : "19")T\(end):00Z",
             "date":"2026-12-19","time":"\(start)","day":"Sat 19","end":"\(end)",
             "title":"\(watts == 0 ? "No charging" : "Your battery helps at home")",
             "why":"\(watts == 0 ? "The battery is waiting." : "Your home uses stored energy.")",
             "action":"\(watts == 0 ? "hold" : "home_supply")","house_w":1600,"solar_w":160,"car_w":0,
             "battery_w":\(watts),"home_pct":\(from),"home_end":\(to)}
            """
        }.joined(separator: ",")
        app.launchEnvironment["EMS_UI_HOUSEHOLD"] = """
        {"provisional":false,"home_target":78,"battery_due":"Sat 19 · 16:15",
         "plans":[{"mode":"home","title":"Home","detail":"Your home battery follows its own plan.",
         "low_risk":false,"events":[\(events)]}]}
        """
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_GB",
                               "-UITestDivision", "-UITestFlat", "-UITestControlLabel"]
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        app.launch()
        let goal = app.buttons["dashboard.chargeProgress"].firstMatch
        XCTAssertTrue(goal.waitForExistence(timeout: 8))
        XCTAssertTrue(goal.label.contains("79.4%"), goal.label)
        let control = app.buttons["dashboard.batteryControl"].firstMatch
        XCTAssertTrue(control.exists)
        XCTAssertFalse(control.isEnabled)
        XCTAssertLessThan(control.frame.height, 55)
        capturePage(app, name: "Duo-Battery")
        tabButton(app, "My day").tap()
        app.buttons["Energy plan"].firstMatch.tap()
        let choice = app.buttons["household.event.2026-12-19T17:00:00Z"]
        XCTAssertTrue(choice.waitForExistence(timeout: 5))
        XCTAssertEqual(app.staticTexts.matching(identifier: "Your battery helps at home").count, 1)
        XCTAssertFalse(app.buttons["energy.car"].exists)
        for _ in 0..<6 where !choice.isHittable && choice.frame.midY > app.frame.midY {
            let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.72, dy: 0.76))
            from.press(forDuration: 0.1, thenDragTo: from.withOffset(CGVector(dx: 0, dy: -120)),
                       withVelocity: .slow, thenHoldForDuration: 0.2)
        }
        XCTAssertTrue(choice.isHittable)
        choice.tap()
        XCTAssertTrue(choice.wait(for: \.isSelected, toEqual: true, timeout: 3))
        capturePage(app, name: "Duo-Grouped")
    }

    @MainActor
    func testDayPagesRemainAvailableDuringNavigationAndRefresh() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US",
                               "-UITestDivision", "-UITestFlat"]
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        app.launch()
        let day = tabButton(app, "My day")
        XCTAssertTrue(day.waitForExistence(timeout: 10))
        day.tap()
        let pages = app.descendants(matching: .any)["batteryDay.pages"].firstMatch
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        XCTAssertTrue(pages.buttons["Today"].isSelected)
        pages.buttons["Yesterday"].tap()
        XCTAssertTrue(app.buttons["dayReview.details"].waitForExistence(timeout: 5))
        XCTAssertEqual(pages.buttons.count, 2)
        app.buttons["Energy plan"].firstMatch.tap()
        let compare = app.buttons["household.compare"]
        XCTAssertTrue(compare.waitForExistence(timeout: 5))
        app.buttons["batteryDay.refresh"].tap()
        XCTAssertTrue(compare.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Energy plan"].firstMatch.isSelected)
        pages.buttons["Today"].tap()
        XCTAssertTrue(app.descendants(matching: .any)["batteryDay.chart"].firstMatch.waitForExistence(timeout: 5))
        XCTAssertEqual(pages.buttons.count, 2)
    }

    @MainActor
    func testHouseholdTrialAcrossPoses() throws {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        for (pose, flags) in [("Phone", []), ("Book", ["-UITestDivision"]),
                              ("Table", ["-UITestDivision","-UITestHorizontal"]),
                              ("Flat", ["-UITestDivision","-UITestFlat"]),
                              ("Narrow", ["-UITestDivision","-UITestNarrowPane"])] {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            let position: UIDeviceOrientation = pose == "Book" || pose == "Flat" ? .landscapeLeft : .portrait
            XCUIDevice.shared.orientation = position
            app.launch()
            XCUIDevice.shared.orientation = position
            let day = tabButton(app, "My day")
            XCTAssertTrue(day.waitForExistence(timeout: 10))
            day.tap()
            let plan = app.buttons["Energy plan"].firstMatch
            XCTAssertTrue(plan.waitForExistence(timeout: 6))
            plan.tap()
            let solar = app.buttons["energy.solar"].firstMatch
            XCTAssertTrue(solar.waitForExistence(timeout: 5))
            let step = app.buttons["household.event.2027-07-05T10:00:00Z"]
            XCTAssertTrue(step.waitForExistence(timeout: 5))
            if !step.isHittable { app.swipeUp() }
            step.tap()
            XCTAssertTrue(step.isSelected)
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = "Household-" + pose
            shot.lifetime = .keepAlways
            add(shot)
            if pose == "Phone" {
                let compare = app.buttons["Compare"].firstMatch
                if !compare.isHittable { app.swipeDown() }
                compare.tap()
                let immediate = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "As soon as possible")).firstMatch
                XCTAssertTrue(immediate.waitForExistence(timeout: 5))
                immediate.tap()
                XCTAssertTrue(app.staticTexts["Car on grid power"].firstMatch.waitForExistence(timeout: 5))
            }
            app.terminate()
        }
    }
    // The native vertical tab strip on Duo exposes individual buttons outside XCUIElementTypeTabBar.
    @MainActor
    private func tabButton(_ app: XCUIApplication, _ name: String) -> XCUIElement {
        let close = app.buttons["activity.close"]
        if close.exists {
            close.tap()
            XCTAssertTrue(close.waitForNonExistence(timeout: 4))
        }
        if name == "Activity" || name == "Activiteit" {
            tabButton(app, name == "Activity" ? "My day" : "Mijn dag").tap()
            let open = app.buttons["personal.activity"]
            XCTAssertTrue(open.waitForExistence(timeout: 5))
            return open
        }
        if app.tabBars.firstMatch.exists { return app.tabBars.buttons[name] }
        let predicate = NSPredicate(format: "label == %@ AND NOT (identifier BEGINSWITH 'energy.')", name)
        return app.buttons.matching(predicate).firstMatch
    }

    @MainActor
    private func capturePage(_ app: XCUIApplication, name: String) {
        let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        image.name = name
        image.lifetime = .keepAlways
        add(image)
    }

    @MainActor
    func testChargeGoalProgress() {
        let app = XCUIApplication()
        let goal = #"""
        {"created":"2026-12-16T12:30:00Z","deadline":"2026-12-16T15:00:00Z",
         "updated":"2026-12-16T13:00:00Z","target_soc_pct":50,"state":"adjusted",
         "soc_pct":17,"expected_pct":21,"ready_at":"2026-12-16T14:40:00Z",
         "original":[{"ts":"2026-12-16T12:30:00Z","soc_pct":5},{"ts":"2026-12-16T14:00:00Z","soc_pct":50}],
         "actual":[{"ts":"2026-12-16T12:30:00Z","soc_pct":5},{"ts":"2026-12-16T13:00:00Z","soc_pct":17}],
         "forecast":[{"ts":"2026-12-16T13:00:00Z","soc_pct":17},{"ts":"2026-12-16T14:40:00Z","soc_pct":50}],
         "events":[{"ts":"2026-12-16T12:30:00Z","soc_pct":5,"state":"on_track","ready_at":"2026-12-16T14:00:00Z"},
                   {"ts":"2026-12-16T13:00:00Z","soc_pct":17,"state":"adjusted","reason":"slow","ready_at":"2026-12-16T14:40:00Z"}]}
        """#
        app.launchEnvironment["EMS_UI_GOAL"] = goal
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses = [("Staand", []), ("Liggend", ["-UITestDivision", "-UITestFlat"]),
                     ("Boek", ["-UITestDivision"]), ("Tafel", ["-UITestDivision", "-UITestHorizontal"])]
        for (pose, flags) in poses {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"] + flags
            let position: UIDeviceOrientation = (pose == "Staand" || pose == "Tafel") ? .portrait : .landscapeLeft
            XCUIDevice.shared.orientation = position
            app.launch()
            XCUIDevice.shared.orientation = position
            XCTAssertTrue(app.buttons["energy.home"].waitForExistence(timeout: 10))
            let summary = app.buttons["dashboard.chargeProgress"].firstMatch
            guard summary.waitForExistence(timeout: 5) else { XCTFail(pose); return }
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = "Doel " + pose
            shot.lifetime = .keepAlways
            add(shot)
            for _ in 0..<4 where !summary.isHittable {
                let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.26, dy: 0.82))
                let to = app.coordinate(withNormalizedOffset: CGVector(dx: 0.26, dy: 0.64))
                from.press(forDuration: 0.1, thenDragTo: to)
            }
            summary.tap()
            XCTAssertTrue(app.navigationBars["Laaddoel"].waitForExistence(timeout: 5))
            let detail = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            detail.name = "Voortgang " + pose
            detail.lifetime = .keepAlways
            add(detail)
            app.terminate()
        }
    }

    @MainActor
    func testChargePriceExampleIsReadOnly() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_GOAL"] = #"""
        {"created":"2026-12-16T13:00:00Z","updated":"2026-12-16T14:00:00Z",
         "deadline":"2026-12-16T17:00:00Z","target_soc_pct":80,"state":"risk","reason":"price",
         "soc_pct":42,"projected_pct":68,"actual":[],"original":[],
         "events":[{"ts":"2026-12-16T14:00:00Z","state":"risk","reason":"price","soc_pct":42}],
         "forecast":[{"ts":"2026-12-16T14:00:00Z","soc_pct":42},{"ts":"2026-12-16T17:00:00Z","soc_pct":68}],
         "price_example":{"current_limit":0.30,"example_limit":0.35,"cost_delta_eur":0.46,
         "import_delta_kwh":1.35,"ready_at":"2026-12-16T16:30:00Z",
         "moment":{"ts":"2026-12-16T15:30:00Z","battery_w":-1350,"grid_w":1650,"load_w":300,"solar_w":0},
         "forecast":[{"ts":"2026-12-16T14:00:00Z","soc_pct":42},{"ts":"2026-12-16T16:30:00Z","soc_pct":80},
         {"ts":"2026-12-16T17:00:00Z","soc_pct":80}]}}
        """#
        app.launch()
        let summary = app.buttons["dashboard.chargeProgress"].firstMatch
        XCTAssertTrue(summary.waitForExistence(timeout: 10))
        XCTAssertTrue(summary.label.contains("68%"))
        summary.tap()
        let action = app.descendants(matching: .any)["goal.exampleHouse"].firstMatch
        XCTAssertTrue(action.waitForExistence(timeout: 5))
        action.tap()
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Uit het net'")).firstMatch
            .waitForExistence(timeout: 4))
        let legend = app.staticTexts["goal.curvesLegend"]
        XCTAssertTrue(legend.waitForExistence(timeout: 4))
        XCTAssertTrue(legend.label.contains("Voorbeeld"))
        XCTAssertFalse(legend.label.contains("Gemeten"))
        capturePage(app, name: "Prijsvergelijking")
        app.navigationBars.firstMatch.buttons.firstMatch.tap()
        XCTAssertTrue(summary.waitForExistence(timeout: 5))
        XCTAssertTrue(summary.label.contains("68%"))
    }

    @MainActor
    func testPersonalDay() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL", "-UITestDivision"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        XCTAssertTrue(app.buttons["dashboard.settings"].waitForExistence(timeout: 10))
        let today = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        today.name = "Vandaag"
        today.lifetime = .keepAlways
        add(today)
        let tab = tabButton(app, "Mijn dag")
        XCTAssertTrue(tab.waitForExistence(timeout: 10))
        tab.tap()
        let result = app.staticTexts["personal.result"]
        XCTAssertTrue(result.waitForExistence(timeout: 6))
        let portrait = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        portrait.name = "Persoonlijk"
        portrait.lifetime = .keepAlways
        add(portrait)
        let amount = app.buttons["2 kWh"]
        for _ in 0..<4 where !amount.isHittable { app.swipeUp() }
        amount.tap()
        XCTAssertTrue(result.label.contains("0,30"))
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        XCTAssertTrue(result.waitForExistence(timeout: 5))
        XCTAssertTrue(result.label.contains("0,30"))
        let landscape = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        landscape.name = "PersoonlijkLiggend"
        landscape.lifetime = .keepAlways
        add(landscape)
        app.buttons["personal.activity"].tap()
        let close = app.buttons["activity.close"]
        XCTAssertTrue(close.waitForExistence(timeout: 5))
        close.tap()
        XCTAssertTrue(result.waitForExistence(timeout: 5))
        XCTAssertTrue(result.label.contains("0,30"))
    }

    @MainActor
    func testMyDayOnDashboard() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let edit = app.buttons["myDay.customize"]
        XCTAssertTrue(edit.waitForExistence(timeout: 10))
        for _ in 0..<4 where !edit.isHittable { app.swipeUp() }
        XCTAssertTrue(edit.isHittable)
        edit.tap()
        let reset = app.buttons["myDay.restore"]
        XCTAssertTrue(reset.waitForExistence(timeout: 4))
        reset.tap()
        capturePage(app, name: "Kaarten")
        edit.tap()
        let history = app.buttons["myDay.history"]
        XCTAssertTrue(history.waitForExistence(timeout: 4))
        let explore = app.buttons["myDay.explore"]
        XCTAssertTrue(explore.waitForExistence(timeout: 4))
        // In portrait the Duo can leave the links behind the pinned demo banner.
        // A full swipe overshoots the timeline on the shorter display.
        for _ in 0..<6 {
            let y = explore.frame.midY
            let height = app.frame.height
            if y > height * 0.22, y < height * 0.8, explore.isHittable, history.isHittable { break }
            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.35, dy: 0.5))
            let distance = min(180, max(-180, height * 0.5 - y))
            start.press(forDuration: 0.1, thenDragTo: start.withOffset(CGVector(dx: 0, dy: distance)),
                        withVelocity: .slow, thenHoldForDuration: 0.25)
        }
        XCTAssertTrue(history.isHittable)
        XCTAssertTrue(explore.isHittable)
        XCTAssertTrue(app.buttons["myDay.now"].exists)
        capturePage(app, name: "Tijdlijn")
        explore.tap()
        let chart = app.descendants(matching: .any)["batteryDay.chart"]
        XCTAssertTrue(chart.waitForExistence(timeout: 6))
        capturePage(app, name: "Dagverloop")
        app.buttons["Gisteren"].tap()
        XCTAssertTrue(app.buttons["Energieplan"].exists)
        XCTAssertTrue(app.buttons["batteryDay.event.0"].waitForExistence(timeout: 4))
        app.buttons["batteryDay.event.0"].tap()
        app.buttons["batteryDay.close"].tap()
        XCTAssertTrue(history.waitForExistence(timeout: 4))
        history.tap()
        capturePage(app, name: "Mijn dag")
        history.tap()
    }

    @MainActor
    func testResidentTabsWithLargeDutchText() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL",
                               "-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        XCTAssertTrue(app.buttons["dashboard.settings"].waitForExistence(timeout: 8))
        capturePage(app, name: "GrootThuis")
        for (tab, id) in [("Inzichten", "insights.report.headline"), ("Auto", "car.trip"),
                          ("Activiteit", "activity.entry.first"), ("Assistent", "chat.question.field")] {
            let button = tabButton(app, tab)
            XCTAssertTrue(button.waitForExistence(timeout: 5))
            button.tap()
            let content = app.descendants(matching: .any)[id].firstMatch
            XCTAssertTrue(content.waitForExistence(timeout: 5))
            capturePage(app, name: "Groot" + tab)
            if tab == "Activiteit" {
                let filter = app.buttons["activity.filter"].firstMatch
                XCTAssertTrue(filter.isHittable)
                XCTAssertGreaterThanOrEqual(filter.frame.height, 44)
                filter.tap()
                let manual = app.buttons["Handmatige wijzigingen"].firstMatch
                XCTAssertTrue(manual.waitForExistence(timeout: 4))
                manual.tap()
                XCTAssertEqual(filter.value as? String, "Handmatige wijzigingen")
                capturePage(app, name: "GrootFilter")
            }
        }
        let input = app.descendants(matching: .any)["chat.question.field"].firstMatch
        XCTAssertTrue(input.isHittable)
        XCTAssertLessThanOrEqual(input.frame.maxX, app.frame.maxX)
    }

    @MainActor
    func testPlanAndNotificationsInDutch() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let plan = app.buttons["dashboard.plan"]
        XCTAssertTrue(plan.waitForExistence(timeout: 8))
        for _ in 0..<3 where !plan.isHittable { app.swipeUp() }
        plan.tap()
        let bar = app.navigationBars["Batterijplan"]
        XCTAssertTrue(bar.waitForExistence(timeout: 5))
        capturePage(app, name: "Batterijplan")
        goBack(app, from: bar)
        app.buttons["dashboard.notifications"].tap()
        XCTAssertTrue(app.descendants(matching: .any)["notifications.reports"].firstMatch.waitForExistence(timeout: 5))
        capturePage(app, name: "Meldingen")
    }

    @MainActor
    func testHelpAndWashTipInDutch() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let help = tabButton(app, "Assistent")
        XCTAssertTrue(help.waitForExistence(timeout: 8))
        help.tap()
        let flow = app.buttons["chat.faq.app.flow"]
        XCTAssertTrue(flow.waitForExistence(timeout: 5))
        flow.tap()
        XCTAssertTrue(app.descendants(matching: .any)["chat.answer"].firstMatch.waitForExistence(timeout: 3))
        capturePage(app, name: "Assistent")

        tabButton(app, "Vandaag").tap()
        app.buttons["dashboard.washTip"].tap()
        let bar = app.navigationBars["Wastip"]
        XCTAssertTrue(bar.waitForExistence(timeout: 4))
        capturePage(app, name: "Wastip")
        let ask = app.buttons["wash.help"]
        if !ask.isHittable { app.swipeUp() }
        ask.tap()
        let use = app.buttons["chat.useQuestion"]
        XCTAssertTrue(use.waitForExistence(timeout: 4))
        XCTAssertTrue(app.staticTexts["chat.context.answer"].exists)
        XCTAssertFalse(app.buttons["chat.faq.app.wash"].exists)
        XCTAssertFalse(app.buttons["chat.send"].isEnabled)
        use.tap()
        let field = app.descendants(matching: .any)["chat.question.field"].firstMatch
        XCTAssertEqual(field.value as? String, "Hoe gebruik ik de wastip?")
        XCTAssertTrue(app.buttons["chat.send"].isEnabled)
        app.buttons["chat.dismissKeyboard"].tap()
        capturePage(app, name: "Vraag")
        app.buttons["chat.send"].tap()
        let reply = app.staticTexts.matching(NSPredicate(
            format: "identifier != %@ AND label CONTAINS %@", "chat.context.answer", "EMS start je apparaat niet"
        ))
        XCTAssertTrue(reply.firstMatch.waitForExistence(timeout: 4))
        app.buttons["chat.close"].tap()
        XCTAssertTrue(bar.waitForExistence(timeout: 4))
    }

    @MainActor
    private func openHomeSettings(_ app: XCUIApplication) {
        let open = app.buttons["dashboard.settings"]
        let overflow = app.buttons["BottomOverflowBarButtonItem"].firstMatch
        if !open.waitForExistence(timeout: 3), overflow.exists {
            overflow.tap()
        }
        let button = open.exists ? open : app.buttons["Settings"].firstMatch
        XCTAssertTrue(button.waitForExistence(timeout: 6))
        button.tap()
    }

    @MainActor
    private func settingsDestination(_ id: String, _ app: XCUIApplication) {
        let target = app.buttons["settings." + id].firstMatch
        for _ in 0..<2 where !target.exists && app.buttons["settings.back"].exists {
            app.buttons["settings.back"].firstMatch.tap()
        }
        if !target.waitForExistence(timeout: 1) {
            let topic = ["overview", "diagnostics"].contains(id) ? "admin" : "home"
            let button = app.buttons["settings." + topic].firstMatch
            if !button.isHittable { app.swipeUp() }
            if button.waitForExistence(timeout: 3) { button.tap() }
        }
        XCTAssertTrue(target.waitForExistence(timeout: 5), id)
    }

    @MainActor
    func testSettingsDirectoryAcrossPoses() {
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        let poses: [(String, UIDeviceOrientation, [String])] = [
            ("Portrait", .portrait, []), ("Landscape", .landscapeLeft, []),
            ("OpenPortrait", .portrait, ["-UITestDivision","-UITestHorizontal","-UITestFlat"]),
            ("OpenLandscape", .landscapeLeft, ["-UITestDivision","-UITestFlat"]),
            ("Book", .landscapeLeft, ["-UITestDivision"]),
            ("Table", .portrait, ["-UITestDivision","-UITestHorizontal"]),
            ("Narrow", .portrait, ["-UITestDivision","-UITestNarrowPane"])
        ]
        for (pose, orientation, flags) in poses {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            app.launch()
            XCUIDevice.shared.orientation = orientation
            openHomeSettings(app)
            let home = app.buttons["settings.home"].firstMatch
            guard home.waitForExistence(timeout: 6) else { return XCTFail(pose + " home") }
            if !app.buttons["settings.meters"].exists { home.tap() }
            let grid = app.buttons["settings.meters"].firstMatch
            guard grid.waitForExistence(timeout: 4) else { return XCTFail(pose + " grid") }
            grid.tap()
            let circuit = app.textFields["installation.ev.circuit_a"].firstMatch
            if !circuit.waitForExistence(timeout: 2) {
                // In table mode only the lower half contains the editor's scroll view.
                app.coordinate(withNormalizedOffset: CGVector(dx: 0.75, dy: 0.88))
                    .press(forDuration: 0.1, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.75, dy: 0.65)))
            }
            guard circuit.waitForExistence(timeout: 6) else { return XCTFail(pose + " circuit") }
            XCTAssertFalse(app.textFields["installation.ev.charger_kw"].exists)
            let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            image.name = "Settings-" + pose
            image.lifetime = .keepAlways
            add(image)
            app.buttons["settings.back"].firstMatch.tap()
            let charger = app.buttons["settings.charger"].firstMatch
            guard charger.waitForExistence(timeout: 4) else { return XCTFail(pose + " charger") }
            charger.tap()
            XCTAssertTrue(app.textFields["installation.ev.charger_kw"].waitForExistence(timeout: 5), pose)
            XCTAssertFalse(circuit.exists)
            app.terminate()
        }
    }

    @MainActor
    func testPeblarSetupAcrossPoses() throws {
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses: [[String]] = [["-UITestDivision","-UITestHorizontal"], [], ["-UITestDivision"],
            ["-UITestDivision","-UITestNarrowPane"], ["-UITestDivision","-UITestFlat"],
            ["-UITestDivision","-UITestFlat","-UITestHorizontal"]]
        for (index, flags) in poses.enumerated() {
            let app = XCUIApplication()
            app.launchEnvironment["EMS_UI_DEMO"] = "1"
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            app.launch()
            openHomeSettings(app)
            settingsDestination("house", app)
            app.buttons["settings.house"].tap()
            let addButton = app.buttons["house.add"].firstMatch
            XCTAssertTrue(addButton.waitForExistence(timeout: 6))
            addButton.tap()
            let link = app.buttons["house.peblar"].firstMatch
            guard link.waitForExistence(timeout: 6) else { return XCTFail("Missing Peblar entry") }
            link.tap()
            XCTAssertTrue(app.textFields["peblar.ip"].waitForExistence(timeout: 6))
            XCTAssertTrue(app.secureTextFields["peblar.token"].exists)
            XCTAssertFalse(app.buttons["Read settings"].isEnabled)
            let field = app.textFields["peblar.ip"]
            XCTAssertTrue(app.frame.contains(field.frame), "Address field clipped in pose " + String(index))
            // Capture the screen. The app snapshot can crop a rotated Duo window.
            let screenshot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            screenshot.name = "Peblar-setup-" + String(index)
            screenshot.lifetime = .keepAlways
            add(screenshot)
            app.buttons["peblar.close"].firstMatch.tap()
            let battery = app.buttons["house.add.battery"].firstMatch
            // Keep gestures in the active pane on a horizontal fold.
            if !battery.waitForExistence(timeout: 2) { link.swipeUp(velocity: .slow) }
            XCTAssertTrue(battery.waitForExistence(timeout: 6))
            battery.tap()
            let tower = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS '192.0.2.20'")).firstMatch
            XCTAssertTrue(tower.waitForExistence(timeout: 6))
            tower.tap()
            let limit = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'AC charge limit'")).firstMatch
            XCTAssertTrue(limit.waitForExistence(timeout: 4))
            XCTAssertTrue(limit.isHittable)
            capturePage(app, name: "Tower details " + String(index))
            app.terminate()
        }
    }

    @MainActor
    func testHousePostures() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        defer { XCUIDevice.shared.orientation = .portrait }
        for mode in ["-UITestOffset", "-UITestHorizontal", "-UITestNarrowPane", "-UITestFlat"] {
            let app = XCUIApplication()
            app.launchEnvironment["EMS_UI_DEMO"] = "1"
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US", "-UITestDivision", mode]
            XCUIDevice.shared.orientation = .portrait
            app.launch()
            openHomeSettings(app)
            settingsDestination("house", app)
            let house = app.buttons["settings.house"]
            XCTAssertTrue(house.waitForExistence(timeout: 6))
            house.tap()
            if mode == "-UITestOffset" || mode == "-UITestFlat" {
                XCUIDevice.shared.orientation = .landscapeLeft
            }
            let grid = app.buttons["house.node.grid"].firstMatch
            XCTAssertTrue(grid.waitForExistence(timeout: 5))
            grid.tap()
            // On a short outer display the horizontal fold leaves too little
            // height for two panes. The fuse and back button share the top pane.
            let canvas = app.windows.firstMatch.frame
            if mode == "-UITestHorizontal" && canvas.height < 500 {
                let back = app.buttons["house.back"].firstMatch
                let fuse = app.buttons["house.gridFuse"].firstMatch
                XCTAssertTrue(back.waitForExistence(timeout: 5))
                XCTAssertTrue(fuse.waitForExistence(timeout: 5))
                XCTAssertTrue(fuse.isHittable)
                XCTAssertLessThan(fuse.frame.midY, canvas.midY)
                capturePage(app, name: "House compact " + mode)
                back.tap()
                XCTAssertTrue(grid.waitForExistence(timeout: 5))
                app.terminate()
                continue
            }
            let name = app.textFields["Name"].firstMatch
            XCTAssertTrue(name.waitForExistence(timeout: 5), mode)
            if mode == "-UITestHorizontal" {
                XCTAssertLessThan(grid.frame.maxY, name.frame.minY)
            } else if mode == "-UITestNarrowPane" {
                XCTAssertTrue(app.buttons["house.back"].exists)
            } else if app.frame.width > 760 {
                XCTAssertLessThan(grid.frame.maxX, name.frame.minX)
            }
            capturePage(app, name: "House " + mode)
            app.terminate()
        }
    }

    @MainActor
    func testCarPickerAndGridConnection() {
        XCUIDevice.shared.orientation = .portrait
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
        openHomeSettings(app)
        let car = app.buttons["settings.car"]
        XCTAssertTrue(app.buttons["settings.home"].waitForExistence(timeout: 6))
        if !car.exists || !car.isHittable {
            let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.55, dy: 0.86))
            let to = app.coordinate(withNormalizedOffset: CGVector(dx: 0.55, dy: 0.25))
            from.press(forDuration: 0.1, thenDragTo: to, withVelocity: .slow, thenHoldForDuration: 0.4)
        }
        XCTAssertTrue(car.waitForExistence(timeout: 4))
        car.tap()
        let picker = app.buttons["installation.ev.car_id"].firstMatch
        XCTAssertTrue(picker.waitForExistence(timeout: 6))
        picker.tap()
        let option = app.buttons["car.model.tesla-model-3-rwd"].firstMatch
        XCTAssertTrue(option.waitForExistence(timeout: 5))
        option.tap()
        let capacity = app.textFields["installation.ev.battery_kwh"].firstMatch
        if !capacity.waitForExistence(timeout: 2) { app.swipeUp() }
        XCTAssertTrue(capacity.waitForExistence(timeout: 5))
        XCTAssertEqual(capacity.value as? String, "57.5")
        let save = app.buttons["installation.save"].firstMatch
        for _ in 0..<3 {
            if save.exists && save.isHittable { break }
            app.swipeUp()
        }
        XCTAssertTrue(save.waitForExistence(timeout: 5))
        save.tap()
        XCTAssertTrue(app.staticTexts["installation.message"].firstMatch.waitForExistence(timeout: 5))
        app.terminate()
        app.launch()
        openHomeSettings(app)
        settingsDestination("house", app)
        let house = app.buttons["settings.house"]
        XCTAssertTrue(house.waitForExistence(timeout: 6))
        house.tap()
        let grid = app.buttons["house.node.grid"].firstMatch
        XCTAssertTrue(grid.waitForExistence(timeout: 6))
        grid.tap()
        let fuse = app.buttons["house.gridFuse"].firstMatch
        XCTAssertTrue(fuse.waitForExistence(timeout: 6))
        fuse.tap()
        let circuit = app.textFields["installation.ev.circuit_a"].firstMatch
        if !circuit.waitForExistence(timeout: 2) { app.swipeUp() }
        XCTAssertTrue(circuit.waitForExistence(timeout: 6))
    }

    @MainActor
    func testGuidedSetupResume() {
        XCUIDevice.shared.orientation = .portrait
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        openHomeSettings(app)
        settingsDestination("house", app)
        let house = app.buttons["settings.house"]
        XCTAssertTrue(house.waitForExistence(timeout:8))
        house.tap()
        let guide = app.buttons["house.guide"].firstMatch
        XCTAssertTrue(guide.waitForExistence(timeout:8))
        guide.tap()
        let next = app.buttons["house.continue"].firstMatch
        XCTAssertTrue(next.waitForExistence(timeout:5))
        next.tap()
        XCTAssertTrue(app.staticTexts["Connect devices"].firstMatch.waitForExistence(timeout:6))
        app.buttons["Save for later"].firstMatch.tap()
        XCTAssertTrue(guide.waitForExistence(timeout:6))
        XCUIDevice.shared.orientation = .landscapeLeft
        guide.tap()
        XCTAssertTrue(app.staticTexts["Connect devices"].firstMatch.waitForExistence(timeout:6))
        capturePage(app,name:"Resume guided setup")
    }

    @MainActor
    func testPersonalIllustration() {
        XCUIDevice.shared.orientation = .portrait
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        openHomeSettings(app)
        settingsDestination("house", app)
        let house = app.buttons["settings.house"]
        XCTAssertTrue(house.waitForExistence(timeout:8))
        house.tap()
        let editor = app.buttons["house.appearance"].firstMatch
        XCTAssertTrue(editor.waitForExistence(timeout:8))
        editor.tap()
        let toggle = app.switches["house.customArt"].firstMatch
        if !toggle.waitForExistence(timeout:2) { editor.swipeUp(velocity:.slow) }
        XCTAssertTrue(toggle.waitForExistence(timeout:5),app.debugDescription)
        if toggle.value as? String != "1" {
            toggle.coordinate(withNormalizedOffset:CGVector(dx:0.9,dy:0.5)).tap()
        }
        let swatch = app.buttons["Gevel Terracotta"].firstMatch
        XCTAssertTrue(swatch.waitForExistence(timeout:5))
        if !swatch.isHittable { app.swipeUp() }
        swatch.tap()
        XCTAssertTrue(swatch.isSelected)
        capturePage(app,name:"Persoonlijk huis")
        let paint = app.buttons["Lak Blauw"].firstMatch
        for _ in 0..<3 where !paint.isHittable { app.swipeUp() }
        XCTAssertTrue(paint.isHittable)
        paint.tap()
        XCTAssertTrue(paint.isSelected)
        XCTAssertTrue(swatch.isSelected)
        capturePage(app,name:"Persoonlijke auto")
        let cancel = app.buttons["house.cancelArt"].firstMatch
        for _ in 0..<4 where !cancel.isHittable { app.swipeUp() }
        XCTAssertTrue(cancel.isHittable)
        cancel.tap()
        XCTAssertFalse(swatch.exists)
    }

    @MainActor
    func testHouseSettings() {
        XCUIDevice.shared.orientation = .portrait
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let settings = app.buttons["dashboard.settings"]
        XCTAssertTrue(settings.waitForExistence(timeout: 10))
        settings.tap()
        settingsDestination("house", app)
        let house = app.buttons["settings.house"]
        XCTAssertTrue(house.waitForExistence(timeout: 5))
        house.tap()
        let car = app.buttons["house.node.car"].firstMatch
        XCTAssertTrue(car.waitForExistence(timeout: 6))
        capturePage(app, name: "Mijn huis")
        car.tap()
        let tab = app.buttons["Load balancing"].firstMatch
        XCTAssertTrue(tab.waitForExistence(timeout: 4))
        tab.tap()
        let balance = app.switches["house.balance"].firstMatch
        XCTAssertTrue(balance.waitForExistence(timeout: 4))
        balance.coordinate(withNormalizedOffset: CGVector(dx: 0.89, dy: 0.5)).tap()
        XCTAssertEqual(balance.value as? String, "0")
        XCUIDevice.shared.orientation = .landscapeLeft
        XCTAssertTrue(balance.waitForExistence(timeout: 5))
        capturePage(app, name: "Huis liggend")
        XCUIDevice.shared.orientation = .portrait
        let save = app.buttons["house.save"].firstMatch
        if !save.isHittable { app.swipeUp() }
        XCTAssertTrue(save.waitForExistence(timeout: 4))
        save.tap()
        XCTAssertTrue(car.waitForExistence(timeout: 4))
    }

    @MainActor
    func testInstallationSettingsInDutch() {
        XCUIDevice.shared.orientation = .portrait
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let open = app.buttons["dashboard.settings"]
        XCTAssertTrue(open.waitForExistence(timeout: 10))
        open.tap()
        let battery = app.buttons["settings.battery"]
        XCTAssertTrue(battery.waitForExistence(timeout: 5))
        battery.tap()
        let capacity = app.textFields["installation.battery.usable_kwh"]
        XCTAssertTrue(capacity.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["192.0.2.21"].firstMatch.exists)
        capturePage(app, name: "Batterij-instellingen")
        capacity.coordinate(withNormalizedOffset: CGVector(dx: 0.98, dy: 0.5)).tap()
        capacity.typeText("5")
        let done = app.buttons["Klaar"].firstMatch
        if done.isHittable { done.tap() }
        let save = app.buttons["installation.save"]
        for _ in 0..<3 where !save.exists || !save.isHittable { app.swipeUp() }
        XCTAssertTrue(save.waitForExistence(timeout: 3))
        save.tap()
        XCTAssertTrue(app.staticTexts["installation.message"].firstMatch.waitForExistence(timeout: 3))
        XCTAssertFalse(save.exists)
        // The Settings sheet keeps its own navigation bar after popping a detail.
        settingsDestination("meters", app)
        XCTAssertTrue(app.buttons["settings.meters"].waitForExistence(timeout: 3))
        app.buttons["settings.meters"].tap()
        XCTAssertTrue(app.staticTexts["192.0.2.10"].firstMatch.waitForExistence(timeout: 4))
        settingsDestination("charger", app)
        app.buttons["settings.charger"].tap()
        let balancing = app.switches["installation.house.charger_load_balancing"].firstMatch
        XCTAssertTrue(balancing.waitForExistence(timeout: 4))
        capturePage(app, name: "Energiemeters")
        settingsDestination("solar", app)
        XCTAssertTrue(app.buttons["settings.solar"].waitForExistence(timeout: 3))
        app.buttons["settings.solar"].tap()
        XCTAssertTrue(app.textFields["installation.site.kwp"].waitForExistence(timeout: 4))
        capturePage(app, name: "Zon en locatie")
        settingsDestination("notifications", app)
        let notifications = app.buttons["settings.notifications"]
        if !notifications.exists || !notifications.isHittable { app.swipeUp() }
        notifications.tap()
        XCTAssertTrue(app.switches["Pushmeldingen"].firstMatch.waitForExistence(timeout: 4))
    }

    @MainActor
    func testInstallationOverviewAndContract() {
        XCUIDevice.shared.orientation = .portrait
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let settings = app.buttons["dashboard.settings"]
        XCTAssertTrue(settings.waitForExistence(timeout: 10))
        settings.tap()
        settingsDestination("overview", app)
        let overview = app.buttons["settings.overview"]
        XCTAssertTrue(overview.waitForExistence(timeout: 6))
        capturePage(app, name: "Instellingen")
        overview.tap()
        XCTAssertTrue(app.descendants(matching: .any)["installation.health"].firstMatch.waitForExistence(timeout: 4))
        capturePage(app, name: "Installatiestatus")
        let diagnosis = app.buttons["installation.navigate.diagnostics"]
        if !diagnosis.isHittable { app.swipeUp() }
        diagnosis.tap()
        XCTAssertTrue(app.buttons["installation.navigate.overview"].waitForExistence(timeout: 4))
        settingsDestination("contract", app)
        let contract = app.buttons["settings.contract"]
        if !contract.isHittable { app.swipeUp() }
        contract.tap()
        let fee = app.textFields["installation.grid_fees.export_fee_eur_per_kwh"]
        XCTAssertTrue(fee.waitForExistence(timeout: 5))
        capturePage(app, name: "Energiecontract")
        settingsDestination("car", app)
        let car = app.buttons["settings.car"]
        if !car.isHittable { app.swipeUp() }
        car.tap()
        XCTAssertTrue(app.switches["installation.ev.advice_enabled"].firstMatch.waitForExistence(timeout: 5))
        capturePage(app, name: "Auto en laden")
    }

    @MainActor
    func testInstallationSettingsLandscape() {
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-UITestDivision", "-AppleLanguages", "(en)"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let open = app.buttons["dashboard.settings"]
        XCTAssertTrue(open.waitForExistence(timeout: 10))
        XCUIDevice.shared.orientation = .landscapeLeft
        open.tap()
        let battery = app.buttons["settings.battery"]
        XCTAssertTrue(battery.waitForExistence(timeout: 6))
        let capacity = app.textFields["installation.battery.usable_kwh"]
        if app.frame.width >= 800 && app.frame.width > app.frame.height {
            battery.tap()
            XCTAssertTrue(app.staticTexts["192.0.2.21"].firstMatch.waitForExistence(timeout: 3))
            XCTAssertLessThan(battery.frame.maxX, app.staticTexts["192.0.2.21"].firstMatch.frame.minX)
            let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            image.name = "Landscape settings"
            image.lifetime = .keepAlways
            add(image)
            for _ in 0..<3 where !capacity.exists {
                let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.73, dy: 0.79))
                let end = app.coordinate(withNormalizedOffset: CGVector(dx: 0.73, dy: 0.45))
                start.press(forDuration: 0.1, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.3)
            }
        } else {
            if !capacity.exists { battery.tap() }
            capturePage(app, name: "Compact settings")
        }
        XCTAssertTrue(capacity.waitForExistence(timeout: 4))
    }

    @MainActor
    func testSystemAndSettingsInDutch() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let system = app.buttons["dashboard.system"]
        XCTAssertTrue(system.waitForExistence(timeout: 8))
        for _ in 0..<3 where !system.isHittable { app.swipeUp() }
        system.tap()
        let bar = app.navigationBars["Systeemdetails"]
        XCTAssertTrue(bar.waitForExistence(timeout: 4))
        capturePage(app, name: "Systeemdetails")
        for (channel, watts) in [("grid", "Naar net, 320 W"), ("battery", "Laden, 280 W")] {
            let item = app.descendants(matching: .any)["system.flow." + channel].firstMatch
            let reading = item.label + " " + (item.value as? String ?? "")
            XCTAssertTrue(reading.contains(watts), reading)
        }
        XCTAssertTrue(app.staticTexts["Laden, 140 W"].firstMatch.exists)
        let raw = app.buttons["system.raw"].firstMatch
        for _ in 0..<3 where !raw.isHittable { app.swipeUp() }
        raw.tap()
        XCTAssertTrue(app.staticTexts["Net, -320 W"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.staticTexts["Batterij, -280 W"].exists)
        XCTAssertTrue(app.staticTexts["Hoofdbatterij, -140 W"].exists)
        goBack(app, from: bar)

        app.buttons["dashboard.settings"].tap()
        XCTAssertTrue(app.descendants(matching: .any)["settings.installation"].firstMatch.waitForExistence(timeout: 4))
        capturePage(app, name: "Instellingen")
        let leaveDemo = app.buttons["settings.leaveDemo"]
        for _ in 0..<3 where !leaveDemo.isHittable { app.swipeUp() }
        XCTAssertTrue(leaveDemo.isHittable)
    }

    @MainActor
    func testResidentScreensInDutch() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        for (tab, element) in [("Inzichten", "insights.report.headline"),
                               ("Auto", "car.trip"), ("Activiteit", "activity.entry.first")] {
            let button = tabButton(app, tab)
            XCTAssertTrue(button.waitForExistence(timeout: 8))
            button.tap()
            XCTAssertTrue(app.descendants(matching: .any).matching(identifier: element)
                .firstMatch.waitForExistence(timeout: 5))
            if tab == "Auto" {
                let next = app.descendants(matching: .any)["car.nextWindow"].firstMatch
                XCTAssertTrue(next.waitForExistence(timeout: 3))
                XCTAssertTrue(next.label.contains("02:00") && next.label.contains("04:15"))
            } else if tab == "Inzichten" {
                XCTAssertTrue(app.staticTexts["insights.saved"].exists)
                XCTAssertTrue(app.descendants(matching: .any)["insights.actions"].firstMatch.exists)
            }
            capturePage(app, name: tab)
        }
        let first = app.descendants(matching: .any)["activity.entry.first"].firstMatch
        first.tap()
        let technical = app.buttons["activity.technical"]
        XCTAssertTrue(technical.waitForExistence(timeout: 3))
        XCTAssertFalse(app.staticTexts["Soort gebeurtenis, manual_override"].exists)
        technical.tap()
        XCTAssertTrue(app.staticTexts["Soort gebeurtenis, manual_override"].waitForExistence(timeout: 3))
        let search = app.searchFields.firstMatch
        search.tap()
        search.typeText("woning")
        XCTAssertTrue(app.descendants(matching: .any)["activity.entry.first"].firstMatch.waitForExistence(timeout: 4))
        XCTAssertFalse(app.descendants(matching: .any)["activity.entry.2"].firstMatch.exists)
        search.typeText("onvindbaar123")
        XCTAssertTrue(app.staticTexts["Geen resultaten"].waitForExistence(timeout: 4))
    }

    @MainActor
    private func checkPlayback(_ app: XCUIApplication, label: String, capture name: String) {
        let play = app.buttons["energy.play"]
        let now = app.buttons["energy.now"]
        let stamp = app.staticTexts["energy.timestamp"]
        XCTAssertTrue(play.waitForExistence(timeout: 3))
        XCTAssertTrue(now.exists && stamp.exists)
        XCTAssertEqual(play.label, label)
        XCTAssertGreaterThanOrEqual(play.frame.width, 43)
        XCTAssertGreaterThanOrEqual(play.frame.height, 43)
        XCTAssertLessThanOrEqual(play.frame.height, 45, "Playback must fit a single row")
        XCTAssertLessThanOrEqual(play.frame.maxX, now.frame.minX)
        XCTAssertFalse(stamp.frame.intersects(play.frame))
        let capture = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        capture.name = name
        capture.lifetime = .keepAlways
        add(capture)
    }

    @MainActor
    func testHouseFollowsBatterySteps() {
        checkHouseSteps(narrow: false)
    }

    @MainActor
    func testHouseInNarrowPane() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        checkHouseSteps(narrow: true)
    }

    @MainActor
    private func checkHouseSteps(narrow: Bool) {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        if narrow { app.launchArguments += ["-UITestDivision", "-UITestNarrowPane"] }
        app.launch()
        let solar = app.buttons["energy.solar"]
        XCTAssertTrue(solar.waitForExistence(timeout: 10))
        let stamp = app.staticTexts["energy.timestamp"]
        let live = stamp.label
        let ring = app.descendants(matching: .any)["dashboard.metric.battery"].firstMatch
        let initialLevel = ring.value as? String
        let back = app.buttons["energy.now"]
        let measured = app.buttons["myDay.measured"]
        let planned = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'myDay.plan.'")).firstMatch
        let house = app.buttons["myDay.house"]
        XCTAssertTrue(house.waitForExistence(timeout: 4))
        for (row, kind) in [(measured, "Recorded"), (planned, "Forecast")] {
            XCTAssertTrue(row.waitForExistence(timeout: 4))
            for _ in 0..<6 where !row.isHittable || row.frame.midY > app.frame.height * 0.78 {
                let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.35, dy: 0.75))
                start.press(forDuration: 0.1, thenDragTo: start.withOffset(CGVector(dx: 0, dy: -145)),
                            withVelocity: .slow, thenHoldForDuration: 0.25)
            }
            XCTAssertTrue(row.isHittable)
            let before = row.frame.midY
            row.tap()
            XCTAssertTrue(back.waitForExistence(timeout: 4))
            XCTAssertTrue(stamp.label.contains(kind))
            XCTAssertTrue(house.label.contains(kind), house.label)
            XCTAssertTrue(house.label.contains("→"), house.label)
            XCTAssertTrue(app.descendants(matching: .any)["energy.compare"].firstMatch.exists)
            capturePage(app, name: (narrow ? "Narrow-Plan-" : "House-Plan-") + kind)
            XCTAssertEqual(row.frame.midY, before, accuracy: 2, "Selecting a time must keep your place")
            XCTAssertTrue(house.isHittable)
            house.tap()
            XCTAssertTrue(solar.wait(for: \.isHittable, toEqual: true, timeout: 4))
            XCTAssertTrue(row.isSelected)
            XCTAssertNotEqual(ring.value as? String, initialLevel)
            if narrow {
                XCTAssertLessThanOrEqual(row.frame.width, 320)
                XCTAssertFalse(stamp.frame.intersects(back.frame))
            }
            capturePage(app, name: (narrow ? "Narrow-" : "House-") + kind)
            back.tap()
            XCTAssertTrue(back.waitForNonExistence(timeout: 3))
            XCTAssertEqual(stamp.label, live)
            XCTAssertEqual(ring.value as? String, initialLevel)
        }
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
        checkPlayback(app, label: "Speel dag", capture: "TijdlijnNL")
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

    @MainActor
    override func setUp() async throws {
        try await super.setUp()
        XCUIDevice.shared.orientation = .portrait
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

        XCTAssertTrue(tabButton(app, "Today").waitForExistence(timeout: 3))

        tabButton(app, "Today").tap()
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "dashboard.metric.battery").firstMatch
                .waitForExistence(timeout: 3)
        )

        tabButton(app, "Insights").tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "insights.report.headline").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabButton(app, "Car").tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "car.tab.content").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabButton(app, "Activity").tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "activity.entry.first").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabButton(app, "Assistant").tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 3))
        XCTAssertTrue(
            app.descendants(matching: .any).matching(identifier: "chat.question.field").firstMatch
                .waitForExistence(timeout: 5)
        )

        tabButton(app, "Today").tap()
        app.buttons["dashboard.settings"].tap()
        let leaveDemo = app.buttons["settings.leaveDemo"]
        for _ in 0..<3 where !leaveDemo.isHittable { app.swipeUp() }
        XCTAssertTrue(leaveDemo.isHittable)
        leaveDemo.tap()
        app.sheets["Leave demo?"].buttons["Leave Demo"].tap()

        XCTAssertTrue(viewDemo.waitForExistence(timeout: 5))
    }

    @MainActor
    private func goBack(_ app: XCUIApplication, from bar: XCUIElement) {
        // A Duo can put Back outside the navigation bar, leaving only
        // contextual actions such as Mark All Read inside the bar.
        let back = app.buttons["BackButton"].firstMatch
        if back.exists { back.tap() } else { bar.buttons.firstMatch.tap() }
        XCTAssertTrue(bar.waitForNonExistence(timeout: 4))
    }

    @MainActor
    func testDayPathOpensOnInteractiveChart() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US", "-UITestDayPath"]
        app.launch()
        let chart = app.buttons["dashboard.dayGlance"].firstMatch
        for _ in 0..<5 where !chart.isHittable { app.swipeUp() }
        XCTAssertTrue(chart.isHittable)
        chart.tap()
        XCTAssertTrue(app.navigationBars["Battery plan"].waitForExistence(timeout: 5))
        let reading = app.descendants(matching: .any)["dashboard.plan.reading"].firstMatch
        XCTAssertTrue(reading.isHittable)
        XCTAssertTrue(app.staticTexts["Battery charge"].firstMatch.isHittable)
        XCTAssertTrue(app.staticTexts["Solar"].firstMatch.isHittable)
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
        goBack(app, from: washTipBar)

        let plan = app.buttons["dashboard.plan"]
        XCTAssertTrue(plan.waitForExistence(timeout: 5))
        if !plan.isHittable { app.swipeUp() }
        XCTAssertTrue(plan.isHittable)
        plan.tap()
        XCTAssertTrue(app.navigationBars["Battery plan"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.staticTexts["Battery charge"].exists)
        XCTAssertTrue(app.descendants(matching: .any)["dashboard.plan.reading"].firstMatch.exists)
        capturePage(app, name: "BatteryPlan")
        goBack(app, from: app.navigationBars["Battery plan"])

        app.buttons["dashboard.savings"].tap()
        XCTAssertTrue(app.navigationBars["Insights"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.descendants(matching: .any)["insights.bill.paid"].firstMatch.waitForExistence(timeout: 3))

        tabButton(app, "Today").tap()
        app.buttons["dashboard.car"].tap()
        XCTAssertTrue(app.navigationBars["Car"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.descendants(matching: .any)["car.tab.content"].firstMatch.exists)
        let nextWindow = app.descendants(matching: .any)["car.nextWindow"].firstMatch
        XCTAssertTrue(nextWindow.waitForExistence(timeout: 3))
        XCTAssertTrue(nextWindow.isHittable, "Opening the plan must leave the next charge window visible.")

        tabButton(app, "Today").tap()
        app.buttons["dashboard.notifications"].tap()
        XCTAssertTrue(app.navigationBars["Notifications"].waitForExistence(timeout: 3))
        XCTAssertTrue(app.staticTexts["Weekly reports"].waitForExistence(timeout: 3))
        capturePage(app, name: "Notifications")
        XCTAssertTrue(app.buttons["Mark all read"].isEnabled)
        app.buttons["Mark all read"].tap()
        XCTAssertFalse(app.buttons["Mark all read"].isEnabled)
        XCTAssertTrue(app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS 'Backup failed'")).firstMatch.exists)
        goBack(app, from: app.navigationBars["Notifications"])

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
        XCTAssertTrue(app.descendants(matching: .any)["dashboard.plan.goal"].firstMatch.waitForExistence(timeout: 4))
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

    @MainActor
    func testSelectionsAndDraftSurviveRotation() throws {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        #if targetEnvironment(simulator) && compiler(>=6.4.1)
        if #available(iOS 27.1, *), ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] != "iPhone19,4" {
            app.launchArguments.append("-UITestDivision")
        }
        #endif
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        defer { XCUIDevice.shared.orientation = .portrait }

        let battery = app.buttons["energy.battery"]
        XCTAssertTrue(battery.waitForExistence(timeout: 8))
        battery.tap()
        let detail = app.descendants(matching: .any)["energy.detail"].firstMatch
        XCTAssertTrue(detail.waitForExistence(timeout: 4))
        let time = app.descendants(matching: .any)["energy.time"].firstMatch
        if !time.isHittable { app.swipeUp() }
        time.coordinate(withNormalizedOffset: CGVector(dx: 0.8, dy: 0.5)).tap()
        XCTAssertTrue(app.buttons["energy.now"].waitForExistence(timeout: 4))
        checkPlayback(app, label: "Play day", capture: "SelectedTime")
        let selected = try XCTUnwrap(time.value as? String)
        let selectionLabel = detail.label
        XCTAssertFalse(selectionLabel.isEmpty)
        XCUIDevice.shared.orientation = .landscapeLeft
        XCTAssertTrue(detail.waitForExistence(timeout: 4))
        XCTAssertEqual(detail.label, selectionLabel)
        if app.launchArguments.contains("-UITestDivision"), app.frame.width >= 850 {
            XCTAssertTrue(app.descendants(matching: .any)["dashboard.duo.columns"].firstMatch.exists)
            XCTAssertGreaterThan(detail.frame.midX, app.frame.midX)
            if !app.buttons["energy.play"].isHittable { app.swipeUp() }
        }
        checkPlayback(app, label: "Play day", capture: "SelectedLandscape")
        XCTAssertEqual(time.value as? String, selected)
        XCTAssertTrue(app.buttons["energy.now"].exists)
        XCUIDevice.shared.orientation = .portrait

        tabButton(app, "Activity").tap()
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText("car")
        search.typeText("\n")
        let first = app.descendants(matching: .any)["activity.entry.first"].firstMatch
        XCTAssertTrue(first.waitForExistence(timeout: 4))
        first.tap()
        XCTAssertFalse(app.staticTexts["Event type, manual_override"].exists)
        let event = app.descendants(matching: .any)["activity.eventType"].firstMatch
        XCTAssertTrue(event.waitForExistence(timeout: 4))
        XCUIDevice.shared.orientation = .landscapeLeft
        XCTAssertEqual(search.value as? String, "car")
        XCTAssertTrue(event.waitForExistence(timeout: 4))
        if app.launchArguments.contains("-UITestDivision"), app.frame.width >= 850 {
            XCTAssertGreaterThan(event.frame.midX, app.frame.midX)
        }
        XCUIDevice.shared.orientation = .portrait

        // While search is active iOS replaces the sheet toolbar with a search dismissal button.
        if !app.buttons["activity.close"].exists {
            let cancel = app.buttons["Cancel"].firstMatch
            if cancel.exists { cancel.tap() } else { app.buttons["Close"].firstMatch.tap() }
        }
        XCTAssertTrue(app.buttons["activity.close"].waitForExistence(timeout: 5))
        tabButton(app, "Assistant").tap()
        let input = app.descendants(matching: .any)["chat.question.field"].firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 4))
        input.tap()
        input.typeText("solar")
        let closeKeyboard = app.buttons["chat.dismissKeyboard"]
        XCTAssertTrue(closeKeyboard.waitForExistence(timeout: 3))
        closeKeyboard.tap()
        XCTAssertEqual(input.value as? String, "solar")
        input.tap()
        XCUIDevice.shared.orientation = .landscapeLeft
        XCTAssertEqual(input.value as? String, "solar")
        XCUIDevice.shared.orientation = .portrait
        XCTAssertEqual(input.value as? String, "solar")
    }

    @MainActor
    func testAdviceSurvivesTabChange() {
        let app = XCUIApplication()
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launch()
        let tip = app.buttons["dashboard.washTip"]
        XCTAssertTrue(tip.waitForExistence(timeout: 8))
        tip.tap()
        XCTAssertTrue(app.navigationBars["Wash tip"].waitForExistence(timeout: 4))
        tabButton(app, "Car").tap()
        XCTAssertTrue(app.navigationBars["Car"].waitForExistence(timeout: 4))
        tabButton(app, "Today").tap()
        XCTAssertTrue(app.navigationBars["Wash tip"].waitForExistence(timeout: 4))
    }

    #if targetEnvironment(simulator) && compiler(>=6.4.1)
    @MainActor
    func testHelpAndDetailsAcrossTheFold() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL",
                               "-UITestDivision", "-UITestFlat"]
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        app.launch()
        guard app.frame.width >= 850 else { throw XCTSkip("Requires a wide landscape phone.") }
        let tip = app.buttons["dashboard.washTip"]
        XCTAssertTrue(tip.waitForExistence(timeout: 8))
        tip.tap()
        let bar = app.navigationBars["Wastip"]
        XCTAssertTrue(bar.waitForExistence(timeout: 4))
        let help = app.buttons["wash.help"]
        XCTAssertGreaterThan(help.frame.minX, app.staticTexts["Wassen tussen 12:30 en 14:30"].frame.maxX)
        let wash = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        wash.name = "WastipLiggend"
        wash.lifetime = .keepAlways
        add(wash)
        goBack(app, from: bar)
        tabButton(app, "Assistent").tap()
        let question = app.buttons["chat.faq.app.flow"]
        XCTAssertTrue(question.waitForExistence(timeout: 4))
        question.tap()
        let answer = app.descendants(matching: .any)["chat.answer"].firstMatch
        XCTAssertTrue(answer.waitForExistence(timeout: 4))
        XCTAssertGreaterThan(answer.frame.minX, question.frame.maxX)
        let landscape = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        landscape.name = "HulpLiggend"
        landscape.lifetime = .keepAlways
        add(landscape)
        XCUIDevice.shared.orientation = .portrait
        XCTAssertTrue(answer.waitForExistence(timeout: 4))
    }

    @MainActor
    func testTibberAcrossPoses() {
        checkTibber(largeText: false)
    }

    @MainActor
    func testTibberLargeText() {
        checkTibber(largeText: true)
    }

    @MainActor
    private func checkTibber(largeText: Bool) {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses: [(String, UIDeviceOrientation, [String])] = [
            ("Portrait", .portrait, []), ("Landscape", .landscapeLeft, []),
            ("OpenPortrait", .portrait, ["-UITestDivision","-UITestHorizontal","-UITestFlat"]),
            ("OpenLandscape", .landscapeLeft, ["-UITestDivision","-UITestFlat"]),
            ("Book", .landscapeLeft, ["-UITestDivision"]),
            ("Table", .portrait, ["-UITestDivision","-UITestHorizontal"]),
            ("Narrow", .portrait, ["-UITestDivision","-UITestNarrowPane"])
        ]
        for (pose, orientation, flags) in poses.prefix(largeText ? 1 : poses.count) {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            if largeText {
                app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXL"]
            }
            XCUIDevice.shared.orientation = orientation
            app.launch()
            XCUIDevice.shared.orientation = orientation
            openHomeSettings(app)
            func tap(_ id: String) -> Bool {
                let button = app.buttons[id].firstMatch
                for _ in 0..<16 {
                    if button.waitForExistence(timeout: 1), button.isHittable { button.tap(); return true }
                    let area = app.collectionViews.allElementsBoundByIndex.last ?? app.collectionViews.firstMatch
                    let from = area.coordinate(withNormalizedOffset: CGVector(dx: 0.6, dy: 0.80))
                    let to = area.coordinate(withNormalizedOffset: CGVector(dx: 0.6, dy: 0.38))
                    from.press(forDuration: 0.1, thenDragTo: to, withVelocity: .slow, thenHoldForDuration: 0.25)
                }
                XCTFail(pose + " " + id)
                return false
            }
            guard tap("settings.car"), tap("tibber.open"), tap("tibber.existing"), tap("tibber.allow"), tap("tibber.car") else { return }
            let connected = app.staticTexts["tibber.connected"]
            XCTAssertTrue(connected.waitForExistence(timeout: 4))
            XCTAssertEqual(connected.label, "Tesla Model Y")
            XCTAssertLessThanOrEqual(connected.frame.maxX, app.frame.maxX)
            XCTAssertTrue(app.staticTexts["68% · Tibber"].exists)
            let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            image.name = "Tibber-" + pose
            image.lifetime = .keepAlways
            add(image)
            guard tap("tibber.close") else { return }
            app.terminate()
        }
    }

    @MainActor
    func testInstallationAcrossPoses() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses: [(String, UIDeviceOrientation, [String])] = [
            ("Portrait", .portrait, []), ("Landscape", .landscapeLeft, []),
            ("OpenPortrait", .portrait, ["-UITestDivision","-UITestHorizontal","-UITestFlat"]),
            ("OpenLandscape", .landscapeLeft, ["-UITestDivision","-UITestFlat"]),
            ("Book", .landscapeLeft, ["-UITestDivision"]),
            ("Table", .portrait, ["-UITestDivision","-UITestHorizontal"]),
            ("Narrow", .portrait, ["-UITestDivision","-UITestNarrowPane"])
        ]
        for (pose, orientation, flags) in poses {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            XCUIDevice.shared.orientation = orientation
            app.launch()
            XCUIDevice.shared.orientation = orientation
            let car = tabButton(app, "Car")
            guard car.waitForExistence(timeout: 10) else { return XCTFail(pose + " car tab") }
            car.tap()
            let entry = app.buttons["car.installation"].firstMatch
            guard entry.waitForExistence(timeout: 6) else { return XCTFail(pose + " entry") }
            entry.tap()
            let row = app.buttons["installation.charger"].firstMatch
            guard row.waitForExistence(timeout: 6) else { return XCTFail(pose + " charger") }
            let pane = app.scrollViews.containing(.button, identifier: "installation.charger").firstMatch
            // A full swipe on the short cover display can fling the first row behind
            // the navigation bar. Move by a fraction of this pane and stop as soon as the button is hittable.
            let start = pane.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.86))
            let end = pane.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45))
            for _ in 0..<18 {
                if row.isHittable { break }
                print(pose, "installation scroll", pane.frame, row.frame)
                start.press(forDuration: 0.08, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.15)
            }
            let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            image.name = "Installation-" + pose
            image.lifetime = .keepAlways
            add(image)
            guard row.isHittable else { return XCTFail(pose + " scroll") }
            row.tap()
            let back = app.buttons["installation.back"].firstMatch
            guard back.waitForExistence(timeout: 5) else { return XCTFail(pose + " detail") }
            back.tap()
            XCTAssertTrue(row.waitForExistence(timeout: 5), pose)
            app.buttons["installation.close"].firstMatch.tap()
            XCTAssertTrue(entry.waitForExistence(timeout: 5), pose)
            app.terminate()
        }
    }

    @MainActor
    func testJouloAcrossPoses() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses: [(String, UIDeviceOrientation, [String])] = [
            ("Portrait", .portrait, []), ("Landscape", .landscapeLeft, []),
            ("OpenPortrait", .portrait, ["-UITestDivision","-UITestHorizontal","-UITestFlat"]),
            ("OpenLandscape", .landscapeLeft, ["-UITestDivision","-UITestFlat"]),
            ("Book", .landscapeLeft, ["-UITestDivision"]),
            ("Table", .portrait, ["-UITestDivision","-UITestHorizontal"]),
            ("Narrow", .portrait, ["-UITestDivision","-UITestNarrowPane"])
        ]
        for (pose, orientation, flags) in poses {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            XCUIDevice.shared.orientation = orientation
            app.launch()
            XCUIDevice.shared.orientation = orientation
            let car = tabButton(app, "Car")
            guard car.waitForExistence(timeout: 10) else { return XCTFail(pose + " car tab") }
            car.tap()
            print("Joulo pose", pose, app.frame.size)
            let heading = app.staticTexts["After ERE · estimate"].firstMatch
            guard heading.waitForExistence(timeout: 6) else { return XCTFail(pose + " costs") }
            // A short tabletop uses only the upper pane. Scroll the pane containing costs.
            let pane = app.scrollViews.containing(.staticText, identifier: "After ERE · estimate").firstMatch
            let region = pane.exists ? pane : app
            let start = region.coordinate(withNormalizedOffset: CGVector(dx: 0.33, dy: 0.78))
            let end = region.coordinate(withNormalizedOffset: CGVector(dx: 0.33, dy: 0.46))
            for _ in 0..<32 {
                if heading.isHittable { break }
                start.press(forDuration: 0.05, thenDragTo: end)
            }
            capturePage(app, name: "Joulo-" + pose)
            XCTAssertTrue(heading.isHittable, pose)
            XCTAssertTrue(app.staticTexts["Charging costs"].firstMatch.exists, pose)
            app.terminate()
        }
    }

    @MainActor
    func testChargingTrialPortrait() throws {
        try exerciseTrial(wide: false)
    }

    @MainActor
    func testChargingTrialLandscape() throws {
        try exerciseTrial(wide: true)
    }

    @MainActor
    private func exerciseTrial(wide: Bool) throws {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchEnvironment["EMS_UI_CAR_TRIAL"] = #"""
        {"declared":true,"source":"tibber","tracking":true,"reader":true,"meter":true,"balancing":true,
         "export_available":true,
         "active":{"start":"2026-06-29T12:00:00Z","departure":"2026-06-30T06:00:00Z","target":80,"soc":55,
          "restored":true,"scenarios":[{"sun_pct":100,"complete":true,"generation_kwh":10,"home_kwh":3,
          "battery_kwh":1,"solar_kwh":6,"grid_kwh":14,"cost_eur":3.55,
          "windows":[{"start":"2026-06-29T13:00:00Z","end":"2026-06-29T15:00:00Z","solar":true}]},
          {"sun_pct":0,"complete":false,"windows":[],"generation_kwh":0,"home_kwh":0,
          "battery_kwh":0,"solar_kwh":0,"grid_kwh":15}]},
         "learning":{"missed":1,"nightly":true,"setup":null,
          "last":{"code":"prices","summary":{"nl":"Wachten op tarieven","en":"Waiting for prices"},
                  "guide":{"nl":"Tarieven nodig","en":"Prices needed"}}},
         "capture":{"code":"saved","summary":{"nl":"Proefplan vastgelegd","en":"Trial plan saved"},
                    "guide":{"nl":"Tibber regelt het laden.","en":"Tibber controls charging."}},
         "profile":{"days":28,"minimum":5,"review_minimum":10,"samples":1,"sessions":2,"departures":1,
          "evaluation":{"confirmed":1,"below":0,"unknown":0,"compared":1,"cheaper":1,"dearer":0,
          "measured_cents":760,"planned_cents":720,"excluded":{}},
          "comparable":1,"session_kwh":44,"active_w":9500,"efficiency_pct":89,"learned":false,"review":false},
         "sessions":[{"start":"2026-06-27T18:00:00Z","departure":"2026-06-28T05:00:00Z","target":80,
          "matched":true,"age_days":9,"assumptions":{"personal":false,"assumed_w":11000,"efficiency":0.9},
          "measured_eur":7.6,"planned_eur":7.2,"charger_kwh":38,"measured_kwh":38,"planned_kwh":38,
          "measured_start":"2026-06-27T20:00:00Z","planned_start":"2026-06-28T00:00:00Z",
          "measured_solar":0,"planned_solar":0,"reached":"2026-06-28T04:30:00Z",
          "departure_status":"confirmed","level_pct":81,"level_at":"2026-06-28T04:55:00Z",
          "measured_windows":[{"start":"2026-06-27T20:00:00Z","end":"2026-06-28T00:00:00Z","solar":false}],
          "planned_windows":[{"start":"2026-06-28T00:00:00Z","end":"2026-06-28T04:00:00Z","solar":false}]}]}
        """#
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses = [("Phone", []), ("Landscape", []), ("Open", ["-UITestDivision","-UITestFlat"]),
                     ("OpenPortrait", ["-UITestDivision","-UITestFlat","-UITestHorizontal"]),
                     ("Book", ["-UITestDivision"]), ("Table", ["-UITestDivision","-UITestHorizontal"]),
                     ("Narrow", ["-UITestDivision","-UITestNarrowPane"])]
        for (pose, flags) in poses where ["Open","Book","Landscape"].contains(pose) == wide {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            XCUIDevice.shared.orientation = .portrait
            app.launch()
            let car = tabButton(app, "Car")
            XCTAssertTrue(car.waitForExistence(timeout: 10), pose)
            XCUIDevice.shared.orientation = wide ? .landscapeLeft : .portrait
            let orientation = NSPredicate { object, _ in
                guard let frame = (object as? XCUIApplication)?.frame else { return false }
                return (frame.width > frame.height) == wide
            }
            let ready = XCTNSPredicateExpectation(predicate: orientation, object: app)
            let rotated = XCTWaiter.wait(for: [ready], timeout: 4) == .completed
            if wide && !rotated && app.frame.width >= 450 && app.frame.height < 720 {
                throw XCTSkip("This Duo simulator stays in portrait. Exercise the wide layouts on a rotating simulator.")
            }
            XCTAssertTrue(rotated, pose)
            car.tap()
            XCTAssertTrue(app.staticTexts["Trial plan saved"].firstMatch.waitForExistence(timeout: 5), pose)
            XCTAssertTrue(app.progressIndicators["car.trial.departures"].firstMatch.exists, pose)
            if (pose == "Book" || pose == "Open") && app.frame.width >= 850 {
                let left = app.buttons["car.journey.compare"].firstMatch
                let right = app.buttons["Trial plan"].firstMatch
                XCTAssertTrue(right.waitForExistence(timeout: 6))
                XCTAssertLessThan(left.frame.maxX, right.frame.minX, pose)
            }
            for title in ["Trial plan","0%","Readings","History"] {
                let key = app.buttons[title].firstMatch
                guard key.waitForExistence(timeout: 6) else { return XCTFail(pose + " " + title) }
                key.tap()
                if title == "Readings" {
                    XCTAssertTrue(app.staticTexts["Learning about your car"].firstMatch.waitForExistence(timeout: 4), pose)
                    let review = app.buttons["car.chargingReview"].firstMatch
                    XCTAssertTrue(review.waitForExistence(timeout: 4), pose)
                    if pose == "Phone" {
                        // Keep the entire button clear of the navigation and floating tab bars.
                        for _ in 0..<4 {
                            let y = review.frame.midY
                            if y > 155 && y < app.frame.maxY - 200 && review.isHittable { break }
                            let center = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
                            let delta = min(260, max(-260, app.frame.midY - y))
                            center.press(forDuration: 0.1, thenDragTo: center.withOffset(CGVector(dx: 0, dy: delta)),
                                         withVelocity: .slow, thenHoldForDuration: 0.2)
                        }
                        XCTAssertTrue(review.isHittable, pose)
                        review.coordinate(withNormalizedOffset: CGVector(dx: 0.25, dy: 0.5)).tap()
                        let expanded = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "Expanded"), object: review)
                        XCTAssertEqual(XCTWaiter.wait(for: [expanded], timeout: 3), .completed, pose)
                        let detail = app.staticTexts["Battery level in the last 15 minutes before departure"].firstMatch
                        XCTAssertTrue(detail.waitForExistence(timeout: 3), pose)
                        review.tap()
                        XCTAssertTrue(detail.waitForNonExistence(timeout: 3), pose)
                        // The scroll to the details can leave History behind the demo banner.
                        app.swipeDown()
                    }
                }
                if title == "0%" {
                    XCTAssertTrue(app.staticTexts["Target out of reach in this scenario"].firstMatch.waitForExistence(timeout: 3), pose)
                }
            }
            let overview = app.staticTexts["How smart is our charging?"].firstMatch
            XCTAssertTrue(overview.waitForExistence(timeout: 4), pose)
            XCTAssertTrue(app.staticTexts["Full every night stays on."].firstMatch.waitForExistence(timeout: 4), pose)
            let zip = app.buttons["car.trial.export"].firstMatch
            XCTAssertTrue(zip.waitForExistence(timeout: 4), pose)
            if pose == "Phone" || pose == "Book" {
                app.buttons["Compare costs"].firstMatch.tap()
                XCTAssertTrue(app.staticTexts["Grid costs"].firstMatch.waitForExistence(timeout: 4), pose)
                XCTAssertTrue(app.descendants(matching: .any)
                    .matching(NSPredicate(format: "label CONTAINS %@", "Measured charging"))
                    .firstMatch.waitForExistence(timeout: 4), pose)
                app.buttons["Back"].firstMatch.tap()
                zip.tap()
                XCTAssertTrue(app.buttons["Save ZIP"].firstMatch.waitForExistence(timeout: 4), pose)
                app.buttons["Back"].firstMatch.tap()
            }
            let departure = app.buttons["trial.departure.2026-06-28T05:00:00Z"].firstMatch
            XCTAssertTrue(departure.waitForExistence(timeout: 4), pose)
            XCTAssertFalse(app.staticTexts["car.trip"].exists, "History must not show the next trip")
            app.buttons["trial.period"].firstMatch.tap()
            app.buttons["7 days"].firstMatch.tap()
            XCTAssertTrue(departure.waitForNonExistence(timeout: 3), pose)
            app.buttons["trial.period"].firstMatch.tap()
            app.buttons["14 days"].firstMatch.tap()
            XCTAssertTrue(departure.waitForExistence(timeout: 4), pose)
            departure.tap()
            XCTAssertTrue(app.buttons["Times"].firstMatch.waitForExistence(timeout: 4), pose)
            let confirmed = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "Target confirmed in time")).firstMatch
            XCTAssertTrue(confirmed.waitForExistence(timeout: 4), pose)
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = "Trial-" + pose
            shot.lifetime = .keepAlways
            add(shot)
            app.terminate()
        }
    }

    @MainActor
    func testJourneyPreview() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses = [("Portrait", []), ("Open", ["-UITestDivision", "-UITestFlat"]),
                     ("Book", ["-UITestDivision"]), ("Tabletop", ["-UITestDivision", "-UITestHorizontal"])]
        for (pose, flags) in poses {
            let orientation: UIDeviceOrientation = pose == "Open" || pose == "Book" ? .landscapeLeft : .portrait
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            if pose == "Open" || pose == "Tabletop" {
                app.launchArguments += ["-ems.art.v1", pose == "Open" ? "4124" : "0235"]
            }
            XCUIDevice.shared.orientation = orientation
            app.launch()
            XCUIDevice.shared.orientation = orientation
            let car = tabButton(app, "Car")
            XCTAssertTrue(car.waitForExistence(timeout: 10))
            car.tap()
            let preview = app.buttons["car.journey.compare"].firstMatch
            XCTAssertTrue(preview.waitForExistence(timeout: 6))
            let timeline = app.staticTexts["car.journey.timeline"].firstMatch
            XCTAssertTrue(timeline.exists)
            if orientation == .landscapeLeft && app.frame.width >= 850 {
                XCTAssertLessThan(preview.frame.maxX, timeline.frame.minX)
            }
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = "Journey-\(pose)"
            shot.lifetime = .keepAlways
            add(shot)
            let mode = app.segmentedControls["car.journey.scene"]
            XCTAssertTrue(mode.waitForExistence(timeout: 5))
            mode.buttons["Home"].tap()
            XCTAssertTrue(app.staticTexts["car.journey.window"].waitForExistence(timeout: 4))
            mode.buttons["Car"].tap()
            preview.tap()
            XCTAssertTrue(app.staticTexts["Earliest possible charge. Preview only."].waitForExistence(timeout: 4))
            preview.tap()
            XCTAssertTrue(app.staticTexts["Advice only. You control the charger."].waitForExistence(timeout: 4))
        }
    }

    @MainActor
    func testChargerReadings() throws {
        let app = XCUIApplication()
        let stamp = ISO8601DateFormatter().string(from: Date())
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchEnvironment["EMS_UI_CHARGER"] = """
        {"state":"charging","observed_at":"\(stamp)","power_w":5320,"session_wh":2137,
         "limit_ma":8000,"capacity_w":5520,
         "recent":[{"end":"\(stamp)","peblar_wh":16500,"homewizard_wh":16450}]}
        """
        defer { XCUIDevice.shared.orientation = .portrait }
        let poses = [("Portrait", []), ("Open", ["-UITestDivision", "-UITestFlat"]),
                     ("Book", ["-UITestDivision"]), ("Tabletop", ["-UITestDivision", "-UITestHorizontal"])]
        for (pose, flags) in poses {
            let orientation: UIDeviceOrientation = (pose == "Open" || pose == "Book") ? .landscapeLeft : .portrait
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            XCUIDevice.shared.orientation = orientation
            app.launch()
            XCUIDevice.shared.orientation = orientation
            let car = tabButton(app, "Car")
            XCTAssertTrue(car.waitForExistence(timeout: 10))
            car.tap()
            let panel = app.descendants(matching: .any)["car.charger"].firstMatch
            XCTAssertTrue(panel.waitForExistence(timeout: 6))
            XCTAssertTrue(panel.staticTexts["The car is charging"].exists)
            XCTAssertTrue(panel.staticTexts.containing(NSPredicate(format: "label CONTAINS '5.32 kW'")).firstMatch.waitForExistence(timeout: 5))
            if pose == "Tabletop" {
                XCTAssertGreaterThan(panel.frame.minY, app.descendants(matching: .any)["car.trip"].firstMatch.frame.minY)
            }
            if app.frame.width >= 850 && orientation == .landscapeLeft {
                XCTAssertLessThan(panel.frame.width, app.frame.width * 0.6)
            }
            if pose == "Portrait" {
                panel.descendants(matching: .any)["car.charger.details"].firstMatch.tap()
                XCTAssertTrue(panel.staticTexts["HomeWizard"].waitForExistence(timeout: 4))
            }
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = "Peblar-\(pose)"
            shot.lifetime = .keepAlways
            add(shot)
        }
    }

    @MainActor
    func testAdviceOffOpensNativeCarSettings() {
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL",
                               "-UITestAdviceOff"]
        app.launch()
        tabButton(app, "Auto").tap()
        let settings = app.buttons["car.advice.settings"].firstMatch
        XCTAssertTrue(settings.waitForExistence(timeout: 5))
        let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        image.name = "advies-uit"
        image.lifetime = .keepAlways
        add(image)
        settings.tap()
        let toggle = app.descendants(matching: .any)["installation.ev.advice_enabled"].firstMatch
        XCTAssertTrue(toggle.waitForExistence(timeout: 6))
    }

    @MainActor
    func testWeekReviewNarrowCover() {
        XCUIDevice.shared.orientation = .portrait
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL",
                               "-UITestDivision", "-UITestNarrowPane"]
        app.launch()
        let insights = tabButton(app, "Inzichten")
        XCTAssertTrue(insights.waitForExistence(timeout: 10))
        insights.tap()
        let review = app.buttons["week.review"].firstMatch
        XCTAssertTrue(review.waitForExistence(timeout: 6))
        review.tap()
        let day = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'week.day.'")).firstMatch
        XCTAssertTrue(day.waitForExistence(timeout: 6))
        day.tap()
        XCTAssertTrue(day.isSelected)
        let grid = app.descendants(matching: .any)["week.grid"].firstMatch
        XCTAssertTrue(grid.waitForExistence(timeout: 4))
        XCTAssertGreaterThan(grid.frame.minY, day.frame.maxY)
        let accuracy = app.descendants(matching: .any)["week.accuracy"].firstMatch
        for _ in 0..<4 where !accuracy.isHittable { app.swipeUp() }
        accuracy.tap()
        XCTAssertTrue(app.staticTexts["Verwacht → gemeten"].firstMatch.waitForExistence(timeout: 4))
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = "week.compact"
        shot.lifetime = .keepAlways
        add(shot)
        app.buttons["week.done"].firstMatch.tap()
    }

    @MainActor
    func testBillComparisonAcrossDivisions() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchEnvironment["EMS_UI_TIBBER_BILL"] = "1"
        let poses: [(UIDeviceOrientation, [String])] = [
            (.portrait, []), (.landscapeLeft, []),
            (.portrait, ["-UITestDivision", "-UITestFlat", "-UITestHorizontal"]),
            (.landscapeLeft, ["-UITestDivision", "-UITestFlat"]),
            (.landscapeLeft, ["-UITestDivision"]),
            (.portrait, ["-UITestDivision", "-UITestHorizontal"]),
            (.portrait, ["-UITestDivision", "-UITestNarrowPane"])
        ]
        for (pose, flags) in poses {
            XCUIDevice.shared.orientation = pose
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"] + flags
            app.launch()
            let insights = tabButton(app, "Insights")
            XCTAssertTrue(insights.waitForExistence(timeout: 10))
            insights.tap()
            let comparison = app.descendants(matching: .any)["insights.compare"].firstMatch
            guard comparison.waitForExistence(timeout: 6) else { return XCTFail("Missing comparison") }
            comparison.tap()
            XCTAssertTrue(app.staticTexts["Missing readings or prices"].firstMatch.exists ||
                app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Missing readings'")).firstMatch.waitForExistence(timeout: 3))
            app.terminate()
        }
    }

    @MainActor
    func testWeekReviewAcrossDivisions() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        for horizontal in [false, true] {
            XCUIDevice.shared.orientation = horizontal ? .portrait : .landscapeLeft
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US",
                                   "-UITestDivision", horizontal ? "-UITestHorizontal" : "-UITestOffset"]
            app.launch()
            let insights = tabButton(app, "Insights")
            XCTAssertTrue(insights.waitForExistence(timeout: 10))
            insights.tap()
            let review = app.buttons["week.review"].firstMatch
            XCTAssertTrue(review.waitForExistence(timeout: 6))
            review.tap()
            let layout = horizontal ? "week.tabletop" : "week.columns"
            XCTAssertTrue(app.descendants(matching: .any)[layout].firstMatch.waitForExistence(timeout: 6))
            let accuracy = app.descendants(matching: .any)["week.accuracy"].firstMatch
            XCTAssertTrue(accuracy.waitForExistence(timeout: 5))
            let day = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'week.day.'")).firstMatch
            XCTAssertTrue(day.waitForExistence(timeout: 5))
            day.tap()
            XCTAssertTrue(day.isSelected)
            let breakdown = app.descendants(matching: .any)["week.grid"].firstMatch
            XCTAssertTrue(breakdown.waitForExistence(timeout: 4))
            if horizontal {
                XCTAssertLessThan(day.frame.maxY, breakdown.frame.minY)
            } else {
                XCTAssertLessThan(day.frame.maxX, breakdown.frame.minX)
            }
            for _ in 0..<4 where !accuracy.isHittable { day.swipeUp() }
            accuracy.tap()
            let measured = app.staticTexts["Forecast → measured"].firstMatch
            XCTAssertTrue(measured.waitForExistence(timeout: 4))
            if !measured.isHittable { accuracy.swipeUp() }
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = layout
            shot.lifetime = .keepAlways
            add(shot)
            app.buttons["week.done"].firstMatch.tap()
            app.terminate()
        }
    }

    @MainActor
    func testTabletopKeepsViewsAndControlsAcrossTheFold() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US",
                               "-UITestDivision", "-UITestHorizontal"]
        XCUIDevice.shared.orientation = .portrait
        app.launch()
        func element(_ id: String) -> XCUIElement {
            app.descendants(matching: .any)[id].firstMatch
        }
        let solar = app.buttons["energy.solar"]
        XCTAssertTrue(solar.waitForExistence(timeout: 8))
        XCTAssertTrue(element("dashboard.duo.tabletop").exists)
        let time = element("energy.time")
        XCTAssertTrue(time.exists)
        XCTAssertGreaterThan(app.buttons["myDay.measured"].frame.minY, time.frame.maxY)
        for name in ["solar", "grid", "battery", "home", "car"] {
            let pin = app.buttons["energy." + name]
            XCTAssertTrue(pin.isHittable, "The upper pane should show " + name + " without scrolling.")
            XCTAssertLessThan(pin.frame.maxY + 24, app.buttons["energy.play"].frame.minY)
        }
        XCTAssertEqual(app.buttons.matching(identifier: "energy.play").count, 1)
        solar.tap()
        let detail = element("energy.detail")
        XCTAssertTrue(detail.waitForExistence(timeout: 3))
        XCTAssertGreaterThan(detail.frame.minY, time.frame.maxY)
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = "Tabletop"
        shot.lifetime = .keepAlways
        add(shot)

        tabButton(app, "Insights").tap()
        XCTAssertTrue(element("insights.duo.tabletop").waitForExistence(timeout: 5))
        XCTAssertTrue(element("insights.bill.paid").exists)
        tabButton(app, "Car").tap()
        XCTAssertTrue(element("car.trip").waitForExistence(timeout: 5))
        XCTAssertGreaterThan(element("car.tab.content").frame.minY, element("car.trip").frame.minY + 24)
        tabButton(app, "My day").tap()
        let chart = element("batteryDay.chart")
        let decision = app.buttons["batteryDay.event.0"]
        XCTAssertTrue(chart.waitForExistence(timeout: 6))
        XCTAssertTrue(decision.waitForExistence(timeout: 5))
        XCTAssertLessThan(chart.frame.minY, decision.frame.minY)
        let dayShot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        dayShot.name = "DayTabletop"
        dayShot.lifetime = .keepAlways
        add(dayShot)
        app.buttons["personal.activity"].tap()
        let first = element("activity.entry.first")
        XCTAssertTrue(first.waitForExistence(timeout: 5))
        first.tap()
        let event = element("activity.detail")
        XCTAssertTrue(event.waitForExistence(timeout: 4))
        XCTAssertLessThan(event.frame.minY, first.frame.minY)
        tabButton(app, "Assistant").tap()
        XCTAssertTrue(element("chat.guidance").waitForExistence(timeout: 4))
        XCTAssertGreaterThan(element("chat.question.field").frame.minY, element("chat.guidance").frame.minY)
    }

    @MainActor
    func testAppleGoalsAcrossPostures() throws {
        defer { XCUIDevice.shared.orientation = .portrait }
        for mode in ["", "-UITestOffset", "-UITestHorizontal", "-UITestNarrowPane", "-UITestFlat"] {
            let app = XCUIApplication()
            app.launchEnvironment["EMS_UI_DEMO"] = "1"
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
            if !mode.isEmpty { app.launchArguments += ["-UITestDivision", mode] }
            XCUIDevice.shared.orientation = mode == "-UITestOffset" || mode == "-UITestFlat" ? .landscapeLeft : .portrait
            app.launch()
            XCTAssertTrue(app.buttons["energy.solar"].waitForExistence(timeout: 12))
            for (tab, subject) in [("Car", "car"), ("My day", "home")] {
                tabButton(app, tab).tap()
                let open = app.buttons["goal.open." + subject].firstMatch
                guard open.waitForExistence(timeout: 6) else { return XCTFail("Missing " + subject + mode) }
                open.tap()
                let close = app.buttons["goal.close"].firstMatch
                guard close.waitForExistence(timeout: 5) else { return XCTFail("Not opened " + mode) }
                XCTAssertTrue(app.descendants(matching: .any)["goal.verdict"].firstMatch.waitForExistence(timeout: 5))
                XCTAssertFalse(app.buttons["Follow on Lock Screen"].exists)
                close.tap()
                XCTAssertTrue(close.waitForNonExistence(timeout: 5))
            }
            app.terminate()
        }
    }

    // Launch directly into columns. Rotating after the first render can hide a
    // stack overflow because Swift has already resolved some of the view types.
    @MainActor
    func testDuoDashboardColdLaunch() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        for sharedCard in [true, false] {
            let order = sharedCard ? "decisions,summary,advice,savings" : "summary,decisions,advice,savings"
            app.launchArguments = ["-UITestingReset", "-UITestDivision", "-ems.dashboard.myDay.v1", order,
                                   sharedCard ? "-UITestFlat" : "-UITestOffset"]
            app.launch()
            XCTAssertTrue(app.buttons["energy.solar"].waitForExistence(timeout: 12))
            guard app.frame.width >= 800 else { throw XCTSkip("Requires a wide landscape phone.") }
            let elements = app.descendants(matching: .any)
            XCTAssertTrue(elements["dashboard.duo.columns"].firstMatch.waitForExistence(timeout: 5))
            XCTAssertEqual(elements["dashboard.duo.housePlan"].firstMatch.exists, sharedCard)
            XCTAssertTrue(app.buttons["dashboard.system"].exists)
            XCTAssertTrue(app.buttons["dashboard.plan"].exists)
            app.terminate()
        }
    }

    @MainActor
    func testOpenDuoHouseAndDayShareOneCard() throws {
        guard #available(iOS 27.1, *) else { throw XCTSkip("Requires division support.") }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(nl)", "-AppleLocale", "nl_NL",
                               "-UITestDivision", "-UITestFlat"]
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        app.launch()
        let solar = app.buttons["energy.solar"]
        XCTAssertTrue(solar.waitForExistence(timeout: 10))
        let card = app.descendants(matching: .any)["dashboard.duo.housePlan"].firstMatch
        guard app.frame.width >= 800 else { throw XCTSkip("Requires a wide landscape phone.") }
        XCTAssertTrue(card.waitForExistence(timeout: 5))
        let plan = card.buttons["myDay.now"]
        XCTAssertTrue(plan.exists)
        let chart = card.descendants(matching: .any)["energy.time"].firstMatch
        XCTAssertTrue(chart.exists)
        XCTAssertLessThanOrEqual(chart.frame.maxY, plan.frame.minY)
        XCTAssertLessThan(solar.frame.maxX, chart.frame.minX)
        XCTAssertLessThan(solar.frame.maxX, plan.frame.minX)
        XCTAssertTrue(card.buttons["personal.openDay"].exists)
        XCTAssertEqual(app.buttons.matching(identifier: "myDay.customize").count, 1)
        do {
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = "Duo-Vandaag"
            shot.lifetime = .keepAlways
            add(shot)
        }
        let more = card.buttons["myDay.more"]
        XCTAssertEqual(more.label, "Waarom?")
        XCTAssertFalse(card.descendants(matching: .any)["energy.compare"].firstMatch.exists)
        more.tap()
        XCTAssertTrue(card.descendants(matching: .any)["energy.compare"].firstMatch.waitForExistence(timeout: 3))
        XCTAssertEqual(more.label, "Minder tonen")
        more.tap()
        let next = card.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'myDay.plan.'")).firstMatch
        XCTAssertTrue(next.exists)
        XCTAssertFalse(app.buttons["myDay.house"].exists)
        // On a rotated phone the row starts below the tab bar. Avoid
        // measuring the scroll that XCTest performs to reach an offscreen tap.
        for _ in 0..<4 where !next.isHittable || next.frame.midY > app.frame.height * 0.78 {
            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.72, dy: 0.65))
            start.press(forDuration: 0.1, thenDragTo: start.withOffset(CGVector(dx: 0, dy: -100)),
                        withVelocity: .slow, thenHoldForDuration: 0.25)
        }
        XCTAssertTrue(next.isHittable)
        let before = next.frame.midY
        next.tap()
        XCTAssertTrue(app.buttons["energy.now"].waitForExistence(timeout: 4))
        XCTAssertEqual(next.frame.midY, before, accuracy: 2)
        XCTAssertTrue(next.isSelected)
        XCTAssertTrue(app.buttons["energy.home"].isHittable)
        do {
            let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            shot.name = "Duo-Plan"
            shot.lifetime = .keepAlways
            add(shot)
        }
    }

    @MainActor
    func testWideFlatHorizontalDivisionUsesPortraitDashboard() throws {
        guard #available(iOS 27.1, *),
              ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] != "iPhone19,4" else {
            throw XCTSkip("Use the wide simulator to inject a flat horizontal division.")
        }
        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US",
                               "-UITestDivision", "-UITestHorizontal", "-UITestFlat"]
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        app.launch()
        XCTAssertTrue(app.buttons["energy.solar"].waitForExistence(timeout: 8))
        guard app.frame.width >= 800 else { throw XCTSkip("Requires a wide viewport.") }
        XCTAssertTrue(app.descendants(matching: .any)["dashboard.duo.portrait"].firstMatch.exists)
        let advice = app.buttons["dashboard.washTip"]
        let car = app.buttons["dashboard.car"]
        XCTAssertTrue(advice.exists && car.exists)
        let measured = app.buttons["myDay.measured"]
        XCTAssertGreaterThan(measured.frame.minY, app.buttons["energy.home"].frame.maxY)
        XCTAssertLessThan(measured.frame.maxY, advice.frame.minY)
        XCTAssertGreaterThan(advice.frame.minY, app.buttons["energy.home"].frame.maxY)
        XCTAssertLessThan(advice.frame.maxX, car.frame.minX)
        XCTAssertEqual(advice.frame.minY, car.frame.minY, accuracy: 3)

        let home = app.buttons["myDay.house"]
        let now = app.buttons["myDay.now"]
        let future = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'myDay.plan.'")).firstMatch
        XCTAssertTrue(home.exists && future.exists)
        for _ in 0..<8 where !future.isHittable || future.frame.midY > app.frame.height * 0.77 {
            let from = app.coordinate(withNormalizedOffset: CGVector(dx: 0.37, dy: 0.74))
            from.press(forDuration: 0.1, thenDragTo: from.withOffset(CGVector(dx: 0, dy: -116)),
                       withVelocity: .slow, thenHoldForDuration: 0.25)
        }
        XCTAssertTrue(future.isHittable && now.isHittable)
        let anchor = future.frame.midY
        future.tap()
        XCTAssertTrue(home.label.contains("Forecast"), home.label)
        XCTAssertEqual(future.frame.midY, anchor, accuracy: 2)
        XCTAssertTrue(home.isHittable || app.buttons["myDay.revealHouse"].exists)
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = "Portrait-Plan-Forecast"
        shot.lifetime = .keepAlways
        add(shot)
        now.tap()
        XCTAssertTrue(home.label.contains("Now"))
        XCTAssertEqual(future.frame.midY, anchor, accuracy: 2)
        XCTAssertFalse(app.buttons["energy.now"].exists)
    }

    @MainActor
    func testFlatAndFoldedDashboardGeometry() throws {
        guard #available(iOS 27.1, *),
              ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] != "iPhone19,4" else {
            throw XCTSkip("Use a wide landscape simulator to inject the offset division.")
        }

        let app = XCUIApplication()
        app.launchEnvironment["EMS_UI_DEMO"] = "1"
        XCUIDevice.shared.orientation = .landscapeLeft
        defer { XCUIDevice.shared.orientation = .portrait }
        for flat in [true, false] {
            app.launchArguments = ["-UITestingReset", "-AppleLanguages", "(en)", "-AppleLocale", "en_US",
                                   "-UITestingScreenshots", "-UITestDivision", "-UITestOffset"] + (flat ? ["-UITestFlat"] : [])
            app.launch()
            XCTAssertTrue(app.buttons["energy.solar"].waitForExistence(timeout: 8))
            guard app.frame.width >= 940 else { throw XCTSkip("Requires a wide landscape phone.") }
            let columns = app.descendants(matching: .any)["dashboard.duo.columns"].firstMatch
            XCTAssertTrue(columns.waitForExistence(timeout: 5))
            XCTAssertTrue(app.descendants(matching: .any)["dashboard.duo.housePlan"].firstMatch.exists)
            XCTAssertTrue(app.buttons["myDay.more"].exists)
            let left = app.buttons["dashboard.system"].frame
            let right = app.buttons["dashboard.savings"].frame
            let advice = app.buttons["dashboard.washTip"].frame
            let car = app.buttons["dashboard.car"]
            let plan = app.buttons["dashboard.plan"]
            XCTAssertTrue(car.exists && plan.exists)
            XCTAssertLessThan(advice.midY, right.midY)
            XCTAssertLessThan(right.midY, car.frame.midY)
            XCTAssertLessThan(car.frame.midY, plan.frame.midY)
            XCTAssertEqual(right.minX - left.maxX, flat ? 16 : 56, accuracy: 2)
            if flat {
                XCTAssertEqual(left.width, right.width, accuracy: 2)
                XCTAssertTrue(car.label.contains("Next departure"))
            } else {
                XCTAssertGreaterThan(left.width, right.width)
            }
            let measured = app.buttons["myDay.measured"]
            XCTAssertTrue(measured.isHittable)
            XCTAssertGreaterThan(measured.frame.minX, app.buttons["energy.grid"].frame.maxX)
            XCTAssertEqual(app.buttons.matching(identifier: "myDay.measured").count, 1)
            measured.tap()
            XCTAssertTrue(app.buttons["energy.now"].waitForExistence(timeout: 4))
            XCTAssertTrue(app.staticTexts["energy.timestamp"].label.contains("Recorded"))
            let capture = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            capture.name = flat ? "Flat" : "Folded"
            capture.lifetime = .keepAlways
            add(capture)
            app.terminate()
        }
    }
    #endif
}
