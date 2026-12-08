import SwiftUI

struct PushSettingsSection: View {
    @Environment(PushRegistration.self) private var registration
    let isAvailable: Bool

    var body: some View {
        Section {
            Toggle("push.title", isOn: Binding(
                get: { isAvailable && registration.isEnabled },
                set: { enabled in Task { await registration.setEnabled(enabled) } }
            ))
            .disabled(!isAvailable || registration.isChangingPreference || registration.isSendingTest)

            if isAvailable {
                Button("push.sendTest") {
                    Task { await registration.sendTest() }
                }
                .disabled(!registration.isEnabled || registration.apnsConfigured == false
                    || registration.isRegistering || registration.isChangingPreference || registration.isSendingTest)
            }
        } footer: {
            if isAvailable {
                if let configured = registration.apnsConfigured {
                    Text(configured ? "push.configured" : "push.unconfigured")
                }
                if let message = registration.statusMessage { Text(message) }
                if registration.isRegistering { Text("push.registering") }
                if let message = registration.registrationMessage { Text(message) }
                if let message = registration.testMessage { Text(message) }
            }
        }
        .task(id: registration.session) {
            if isAvailable { await registration.refreshStatus() }
        }
    }
}
