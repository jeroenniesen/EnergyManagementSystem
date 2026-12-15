import SwiftUI
import EMSControlCore

extension InstallationPage {
    var title: LocalizedStringKey {
        switch self {
        case .battery: "Battery"
        case .meters: "Energy meters"
        case .solar: "Solar & location"
        case .notifications: "Notifications"
        }
    }

    var symbol: String {
        switch self {
        case .battery: "battery.75percent"
        case .meters: "gauge.with.dots.needle.67percent"
        case .solar: "sun.max"
        case .notifications: "bell"
        }
    }
}

private extension InstallationField {
    var title: LocalizedStringKey {
        switch self {
        case .capacity: "Usable capacity"
        case .minimum: "Minimum reserve"
        case .night: "Night reserve"
        case .peak: "Array size"
        case .tilt: "Panel tilt"
        case .azimuth: "Panel azimuth"
        }
    }
}

/// One session across all four destinations, including a change of fold or text size.
@MainActor @Observable
final class InstallationSession {
    var data: InstallationSettings?
    var failed = false
    var checkingHome = false
    var saving = false
    var expanded: Set<InstallationPage> = []
    var messages: [InstallationPage: LocalizedStringKey] = [:]
    private(set) var revision: Int?

    var dirty: Bool { InstallationPage.allCases.contains { data?.dirty($0) == true } }

    func load(_ store: DashboardStore) async {
        let current = store.connectionRevision
        revision = current
        failed = false
        saving = false
        messages = [:]
        data = nil
        if store.demoSessionActive { data = .demo; return }
        checkingHome = false
        guard let client = store.installationReadClient else {
            if store.client?.isAway == true { await checkHome(store) }
            return
        }
        do {
            let response = try await client.fetchInstallation()
            guard !Task.isCancelled, store.connectionRevision == current else { return }
            data = response
        } catch {
            if case APIClientError.httpStatus(401) = error, store.isRemotelyPaired,
               !Task.isCancelled, store.connectionRevision == current {
                // Refresh falls back to the paired phone if the user's LAN session expired.
                await store.refresh()
            }
            if !Task.isCancelled && store.connectionRevision == current { failed = true }
        }
    }

    func checkHome(_ store: DashboardStore) async {
        guard !checkingHome else { return }
        checkingHome = true
        defer { checkingHome = false }
        // A successful route change restarts the settings task via connectionRevision.
        await store.recheckHomeConnection()
    }

    func save(_ page: InstallationPage, store: DashboardStore) async {
        let current = store.connectionRevision
        let winter = store.snapshot?.strategy?.active == "winter"
        guard !saving, revision == current, let draft = data,
              let changes = draft.changes(for: page, winter: winter), !changes.isEmpty else { return }
        if store.demoSessionActive {
            data?.accept(changes, for: page)
            messages[page] = "Saved for this demo only."
            return
        }
        guard let client = store.lanClient else { return }
        saving = true
        defer { if revision == current { saving = false } }
        do {
            let response = try await client.saveInstallation(draft, page: page, winter: winter)
            guard current == store.connectionRevision, revision == current else { return }
            data?.accept(response, for: page)
            messages[page] = "Settings saved."
        } catch {
            guard current == store.connectionRevision, revision == current else { return }
            switch error {
            case APIClientError.httpStatus(403): messages[page] = "You do not have permission to change these settings."
            case APIClientError.httpStatus(422): messages[page] = "Check your values and try again."
            default: messages[page] = "Could not save your settings. Try again."
            }
        }
    }
}

struct InstallationView: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dynamicTypeSize) private var size
    @FocusState private var focused: InstallationField?
    let page: InstallationPage
    let session: InstallationSession
    let split: Bool
    private var theme: EMSTheme { scheme == .dark ? .dark : .light }
    private var winter: Bool { store.snapshot?.strategy?.active == "winter" }

    var body: some View {
        List {
            if split {
                Label(page.title, systemImage: page.symbol)
                    .font(.title2.bold()).listRowBackground(Color.clear)
            }
            if page == .notifications {
                PushSettingsSection(hasLANLogin: !store.demoSessionActive && store.lanClient != nil,
                                    isPaired: !store.demoSessionActive && store.isRemotelyPaired)
                    .listRowBackground(themeColor(theme.panel))
            } else if !store.demoSessionActive && store.installationReadClient == nil {
                Section {
                    if session.checkingHome {
                        ProgressView("Checking home connection…")
                    } else {
                        Label("No local connection to EMS", systemImage: "house")
                        Text("Check that your phone and EMS are on the same network and that EMS has local network access in iOS Settings.")
                            .font(.subheadline).foregroundStyle(.secondary)
                        Button("Try again") { Task { await session.checkHome(store) } }
                    }
                }.listRowBackground(themeColor(theme.panel))
            } else if session.revision == store.connectionRevision, let model = session.data {
                connections(model)
                if !page.primary.isEmpty { controls(model) }
            } else if session.failed {
                Section {
                    Text("Could not load your settings.")
                    Button("Try again") { Task { await session.load(store) } }
                }.listRowBackground(themeColor(theme.panel))
            } else {
                ProgressView("Loading settings…").listRowBackground(Color.clear)
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(themeColor(theme.background))
        .tint(themeColor(theme.accent))
        .scrollDismissesKeyboard(.interactively)
        .toolbar {
            if focused != nil {
                ToolbarItemGroup(placement: .keyboard) {
                    Spacer()
                    Button("Done") { focused = nil }
                }
            }
        }
    }

    private func connections(_ model: InstallationSettings) -> some View {
        Section {
            switch page {
            case .battery:
                reading("Main tower", model.addresses["battery.indevolt_ip"], "battery.100percent")
                ForEach(Array(model.extraTowers.enumerated()), id: \.offset) { index, ip in
                    reading("Tower \(index + 2)", ip, "battery.100percent")
                }
                reading("API port", model.addresses["battery.indevolt_port"], "network")
            case .meters:
                reading("Grid meter (P1)", model.addresses["meters.p1_ip"], "powerplug")
                reading("Solar meter", model.addresses["meters.solar_ip"], "sun.max")
                reading("EV meter", model.addresses["meters.car_ip"], "car")
            case .solar:
                reading("Latitude", coordinate(model.latitude), "mappin")
                reading("Longitude", coordinate(model.longitude), "location")
                let display = ["forecast_solar": "Forecast.Solar", "solcast": "Solcast", "mock": "Demo"]
                reading("Forecast provider", model.provider.map { display[$0] ?? $0 }, "cloud.sun")
            case .notifications: EmptyView()
            }
            if model.access == .admin, let client = store.lanClient, let destination = webLink(client.baseURL, fragment: "setup") {
                Link(destination: destination) { Label("Open Setup in EMS", systemImage: "arrow.up.right.square") }
            } else if let client = store.installationReadClient, client.usesDeviceAuthentication,
                      let destination = webLink(client.baseURL, fragment: "manage/settings/" + (page == .solar ? "site" : page.rawValue)) {
                Link(destination: destination) { Label("Open settings in browser", systemImage: "safari") }
            }
        } header: {
            switch page {
            case .battery: Text("Indevolt")
            case .meters: Text("HomeWizard")
            case .solar: Text("Home location")
            case .notifications: EmptyView()
            }
        } footer: {
            VStack(alignment: .leading, spacing: 6) {
                if page == .solar {
                    Text("EMS uses this location for sunrise, sunset and Forecast.Solar when Solcast is unavailable.")
                    if model.matchesDefaultLocation {
                        Text("These coordinates match the EMS defaults. Check your location in Setup.")
                    }
                }
                if store.demoSessionActive {
                    Text("Example data. Changes last until you close Settings.")
                } else if store.installationReadClient?.usesDeviceAuthentication == true {
                    Text("This paired phone can view settings. To make changes, sign in to EMS in your browser.")
                } else if model.access == .readOnly {
                    Text("Read only")
                }
            }
        }
        .listRowBackground(themeColor(theme.panel))
    }

    private func webLink(_ url: URL, fragment: String) -> URL? {
        guard var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        parts.user = nil
        parts.password = nil
        parts.query = nil
        parts.fragment = fragment
        return parts.url
    }

    private func coordinate(_ value: Double?) -> String? {
        value.map { $0.formatted(.number.precision(.fractionLength(0...8))) + "°" }
    }

    private func reading(_ name: LocalizedStringKey, _ value: String?, _ symbol: String) -> some View {
        LabeledContent {
            if let value {
                if value.isEmpty { Text("Not configured") }
                else { Text(verbatim: value).monospacedDigit().textSelection(.enabled).foregroundStyle(.primary) }
            } else { Text("Unavailable") }
        } label: { Label(name, systemImage: symbol) }
    }

    @ViewBuilder private func controls(_ model: InstallationSettings) -> some View {
        let changes = model.changes(for: page, winter: winter)
        Section {
            ForEach(page.primary, id: \.self) { field in editor(field, model) }
        } header: {
            if page == .battery { Text("Capacity and reserve") } else { Text("Solar panels") }
        } footer: {
            if page == .battery {
                Text("EMS keeps the minimum reserve in the battery to prevent deep discharge.")
            }
        }
        .listRowBackground(themeColor(theme.panel))

        Section {
            DisclosureGroup(isExpanded: Binding(
                get: { session.expanded.contains(page) },
                set: { open in
                    if open { session.expanded.insert(page) } else { session.expanded.remove(page) }
                }
            )) {
                ForEach(page.advanced, id: \.self) { field in editor(field, model) }
                if page == .battery && winter {
                    Text("Night reserve is inactive during winter.").font(.footnote).foregroundStyle(.secondary)
                } else if page == .solar {
                    Text("Panel azimuth is 0° for south, −90° for east and 90° for west.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            } label: { Text("Advanced") }
            .accessibilityIdentifier("installation.advanced")
        }
        .listRowBackground(themeColor(theme.panel))

        if model.dirty(page) || session.messages[page] != nil {
            Section {
                if model.dirty(page) {
                    Button("Save changes") {
                        focused = nil
                        Task { await session.save(page, store: store) }
                    }
                    .disabled(changes == nil || session.saving)
                    .accessibilityIdentifier("installation.save")
                    Button("Discard changes", role: .destructive) {
                        focused = nil
                        session.data?.discard(page)
                        session.messages[page] = nil
                    }
                    .disabled(session.saving)
                    .accessibilityIdentifier("installation.discard")
                }
            } footer: {
                if changes == nil { Text("Check your values and try again.") }
                if let message = session.messages[page] { Text(message).accessibilityIdentifier("installation.message") }
            }
            .listRowBackground(themeColor(theme.panel))
        }
    }

    @ViewBuilder private func editor(_ field: InstallationField, _ model: InstallationSettings) -> some View {
        if let value = model.numbers[field] {
            let editable = model.canEdit(field, winter: winter)
            let input = Binding<String>(
                get: { session.data?.edits[field] ?? value.formatted(.number.grouping(.never).precision(.fractionLength(0...8))) },
                set: { text in
                    session.messages[page] = nil
                    session.data?.edit(field, text: text, winter: winter)
                }
            )
            let layout = size.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout())
            layout {
                Text(field.title)
                HStack(spacing: 5) {
                    if editable {
                        TextField(field.title, text: input)
                            .keyboardType(field == .azimuth ? .numbersAndPunctuation : .decimalPad)
                            .focused($focused, equals: field)
                            .disabled(session.saving)
                            .multilineTextAlignment(size.isAccessibilitySize ? .leading : .trailing)
                            .foregroundStyle(themeColor(theme.accent))
                            .accessibilityIdentifier("installation." + field.rawValue)
                    } else {
                        if !size.isAccessibilitySize { Spacer() }
                        Text(value, format: .number)
                    }
                    Text(verbatim: field.unit).foregroundStyle(.secondary)
                }
                .monospacedDigit()
            }
            if let typed = model.edits[field], field.parse(typed) == nil {
                Text("Allowed range: \(field.limits.lowerBound.formatted())–\(field.limits.upperBound.formatted()) \(field.unit)")
                    .foregroundStyle(themeColor(theme.error)).font(.footnote)
            }
        } else {
            LabeledContent { Text("Unavailable") } label: { Text(field.title) }
        }
    }
}
