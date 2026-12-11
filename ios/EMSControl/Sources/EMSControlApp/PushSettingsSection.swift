import EMSControlCore
import SwiftUI

struct PushSettingsSection: View {
    @Environment(PushRegistration.self) private var registration
    @Environment(DashboardStore.self) private var dashboardStore
    @State private var relayTest: RelayPushTestOutcome?
    @State private var isSendingRelayTest = false
    let hasLANLogin: Bool
    let isPaired: Bool

    private var isAvailable: Bool { hasLANLogin || isPaired }

    var body: some View {
        Section {
            Toggle("push.title", isOn: Binding(
                get: { isAvailable && registration.isEnabled },
                set: { enabled in Task { await registration.setEnabled(enabled) } }
            ))
            .disabled(!isAvailable || registration.isChangingPreference || registration.isSendingTest)

            if registration.isEnabled
                && ((hasLANLogin && registration.preferencesSupported)
                    || (isPaired && registration.relayRegistration != nil)) {
                Group {
                    Toggle("Action alerts", isOn: Binding(
                        get: { registration.alertsEnabled },
                        set: { alerts in Task { await registration.updateCategories(alerts: alerts, tips: registration.tipsEnabled) } }
                    ))
                    Toggle("Tips and weekly updates", isOn: Binding(
                        get: { registration.tipsEnabled },
                        set: { tips in Task { await registration.updateCategories(alerts: registration.alertsEnabled, tips: tips) } }
                    ))
                }
                .disabled(registration.isChangingPreference || registration.isRegistering)
            }

            if hasLANLogin {
                Button("push.sendTest") {
                    Task { await registration.sendTest() }
                }
                .disabled(!registration.isEnabled || registration.apnsConfigured == false
                    || registration.isRegistering || registration.isChangingPreference || registration.isSendingTest)
            }
            if isPaired && registration.isEnabled {
                Button("push.sendRelayTest") {
                    Task {
                        isSendingRelayTest = true
                        relayTest = await dashboardStore.sendRelayPushTest()
                        isSendingRelayTest = false
                    }
                }
                .disabled(isSendingRelayTest || registration.relayRegistration == nil)
            }
        } header: {
            Text("Notifications")
        } footer: {
            if isAvailable {
                if let permission = registration.permission {
                    Text(permission == .denied || permission == .notDetermined
                         ? "iOS notification permission is off"
                         : "iOS notifications are allowed")
                }
                if hasLANLogin {
                    if let configured = registration.apnsConfigured {
                        Text(configured ? "push.configured" : "push.unconfigured")
                    }
                    if let message = registration.statusMessage { Text(message) }
                    if registration.isRegistering { Text("push.registering") }
                    if let message = registration.testMessage { Text(message) }
                    if let date = registration.testReceivedAt {
                        Text("Test received on this iPhone at \(date.formatted(date: .omitted, time: .shortened))")
                    }
                }
                if isPaired && !hasLANLogin && registration.isEnabled {
                    Text("push.choicesAtHome")
                }
                if let relayTest { Text(LocalizedStringKey(relayTest.messageKey)) }
                if let message = registration.registrationMessage { Text(message) }
            }
        }
        .task(id: registration.session) {
            if hasLANLogin { await registration.refreshStatus() }
        }
    }
}
