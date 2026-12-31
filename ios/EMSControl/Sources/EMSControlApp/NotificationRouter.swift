import SwiftUI
import EMSControlCore

enum DashboardDestination: Equatable {
    case home
    case washTip
    case priceHour(String?)
    case incident(String)
}

@MainActor
@Observable
final class NotificationRouter {
    var selectedTab: AppTab = .dashboard {
        didSet {
            if selectedTab != .chat { assistantDay = nil }
            if selectedTab != .day { returnWeekDay = nil }
        }
    }
    private(set) var returnWeekDay: String?
    private(set) var assistantDay: FinanceDay?
    private(set) var navigationRevision = 0
    private(set) var dashboardDestination: DashboardDestination?
    private(set) var washNotificationText: String?

    var goalRequest: GoalRequest?

    func openGoal(_ request: GoalRequest) {
        dashboardDestination = nil
        washNotificationText = nil
        goalRequest = request
        selectedTab = request.subject == .car ? .car : .day
        navigationRevision += 1
    }

    var hasOpenedNotification: Bool { navigationRevision > 0 }

    func openNotification(key: String, body: String? = nil) {
        goalRequest = nil
        dashboardDestination = nil
        washNotificationText = key == "appliance_tip" ? body : nil
        switch key {
        case "ev_departure_risk", "ev_plug_in", "ev_tibber_link", "charge_blocked_by_cap":
            selectedTab = .car
        case "appliance_tip":
            selectedTab = .dashboard
            dashboardDestination = .washTip
        case "ev_charging_expensive":
            // The car charging in a dear hour: Insights shows the expensive moments.
            selectedTab = .insights
        case "charge_goal_risk", "charge_goal_reached", "weekly_digest":
            selectedTab = .day
        case "negative_hour":
            selectedTab = .dashboard
            dashboardDestination = .priceHour(body)
        case "price_opportunity", "push_test":
            selectedTab = .dashboard
        case let key where key == "store_unhealthy" || key == "backup_failed"
            || key.hasPrefix("battery_") || key.hasPrefix("p1_") || key.hasPrefix("watchdog_"):
            selectedTab = .dashboard
            dashboardDestination = .incident(IncidentIdentity.family(key) ?? key)
        default:
            return
        }
        // Bumped on every tap, so a repeat tap on the same tab is still seen.
        navigationRevision += 1
    }

    func openAssistant(day: FinanceDay) {
        assistantDay = day
        dashboardDestination = nil
        washNotificationText = nil
        selectedTab = .chat
        navigationRevision += 1
    }

    func openDay() {
        returnWeekDay = assistantDay?.day
        dashboardDestination = nil
        washNotificationText = nil
        selectedTab = .day
        navigationRevision += 1
    }

    func openHome() {
        goalRequest = nil
        dashboardDestination = .home
        washNotificationText = nil
        selectedTab = .dashboard
        navigationRevision += 1
    }

    func resetAfterDisconnect() {
        goalRequest = nil
        guard hasOpenedNotification else { return }
        selectedTab = .dashboard
        navigationRevision = 0
        dashboardDestination = nil
        washNotificationText = nil
    }
}
