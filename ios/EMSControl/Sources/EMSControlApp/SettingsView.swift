import SwiftUI
import UIKit
import EMSControlCore

/// App Settings: privacy/support links + forget server / sign out (#257).
struct SettingsView: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(PushRegistration.self) private var pushRegistration
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dismiss) private var dismiss
    @State private var confirmForget = false
    @State private var showsPairingScanner = false
    @State private var scannerUnavailable = false

    /// When false (connection screen), hide the sign-out action — there is nothing to forget.
    var showsSignOut: Bool = true

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    private var isDemo: Bool {
        dashboardStore.demoSessionActive
    }

    var body: some View {
        NavigationStack {
            // A single native list keeps edits (including unsaved vacation dates)
            // alive when the available side of the fold changes.
            DuoViewport(supportsColumns: false) { _ in
                settingsList
            }
            .background(themeColor(theme.background))
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close", systemImage: "xmark") { dismiss() }.labelStyle(.iconOnly)
                }
            }
            .sheet(isPresented: $showsPairingScanner) {
                PairingScannerSheet { raw in
                    scannerUnavailable = raw == nil
                    if let raw { _ = dashboardStore.prepareRemotePairing(raw) }
                }
            }
            .confirmationDialog(
                isDemo ? LocalizedStringKey("Leave demo?") : "Forget this server?",
                isPresented: $confirmForget,
                titleVisibility: .visible
            ) {
                Button(isDemo ? LocalizedStringKey("Leave Demo") : "Forget Server / Sign Out", role: .destructive) {
                    if !isDemo { pushRegistration.disconnect() }
                    dashboardStore.forgetServer()
                    dismiss()
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text(
                    isDemo
                        ? LocalizedStringKey("You can reconnect or open the demo again from the connection screen.")
                        : "This device will forget the server address and tokens. Your EMS server is not deleted."
                )
            }
        }
    }

    private var settingsList: some View {
        List {
            Section {
                HStack(alignment: .top, spacing: 14) {
                    Image(systemName: isDemo ? "play.rectangle" : "house.fill")
                        .font(.title2)
                        .foregroundStyle(themeColor(theme.accent))
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 5) {
                        Text(dashboardStore.snapshot?.serverName ?? String(localized: "Installation"))
                            .font(.headline)
                        connectionStatus.font(.subheadline)
                            .foregroundStyle(themeColor(theme.muted))
                    }
                }
                .padding(.vertical, 6)
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("settings.installation")
                if let host = dashboardStore.client?.baseURL.host {
                    LabeledContent("Connected server", value: host)
                }
                if let route = dashboardStore.connectionRoute {
                    LabeledContent("Connection") { Text(LocalizedStringKey(route.messageKey)) }
                }
            }
            .listRowBackground(themeColor(theme.secondaryPanel))

            Section("Remote access") {
                LabeledContent {
                    Text(dashboardStore.isRemotelyPaired ? LocalizedStringKey("Paired") : "Unpaired")
                } label: {
                    Label("Pairing", systemImage: "link")
                }
                if dashboardStore.isChangingRemotePairing {
                    ProgressView("Updating remote access…")
                }
                Group {
                    Button {
                        Task {
                            dashboardStore.clearRemotePairingError()
                            showsPairingScanner = await PairingCodeScanner.isAvailable()
                            scannerUnavailable = !showsPairingScanner
                        }
                    } label: {
                        Label("Scan pairing code", systemImage: "qrcode.viewfinder")
                    }
                    if dashboardStore.isRemotelyPaired {
                        Button("Unpair", role: .destructive) {
                            Task { await dashboardStore.unpairRemote() }
                        }
                    }
                }
                .disabled(dashboardStore.isChangingRemotePairing)
                if scannerUnavailable {
                    Text("Pairing code scanner unavailable")
                        .font(.footnote)
                }
                if let error = dashboardStore.remotePairingError {
                    Text(LocalizedStringKey(error.messageKey))
                        .font(.footnote)
                        .foregroundStyle(themeColor(theme.error))
                }
            }
            .listRowBackground(themeColor(theme.panel))

            PushSettingsSection(hasLANLogin: !isDemo && dashboardStore.lanClient != nil,
                                isPaired: !isDemo && dashboardStore.isRemotelyPaired)
                .listRowBackground(themeColor(theme.panel))

            if !isDemo, let lanClient = dashboardStore.lanClient {
                VacationSection(client: lanClient)
                    .listRowBackground(themeColor(theme.panel))
            }

            Section("Appearance") {
                Link(destination: URL(string: UIApplication.openSettingsURLString)!) {
                    Label("App language and iOS settings", systemImage: "globe")
                }
            }
            .listRowBackground(themeColor(theme.panel))

            Section {
                Link(destination: AppLinks.privacyPolicyURL()) {
                    Label("Privacy Policy", systemImage: "hand.raised")
                }
                Link(destination: AppLinks.supportURL()) {
                    Label("Support", systemImage: "questionmark.circle")
                }
            } header: {
                Text("Support")
            } footer: {
                Text("Opens in your browser.")
            }
            .listRowBackground(themeColor(theme.panel))

            if showsSignOut, dashboardStore.snapshot != nil || dashboardStore.client != nil {
                Section {
                    Button(role: .destructive) {
                        confirmForget = true
                    } label: {
                        Label(
                            isDemo ? LocalizedStringKey("Leave Demo") : "Forget Server / Sign Out",
                            systemImage: "rectangle.portrait.and.arrow.right"
                        )
                    }
                    .accessibilityIdentifier(isDemo ? "settings.leaveDemo" : "settings.forgetServer")
                    .disabled(dashboardStore.isChangingRemotePairing || (!isDemo && pushRegistration.isChangingPreference))
                } header: {
                    Text("Session")
                } footer: {
                    Text(
                        isDemo
                            ? LocalizedStringKey("Returns to the connection screen.")
                            : "Removes the saved server address, tokens, and shared widget data from this device."
                    )
                }
                .listRowBackground(themeColor(theme.panel))
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .tint(themeColor(theme.accent))
    }

    @ViewBuilder private var connectionStatus: some View {
        if isDemo {
            Text("Demo data")
        } else if dashboardStore.failureState.showUnreachableBanner {
            Text("The app cannot reach EMS")
        } else if dashboardStore.client != nil {
            Text("Server connected")
        } else {
            Text("Connect to your EMS")
        }
    }
}

/// Homeowner review gap 3: vacation mode. EMS plans for the always-on load only while you are away
/// and, by default, gives no charging advice for the car (it never controls the car). Saved with
/// the LAN login, like the Car tab's settings.
private struct VacationSection: View {
    let client: APIClient
    @State private var enabled = false
    @State private var start = Calendar.current.startOfDay(for: Date())
    @State private var end = Calendar.current.date(byAdding: .day, value: 7, to: Date()) ?? Date()
    @State private var pauseCar = true
    @State private var loaded = false
    @State private var saving = false
    @State private var message: LocalizedStringKey?

    var body: some View {
        Section {
            Toggle("away.toggle", isOn: $enabled)
            if enabled {
                DatePicker("away.from", selection: $start, displayedComponents: .date)
                DatePicker("away.until", selection: $end, in: start..., displayedComponents: .date)
                Toggle("away.pauseCar", isOn: $pauseCar)
            }
            Button("away.save") { Task { await save() } }
                .disabled(!loaded || saving)
        } header: {
            Text("away.title")
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text("away.hint")
                if let message { Text(message) }
            }
        }
        .task { await load() }
    }

    private static let dayFormat: DateFormatter = {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()

    private func load() async {
        guard let values = try? await client.fetchSettings() else { return }
        if let s = values["away.start"]?.string.flatMap(Self.dayFormat.date(from:)),
           let e = values["away.end"]?.string.flatMap(Self.dayFormat.date(from:)) {
            start = s
            end = e
            enabled = e >= Calendar.current.startOfDay(for: Date())
        }
        if case let .bool(pause)? = values["away.pause_car_advice"] { pauseCar = pause }
        loaded = true
    }

    private func save() async {
        saving = true
        defer { saving = false }
        let changes: [String: JSONValue] = enabled
            ? ["away.start": .string(Self.dayFormat.string(from: start)),
               "away.end": .string(Self.dayFormat.string(from: max(start, end))),
               "away.pause_car_advice": .bool(pauseCar)]
            : ["away.start": .string(""), "away.end": .string("")]
        do {
            try await client.postSettings(changes)
            message = "away.saved"
        } catch APIClientError.httpStatus(422) {
            message = "away.invalid"
        } catch {
            message = "away.failed"
        }
    }
}
