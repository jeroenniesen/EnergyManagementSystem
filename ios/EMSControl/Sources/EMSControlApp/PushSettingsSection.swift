import SwiftUI
import EMSControlCore

struct PushSettingsSection: View {
    @Environment(PushRegistration.self) private var registration
    @Environment(DashboardStore.self) private var dashboardStore
    @State private var relayTest: RelayPushTestOutcome?
    @State private var isSendingRelayTest = false
    let hasPushClient: Bool
    let isPaired: Bool

    private var isAvailable: Bool { hasPushClient || isPaired }

    var body: some View {
        Section {
            Toggle(isOn: Binding(
                get: { isAvailable && registration.isEnabled },
                set: { enabled in Task { await registration.setEnabled(enabled) } }
            )) {
                Label("push.title", systemImage: "bell.badge")
            }
            .disabled(!isAvailable || registration.isChangingPreference || registration.isSendingTest)

            if registration.isEnabled
                && ((hasPushClient && registration.preferencesSupported)
                    || (isPaired && registration.relayRegistration != nil)) {
                Group {
                    Toggle("Action alerts", isOn: Binding(
                        get: { registration.alertsEnabled },
                        set: { alerts in Task { await registration.updateCategories(alerts: alerts, tips: registration.tipsEnabled) } }
                    ))
                    Toggle(LocalizedStringKey(registration.categoriesKnown
                                              ? "push.tipsOnly" : "Tips and weekly updates"),
                           isOn: Binding(
                        get: { registration.tipsEnabled },
                        set: { tips in Task { await registration.updateCategories(alerts: registration.alertsEnabled, tips: tips) } }
                    ))
                }
                .disabled(registration.isChangingPreference || registration.isRegistering)
                if hasPushClient && registration.categoriesSupported {
                    // Not disabled while a save runs: the time wheels must keep turning.
                    extraChoices.disabled(registration.isRegistering)
                }
            }

            DisclosureGroup("Preview notification") {
                Label("Tomorrow’s battery plan is ready.", systemImage: "bell.badge")
                    .font(.subheadline)
            }
            if hasPushClient {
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
                if hasPushClient {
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
                if isPaired && !hasPushClient && registration.isEnabled {
                    Text("push.choicesAtHome")
                }
                if let relayTest { Text(LocalizedStringKey(relayTest.messageKey)) }
                if let message = registration.registrationMessage { Text(message) }
            }
        }
        .task(id: registration.session) {
            if hasPushClient { await registration.refreshStatus() }
        }
    }

    @ViewBuilder private var extraChoices: some View {
        let extra = registration.extraChoices
        Toggle("push.car", isOn: Binding(
            get: { extra.car },
            set: { value in var e = extra; e.car = value; save(e) }
        ))
        Toggle("push.weekly", isOn: Binding(
            get: { extra.weekly },
            set: { value in var e = extra; e.weekly = value; save(e) }
        ))
        Toggle("push.quietHours", isOn: Binding(
            get: { extra.quietStart != nil && extra.quietEnd != nil },
            set: { on in
                var e = extra
                e.quietStart = on ? "22:00" : nil
                e.quietEnd = on ? "07:00" : nil
                save(e)
            }
        ))
        if let start = extra.quietStart, let end = extra.quietEnd {
            DatePicker("push.quietFrom", selection: Binding(
                get: { Self.date(start) },
                set: { value in var e = extra; e.quietStart = Self.hhmm(value); save(e) }
            ), displayedComponents: .hourAndMinute)
            DatePicker("push.quietUntil", selection: Binding(
                get: { Self.date(end) },
                set: { value in var e = extra; e.quietEnd = Self.hhmm(value); save(e) }
            ), displayedComponents: .hourAndMinute)
            Text("push.quietHint")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }

    private func save(_ extra: PushExtraChoices) {
        Task { await registration.updateExtraChoices(extra) }
    }

    private static func date(_ hhmm: String) -> Date {
        let parts = hhmm.split(separator: ":").compactMap { Int($0) }
        var components = Calendar.current.dateComponents([.year, .month, .day], from: Date())
        components.hour = parts.first ?? 0
        components.minute = parts.count > 1 ? parts[1] : 0
        return Calendar.current.date(from: components) ?? Date()
    }

    private static func hhmm(_ date: Date) -> String {
        let c = Calendar.current.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
    }
}
