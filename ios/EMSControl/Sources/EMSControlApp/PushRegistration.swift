import EMSControlCore
import Foundation
import Observation
import UIKit
import UserNotifications

@MainActor
@Observable
final class PushRegistration {
    struct Session: Equatable {
        let client: APIClient?

        static func == (lhs: Session, rhs: Session) -> Bool {
            lhs.client?.baseURL == rhs.client?.baseURL && lhs.client?.token == rhs.client?.token
        }
    }

    private static let enabledKey = "push.enabled"
    private static let tokenKey = "push.deviceToken"
    private var currentToken: String?
    var reminderToken: String? {
        isEnabled ? currentToken ?? defaults.string(forKey: Self.tokenKey) : nil
    }
    private let defaults = UserDefaults.standard
    private let notificationCenter = UNUserNotificationCenter.current()
    private var deviceWrite: Task<Void, Never>?
    private var sessionGeneration = 0
    private var hasRelayPairing = false
    private var awaitingDeviceToken = false
    private(set) var relayRegistration: RelayPushRegistration?

    private(set) var session = Session(client: nil)
    private(set) var isEnabled = UserDefaults.standard.bool(forKey: enabledKey)
    private(set) var isChangingPreference = false
    private(set) var isRegistering = false
    private(set) var isSendingTest = false
    private(set) var apnsConfigured: Bool?
    private(set) var preferencesSupported = false
    private(set) var alertsEnabled = UserDefaults.standard.object(forKey: "push.alerts") as? Bool ?? true
    private(set) var tipsEnabled = UserDefaults.standard.object(forKey: "push.tips") as? Bool ?? false
    // Homeowner review gap 4: car advice and the weekly overview follow the tips choice until
    // set; quiet hours ("HH:mm") hold non-urgent pushes until they end.
    private(set) var categoriesSupported = false
    /// The Mini once said it knows the car / weekly categories (labels away from home).
    private(set) var categoriesKnown = UserDefaults.standard.bool(forKey: "push.categoriesKnown")
    private var pendingExtra: PushExtraChoices?
    private var isSavingExtra = false
    private(set) var extraChoices = PushExtraChoices(
        car: UserDefaults.standard.object(forKey: "push.car") as? Bool
            ?? (UserDefaults.standard.object(forKey: "push.tips") as? Bool ?? false),
        weekly: UserDefaults.standard.object(forKey: "push.weekly") as? Bool
            ?? (UserDefaults.standard.object(forKey: "push.tips") as? Bool ?? false),
        quietStart: UserDefaults.standard.string(forKey: "push.quietStart"),
        quietEnd: UserDefaults.standard.string(forKey: "push.quietEnd")
    )
    private(set) var permission: UNAuthorizationStatus?
    private(set) var testReceivedAt: Date?
    private var testID: UUID?
    private(set) var statusMessage: LocalizedStringResource?
    private(set) var registrationMessage: LocalizedStringResource?
    private(set) var testMessage: LocalizedStringResource?

    func updateRelayPairing(_ paired: Bool) {
        guard hasRelayPairing != paired else { return }
        hasRelayPairing = paired
        guard paired, isEnabled, relayRegistration == nil else { return }
        Task {
            let settings = await notificationCenter.notificationSettings()
            guard hasRelayPairing, isEnabled, !isChangingPreference, relayRegistration == nil else { return }
            if settings.authorizationStatus == .authorized
                || settings.authorizationStatus == .provisional
                || settings.authorizationStatus == .ephemeral {
                registerWithAPNs()
            }
        }
    }

    func updateSession(_ session: Session) {
        guard self.session != session else { return }
        self.session = session
        sessionGeneration += 1
        apnsConfigured = nil
        preferencesSupported = false
        categoriesSupported = false
        permission = nil
        testID = nil
        testReceivedAt = nil
        statusMessage = nil
        registrationMessage = nil
        testMessage = nil
        isRegistering = false

        guard session.client != nil, isEnabled else { return }
        let generation = sessionGeneration
        Task {
            let settings = await notificationCenter.notificationSettings()
            guard generation == sessionGeneration, isEnabled, !isChangingPreference else { return }
            if settings.authorizationStatus == .authorized
                || settings.authorizationStatus == .provisional
                || settings.authorizationStatus == .ephemeral {
                requestDeviceToken()
            } else {
                registrationMessage = "push.permissionDenied"
            }
        }
    }

    func setEnabled(_ enabled: Bool) async {
        let client = session.client
        guard client != nil || hasRelayPairing, enabled != isEnabled, !isChangingPreference else { return }
        isChangingPreference = true
        defer { isChangingPreference = false }
        let generation = sessionGeneration
        registrationMessage = nil
        testMessage = nil

        if enabled {
            do {
                let granted = try await notificationCenter.requestAuthorization(options: [.alert, .sound])
                guard generation == sessionGeneration else { return }
                guard granted else {
                    registrationMessage = "push.permissionDenied"
                    return
                }
                permission = (await notificationCenter.notificationSettings()).authorizationStatus
                guard generation == sessionGeneration else { return }
                savePreference(true)
                isChangingPreference = false
                if client != nil {
                    requestDeviceToken()
                } else {
                    registerWithAPNs()
                }
            } catch {
                if generation == sessionGeneration {
                    registrationMessage = "push.permissionFailed"
                }
            }
        } else {
            // Wait for any POST already in flight so it cannot recreate the registration.
            await deviceWrite?.value
            do {
                if let client, let token = defaults.string(forKey: Self.tokenKey) {
                    _ = try await client.unregisterPushDevice(token: token)
                }
                savePreference(false)
                isRegistering = false
            } catch {
                if generation == sessionGeneration {
                    isRegistering = false
                    registrationMessage = "push.disableFailed"
                }
            }
        }
    }

    func receiveDeviceToken(_ data: Data) {
        awaitingDeviceToken = false
        let token = APNSDeviceToken.hexString(from: data)
        currentToken = token
        let topic = Bundle.main.bundleIdentifier
        let environment = APNSEnvironment(infoDictionary: Bundle.main.infoDictionary ?? [:])
        if let topic, let environment {
            relayRegistration = RelayPushRegistration(token: token, environment: environment, topic: topic,
                                                      alerts: alertsEnabled, tips: tipsEnabled)
        }
        guard let client = session.client, isEnabled, !isChangingPreference else { return }
        // A rotated APNs token: drop the old registration so EMS doesn't keep pushing to it.
        let previousToken = defaults.string(forKey: Self.tokenKey)
        defaults.set(token, forKey: Self.tokenKey)
        guard let topic, let env = environment else {
            isRegistering = false
            registrationMessage = "push.environmentInvalid"
            return
        }
        let generation = sessionGeneration
        let previousWrite = deviceWrite
        deviceWrite = Task {
            await previousWrite?.value
            guard generation == sessionGeneration, isEnabled else { return }
            defer {
                if generation == sessionGeneration {
                    isRegistering = false
                }
            }
            if let previousToken, previousToken != token {
                _ = try? await client.unregisterPushDevice(token: previousToken)
            }
            do {
                let result = try await client.registerPushDevice(token: token, env: env.rawValue, topic: topic,
                                                                 alerts: alertsEnabled, tips: tipsEnabled,
                                                                 extra: extraChoices)
                guard generation == sessionGeneration else { return }
                apnsConfigured = result.apnsConfigured
                statusMessage = nil
                registrationMessage = result.registered ? nil : "push.registrationFailed"
            } catch {
                guard generation == sessionGeneration else { return }
                switch error as? APIClientError {
                case .httpStatus(409): registrationMessage = "push.deviceLimit"
                case .httpStatus(422): registrationMessage = "push.deviceRejected"
                default: registrationMessage = "push.registrationFailed"
                }
            }
        }
    }

    func deviceRegistrationFailed() {
        awaitingDeviceToken = false
        guard session.client != nil, isEnabled, !isChangingPreference else { return }
        isRegistering = false
        registrationMessage = "push.deviceRegistrationFailed"
    }

    func refreshStatus() async {
        guard let client = session.client else { return }
        let generation = sessionGeneration
        do {
            let settings = await notificationCenter.notificationSettings()
            guard generation == sessionGeneration else { return }
            permission = settings.authorizationStatus
            let status = try await client.pushStatus()
            guard generation == sessionGeneration, !Task.isCancelled else { return }
            apnsConfigured = status.apnsConfigured
            preferencesSupported = status.preferencesSupported == true
            categoriesSupported = status.categoriesSupported == true && status.quietHoursSupported == true
            if categoriesSupported != categoriesKnown {
                categoriesKnown = categoriesSupported
                defaults.set(categoriesSupported, forKey: "push.categoriesKnown")
            }
            statusMessage = nil
        } catch {
            guard generation == sessionGeneration, !Task.isCancelled else { return }
            statusMessage = "push.statusFailed"
        }
    }

    func sendTest() async {
        guard let client = session.client, isEnabled, !isSendingTest else { return }
        isSendingTest = true
        defer { isSendingTest = false }
        testMessage = nil
        testReceivedAt = nil
        let sentID = UUID()
        testID = sentID
        let generation = sessionGeneration
        do {
            let result = try await client.sendTestPush(testID: sentID)
            guard generation == sessionGeneration else { return }
            if result.sent == 0 {
                testMessage = "push.testFailed"
            } else if result.failed > 0 || result.removed > 0 {
                testMessage = "push.testPartial"
            } else {
                testMessage = "push.testSent"
            }
        } catch {
            guard generation == sessionGeneration else { return }
            switch error as? APIClientError {
            case .httpStatus(409):
                testMessage = "push.testUnavailable"
                await refreshStatus()
            case .httpStatus(429):
                testMessage = "push.testRateLimited"
            default:
                testMessage = "push.testFailed"
            }
        }
    }

    func receiveTest(id: UUID) {
        guard id == testID else { return }
        testReceivedAt = Date()
    }

    func updateCategories(alerts: Bool, tips: Bool) async {
        // A paired phone (#502): the choice travels with its relay registration, which the app
        // sends again (at home) because the registration changed.
        if isEnabled, !isChangingPreference, let relay = relayRegistration {
            relayRegistration = relay.with(alerts: alerts, tips: tips)
            alertsEnabled = alerts
            tipsEnabled = tips
            defaults.set(alerts, forKey: "push.alerts")
            defaults.set(tips, forKey: "push.tips")
        }
        await save(alerts: alerts, tips: tips, extra: extraChoices)
    }

    /// Shown at once; sent after the picker settles, newest value only (a time wheel fires on
    /// every step). A failed save puts the last saved choices back.
    func updateExtraChoices(_ extra: PushExtraChoices) async {
        guard categoriesSupported else { return }
        extraChoices = extra
        pendingExtra = extra
        guard !isSavingExtra else { return }
        isSavingExtra = true
        defer { isSavingExtra = false }
        while pendingExtra != nil {
            try? await Task.sleep(for: .milliseconds(600))
            guard let next = pendingExtra else { break }
            pendingExtra = nil
            while isChangingPreference { try? await Task.sleep(for: .milliseconds(100)) }
            let saved = await save(alerts: alertsEnabled, tips: tipsEnabled, extra: next)
            if !saved && pendingExtra == nil {
                extraChoices = savedExtraChoices()
            }
        }
    }

    private func savedExtraChoices() -> PushExtraChoices {
        PushExtraChoices(
            car: defaults.object(forKey: "push.car") as? Bool ?? tipsEnabled,
            weekly: defaults.object(forKey: "push.weekly") as? Bool ?? tipsEnabled,
            quietStart: defaults.string(forKey: "push.quietStart"),
            quietEnd: defaults.string(forKey: "push.quietEnd")
        )
    }

    @discardableResult
    private func save(alerts: Bool, tips: Bool, extra: PushExtraChoices) async -> Bool {
        guard let client = session.client, preferencesSupported, isEnabled, !isChangingPreference,
              let token = defaults.string(forKey: Self.tokenKey),
              let topic = Bundle.main.bundleIdentifier,
              let environment = APNSEnvironment(infoDictionary: Bundle.main.infoDictionary ?? [:])
        else { return false }
        isChangingPreference = true
        defer { isChangingPreference = false }
        let generation = sessionGeneration
        await deviceWrite?.value
        guard generation == sessionGeneration, !Task.isCancelled else { return false }
        do {
            let result = try await client.registerPushDevice(
                token: token, env: environment.rawValue, topic: topic, alerts: alerts, tips: tips,
                extra: extra
            )
            guard generation == sessionGeneration, result.registered else { return false }
            alertsEnabled = alerts
            tipsEnabled = tips
            if pendingExtra == nil { extraChoices = extra }
            defaults.set(alerts, forKey: "push.alerts")
            defaults.set(tips, forKey: "push.tips")
            defaults.set(extra.car, forKey: "push.car")
            defaults.set(extra.weekly, forKey: "push.weekly")
            defaults.set(extra.quietStart, forKey: "push.quietStart")
            defaults.set(extra.quietEnd, forKey: "push.quietEnd")
            registrationMessage = nil
            return true
        } catch {
            if generation == sessionGeneration { registrationMessage = "push.registrationFailed" }
            return false
        }
    }

    func disconnect() {
        let client = session.client
        updateSession(Session(client: nil))
        guard isEnabled, let client, let token = defaults.string(forKey: Self.tokenKey) else { return }
        let previousWrite = deviceWrite
        deviceWrite = Task {
            await previousWrite?.value
            _ = try? await client.unregisterPushDevice(token: token)
        }
    }

    private func requestDeviceToken() {
        isRegistering = true
        registrationMessage = nil
        registerWithAPNs()
    }

    private func registerWithAPNs() {
        guard !awaitingDeviceToken else { return }
        awaitingDeviceToken = true
        UIApplication.shared.registerForRemoteNotifications()
    }

    private func savePreference(_ enabled: Bool) {
        isEnabled = enabled
        defaults.set(enabled, forKey: Self.enabledKey)
    }
}
