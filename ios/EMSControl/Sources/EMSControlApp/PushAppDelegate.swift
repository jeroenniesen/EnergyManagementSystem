import EMSControlCore
import UIKit
import UserNotifications

@MainActor
final class PushAppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    let pushRegistration = PushRegistration()
    let notificationRouter = NotificationRouter()

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        let open = UNNotificationAction(identifier: "EMS_OPEN", title: goalText("Bekijk doel", "View goal"),
                                        options: [.foreground, .authenticationRequired])
        let later = UNNotificationAction(identifier: "EMS_LATER", title: goalText("Over 10 minuten", "In 10 minutes"),
                                         options: [.foreground, .authenticationRequired])
        center.setNotificationCategories([
            UNNotificationCategory(identifier: "EMS_GOAL", actions: [open], intentIdentifiers: []),
            UNNotificationCategory(identifier: "EMS_CABLE", actions: [open, later], intentIdentifiers: [])
        ])
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        pushRegistration.receiveDeviceToken(deviceToken)
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: any Error) {
        pushRegistration.deviceRegistrationFailed()
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        if let value = notification.request.content.userInfo["test_id"] as? String,
           let id = UUID(uuidString: value) {
            await pushRegistration.receiveTest(id: id)
        }
        return [.banner, .sound]
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
    ) async {
        let info = response.notification.request.content.userInfo
        let action = response.actionIdentifier
        guard [UNNotificationDefaultActionIdentifier, "EMS_OPEN", "EMS_LATER"].contains(action),
              let key = info["key"] as? String else { return }
        if ["ev_plug_in", "charge_goal_risk", "charge_goal_reached"].contains(key),
           let ref = info["goal_ref"] as? String {
            let config = AppGroupConfigStore()
            guard let scope = config.goalScope, !config.isDemoModeActive else { return }
            let ticket = key == "ev_plug_in" && action == "EMS_LATER" ? info["reminder"] as? String : nil
            await notificationRouter.openGoal(GoalRequest(subject: key == "ev_plug_in" ? .car : .home,
                                                           reference: ref, reminder: ticket, scope: scope))
            return
        }
        if let value = response.notification.request.content.userInfo["test_id"] as? String,
           let id = UUID(uuidString: value) {
            await pushRegistration.receiveTest(id: id)
        }
        await notificationRouter.openNotification(key: key, body: response.notification.request.content.body)
    }
}
