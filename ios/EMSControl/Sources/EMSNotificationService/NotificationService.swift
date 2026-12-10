import EMSControlCore
import UserNotifications

final class NotificationService: UNNotificationServiceExtension {
    private struct Delivery {
        let fallback: UNNotificationContent
        let handler: (UNNotificationContent) -> Void
    }

    private let lock = NSLock()
    private var pending: Delivery?

    override func didReceive(
        _ request: UNNotificationRequest,
        withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void
    ) {
        lock.withLock {
            pending = Delivery(fallback: request.content, handler: contentHandler)
        }
        guard let envelope = request.content.userInfo["ems"] as? [String: Any],
              let content = request.content.mutableCopy() as? UNMutableNotificationContent,
              let notification = RelayPushNotification.decrypt(envelope) else {
            finish()
            return
        }
        content.title = notification.title
        content.body = notification.body
        // The app routes a tap by the notification key, as for a direct APNs push.
        content.userInfo["key"] = notification.key
        finish(with: content)
    }

    override func serviceExtensionTimeWillExpire() {
        finish()
    }

    private func finish(with content: UNNotificationContent? = nil) {
        let delivery = lock.withLock {
            let delivery = pending
            pending = nil
            return delivery
        }
        if let delivery { delivery.handler(content ?? delivery.fallback) }
    }
}
