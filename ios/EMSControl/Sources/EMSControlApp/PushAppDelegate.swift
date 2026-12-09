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
        UNUserNotificationCenter.current().delegate = self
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
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier,
              let key = response.notification.request.content.userInfo["key"] as? String else { return }
        if let value = response.notification.request.content.userInfo["test_id"] as? String,
           let id = UUID(uuidString: value) {
            await pushRegistration.receiveTest(id: id)
        }
        await notificationRouter.openNotification(key: key, body: response.notification.request.content.body)
    }
}
