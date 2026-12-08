import SwiftUI

@MainActor
@Observable
final class NotificationRouter {
    var selectedTab: AppTab = .dashboard
    private(set) var navigationRevision = 0

    var hasOpenedNotification: Bool { navigationRevision > 0 }

    func openNotification(key: String) {
        switch key {
        case "ev_plug_in", "charge_blocked_by_cap":
            selectedTab = .car
        case "store_unhealthy", "backup_failed", "price_opportunity", "push_test":
            selectedTab = .dashboard
        case let key where key.hasPrefix("battery_") || key.hasPrefix("p1_") || key.hasPrefix("watchdog_"):
            selectedTab = .dashboard
        default:
            return
        }
        // A notification opens the tab root, including when its settings or a detail is open.
        navigationRevision += 1
    }

    func resetAfterDisconnect() {
        guard hasOpenedNotification else { return }
        selectedTab = .dashboard
        navigationRevision = 0
    }
}
