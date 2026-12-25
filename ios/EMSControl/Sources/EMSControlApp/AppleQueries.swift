import AppIntents
import UIKit
import EMSControlCore
import WatchConnectivity

// No session material goes to watchOS or Shortcuts. Re-read with the phone's
// current route, including the paired read-only path when away.
@MainActor
enum AppleQueries {
    static func readings(_ subjects: [GoalSubject]) async -> [GoalReading] {
        let config = AppGroupConfigStore()
        guard !config.isDemoModeActive, let scope = config.goalScope else { return [] }
        guard let client = try? await GoalAccess.client() else { return [] }
        var result: [GoalReading] = []
        for subject in subjects {
            do {
                if let value = try await client.goalReading(subject) { result.append(value) }
            } catch { return [] }
        }
        guard config.goalScope == scope, !config.isDemoModeActive else { return [] }
        return result
    }

    static func answer(_ subject: GoalSubject) async -> String {
        let nl = Locale.current.language.languageCode?.identifier == "nl"
        guard let r = await readings([subject]).first else {
            return nl ? "Open EMS om de verbinding en het doel te controleren." : "Open EMS to check your connection and goal."
        }
        return r.summary(.now, nl: nl)
    }
}

struct ReadCarGoal: AppIntent {
    static let title: LocalizedStringResource = "Check departure goal"
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresLocalDeviceAuthentication
    func perform() async throws -> some IntentResult & ProvidesDialog {
        let answer = await AppleQueries.answer(.car)
        return .result(dialog: "\(answer)")
    }
}

struct ReadHomeGoal: AppIntent {
    static let title: LocalizedStringResource = "Check home battery"
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresLocalDeviceAuthentication
    func perform() async throws -> some IntentResult & ProvidesDialog {
        let answer = await AppleQueries.answer(.home)
        return .result(dialog: "\(answer)")
    }
}

struct EMSShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: ReadCarGoal(), phrases: ["Check departure with \(.applicationName)"],
                    shortTitle: "Departure goal", systemImageName: "car")
        AppShortcut(intent: ReadHomeGoal(), phrases: ["Check home battery with \(.applicationName)"],
                    shortTitle: "Home battery", systemImageName: "house")
    }
}

final class WatchBridge: NSObject, WCSessionDelegate, Sendable {
    static let shared = WatchBridge()
    func activate() {
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
    }
    func session(_ session: WCSession, activationDidCompleteWith state: WCSessionActivationState, error: Error?) {}
    func sessionDidBecomeInactive(_ session: WCSession) {}
    func sessionDidDeactivate(_ session: WCSession) { session.activate() }

    func session(_ session: WCSession, didReceiveMessageData message: Data,
                 replyHandler: @escaping (Data) -> Void) {
        guard message == Data([1]) else { replyHandler(Data()); return }
        let reply = WatchReply(send: replyHandler)
        Task { @MainActor in
            guard UIApplication.shared.isProtectedDataAvailable else { reply.send(Data()); return }
            let readings = await AppleQueries.readings([.car, .home])
            guard UIApplication.shared.isProtectedDataAvailable else { reply.send(Data()); return }
            reply.send((try? JSONEncoder().encode(readings)) ?? Data())
        }
    }

    // WCSession provides an escaping one-shot reply on its delegate queue.
    private struct WatchReply: @unchecked Sendable { let send: (Data) -> Void }
}
