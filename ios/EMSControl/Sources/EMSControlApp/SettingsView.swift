import SwiftUI
import UIKit
import EMSControlCore

/// The installation and device settings share one native navigation stack.
struct SettingsView: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(PushRegistration.self) private var pushRegistration
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.dismiss) private var dismiss
    @State private var showSoftware = false
    @State private var confirmForget = false
    @State private var showsPairingScanner = false
    @State private var scannerUnavailable = false
    @State private var session = InstallationSession()
    private enum Area: String, CaseIterable {
        case home, battery, car, contract, notifications, away, personal, admin
        var page: InstallationPage? {
            switch self {
            case .battery: .battery
            case .car: .car
            case .contract: .contract
            case .notifications: .notifications
            default: nil
            }
        }
        var title: String {
            switch self {
            case .home: goalText("Mijn huis","My home")
            case .battery: goalText("Thuisaccu","Home battery")
            case .car: goalText("Auto en laden","Car and charging")
            case .contract: goalText("Energiecontract","Energy contract")
            case .notifications: goalText("Meldingen","Notifications")
            case .away: goalText("Vakantie","Away")
            case .personal: goalText("Persoonlijk","Personal")
            case .admin: goalText("Beheer","Management")
            }
        }
        var symbol: String {
            switch self {
            case .home: "house"
            case .away: "suitcase"
            case .personal: "person.crop.circle"
            case .admin: "lock"
            default: page?.symbol ?? "gear"
            }
        }
        var keywords: String {
            switch self {
            case .home: "p1 homewizard 16a 16 a laadgroep laadpaal hoofdzekering grid meters charger peblar joulo zon solar panelen load balancing toevoegen"
            case .car: "tesla tibber slim laden smart charging accustand advies vertrek soc"
            case .battery: "elke nacht vol strategie reserve winter indevolt battery charge"
            case .notifications: "push relay stil test alerts"
            case .contract: "tibber leverancier stroomprijs prices gas tariffs"
            case .personal: "taal language privacy support uitloggen kleur illustraties"
            case .admin: "koppelen pairing qr status diagnose connection systeem logboek toegang software update herstel recovery"
            case .away: "weg vakantie holiday"
            }
        }
        init(_ page: InstallationPage) {
            switch page {
            case .battery: self = .battery
            case .car: self = .car
            case .contract: self = .contract
            case .notifications: self = .notifications
            case .overview, .diagnostics: self = .admin
            default: self = .home
            }
        }
    }

    @State private var selected: InstallationPage?
    @State private var area: Area?
    @State private var search = ""
    @State private var pending: Area?
    @State private var discardToNavigate = false
    @State private var vacation = VacationDraft()

    @State private var confirmDiscard = false
    @State private var showHouse = false

    /// When false (connection screen), hide the sign-out action — there is nothing to forget.
    var showsSignOut: Bool = true
    private let deviceOnly: Bool

    init(showsSignOut: Bool = true, initialPage: InstallationPage? = nil, openHouse: Bool = false) {
        _showHouse = State(initialValue: openHouse)
        self.showsSignOut = showsSignOut
        deviceOnly = !showsSignOut && initialPage == nil && !openHouse
        _selected = State(initialValue: initialPage)
        _area = State(initialValue: initialPage.map(Area.init))
    }

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    private var isDemo: Bool {
        dashboardStore.demoSessionActive
    }

    var body: some View {
        NavigationStack {
            DuoViewport(supportsColumns: !deviceOnly, supportsTabletop: !deviceOnly) { layout in
                if deviceOnly {
                    deviceSettings
                } else if let columns = layout.columns {
                    columns.arrange { directory(split: true) } trailing: { detail(split: true) }
                } else if let table = layout.table {
                    table.arrange { directory(split: true) } lower: { detail(split: true) }
                } else if case .portrait = layout {
                    HStack(spacing: 0) {
                        directory(split: true).frame(maxWidth: 290)
                        detail(split: true)
                    }
                } else if area != nil {
                    detail(split: false)
                } else {
                    directory(split: false)
                }
            }
            .background(themeColor(theme.background))
            .fullScreenCover(isPresented: $showSoftware) {
                SoftwareView()
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close", systemImage: "xmark") {
                        if session.dirty || vacation.dirty { confirmDiscard = true } else { dismiss() }
                    }.labelStyle(.iconOnly).disabled(session.saving || vacation.saving)
                }
            }
            .confirmationDialog("Discard unsaved changes?", isPresented: $confirmDiscard, titleVisibility: .visible) {
                Button("Discard changes", role: .destructive) { dismiss() }
                Button("Cancel", role: .cancel) {}
            }
            .confirmationDialog("Discard unsaved changes?", isPresented: $discardToNavigate, titleVisibility: .visible) {
                Button("Discard changes", role: .destructive) {
                    for page in InstallationPage.allCases where session.data?.dirty(page) == true {
                        session.data?.discard(page)
                        session.messages[page] = nil
                    }
                    vacation = VacationDraft()
                    switchArea(pending)
                }
                Button("Cancel", role: .cancel) {}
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
        .fullScreenCover(isPresented: $showHouse, onDismiss: {
            if session.data?.dirty(.battery) == true { switchArea(.battery) }
        }) {
            HouseView(session: session)
        }
        .interactiveDismissDisabled(session.dirty || session.saving || vacation.dirty || vacation.saving)
        .task(id: dashboardStore.connectionRevision) {
            // A cover or rotation can restart this task for the very same connection.
            if session.revision == dashboardStore.connectionRevision, session.data != nil { return }
            vacation = VacationDraft()
            if !deviceOnly { await session.load(dashboardStore) }
        }
    }

    private func installationRow(_ page: InstallationPage, split: Bool) -> some View {
        let current = split && selected == page
        return Button {
            selected = page
        } label: {
            HStack {
                Label {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(page.title).foregroundStyle(current ? themeColor(theme.accent) : .primary)
                        if !split, let data = session.data {
                            subtitle(page, data).font(.caption).foregroundStyle(themeColor(theme.muted))
                        }
                    }
                } icon: {
                    Image(systemName: page.symbol).foregroundStyle(themeColor(theme.accent))
                }
                Spacer()
                if session.data?.dirty(page) == true {
                    Image(systemName: "pencil").accessibilityLabel("Unsaved changes")
                }
                if !split {
                    Image(systemName: "chevron.right").font(.footnote.weight(.semibold))
                        .foregroundStyle(.secondary).accessibilityHidden(true)
                }
            }
            .contentShape(Rectangle())
        }
        .accessibilityIdentifier("settings." + page.rawValue)
        .accessibilityAddTraits(current ? .isSelected : [])
        .listRowBackground(current ? themeColor(theme.accent).opacity(0.13) : themeColor(theme.panel))
    }

    @ViewBuilder private func subtitle(_ page: InstallationPage, _ data: InstallationSettings) -> some View {
        switch page {
        case .overview:
            if let report = session.report {
                let devices = report.devices(data, status: session.readings)
                let current = devices.filter { $0.state == "fresh" }.count
                Text("Current readings: \(current) of \(devices.count)")
            }
        case .battery:
            if let reserve = data.value(.minimum) { Text("Minimum reserve: \(reserve.formatted())%") }
        case .meters:
            if let amps = data.numbers[.circuit] {
                Text(goalText("Laadgroep","Circuit") + " · " + (amps > 0 ? amps.formatted() + " A" : goalText("Onbekend","Unknown")))
            }
        case .charger: Text(goalText("Laadvermogen en load balancing","Power and load balancing"))
        case .contract: Text(verbatim: data.supplierTitle)
        case .car:
            if let soc = dashboardStore.snapshot?.carPlan.soc, soc.stale == false, let level = soc.socPct {
                Text("Charge level: \(Int(level.rounded()))%")
            }
        case .diagnostics: Text("Connection and system")
        case .notifications: Text("On this iPhone")
        default: EmptyView()
        }
    }


    private func switchArea(_ next: Area?) {
        area = next
        selected = next?.page
    }

    private func open(_ next: Area?) {
        guard !session.saving, !vacation.saving else { return }
        if session.dirty || vacation.dirty {
            pending = next
            discardToNavigate = true
        } else {
            switchArea(next)
        }
    }

    private func directory(split: Bool) -> some View {
        let q = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let words = q.split(whereSeparator: { $0.isWhitespace })
        let rows = Area.allCases.filter { item in
            let terms = item.title + " " + item.keywords
            return words.allSatisfy { terms.localizedCaseInsensitiveContains(String($0)) }
        }
        return List {
            TextField(goalText("Zoek een instelling","Search settings"), text: $search)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .accessibilityIdentifier("settings.search")
            if rows.isEmpty { Text(goalText("Geen instellingen gevonden","No settings found")) }
            topicGroup(goalText("Energie","Energy"), rows.filter { [.home,.battery,.car,.contract].contains($0) }, split)
            topicGroup(goalText("Dagelijks","Everyday"), rows.filter { [.notifications,.away,.personal].contains($0) }, split)
            topicGroup(goalText("Systeem","System"), rows.filter { $0 == .admin }, split)
        }
        .listStyle(.insetGrouped).scrollContentBackground(.hidden)
        .scrollDismissesKeyboard(.interactively)
        .tint(themeColor(theme.accent))
    }

    @ViewBuilder private func topicGroup(_ title: String, _ rows: [Area], _ split: Bool) -> some View {
        if !rows.isEmpty {
            Section {
                ForEach(rows, id: \.self) { item in
                    let current = split && (area ?? .home) == item
                    Button { open(item) } label: {
                        HStack {
                            Label {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(item.title).foregroundStyle(.primary)
                                    if item == .home {
                                        Text(goalText("Laadgroep, laadpaal en meters","Circuit, charger and meters"))
                                            .font(.caption).foregroundStyle(.secondary)
                                    } else if let page = item.page, let data = session.data {
                                        subtitle(page, data).font(.caption).foregroundStyle(.secondary)
                                    }
                                }
                            } icon: { Image(systemName: item.symbol) }
                            Spacer(minLength: 3)
                            if current || !split {
                                Image(systemName: current ? "checkmark" : "chevron.right").font(.footnote)
                            }
                        }.frame(minHeight: 44).contentShape(Rectangle())
                    }
                    .accessibilityIdentifier("settings." + item.rawValue)
                    .accessibilityAddTraits(current ? .isSelected : [])
                    .listRowBackground(current ? themeColor(theme.accent).opacity(0.13) : themeColor(theme.panel))
                }
            } header: { Text(title) }
        }
    }

    private func detail(split: Bool) -> some View {
        let current = area ?? .home
        let child = selected != current.page
        return VStack(alignment: .leading, spacing: 0) {
            if child || !split {
                Button {
                    if child { open(current) } else { open(nil) }
                } label: {
                    Label(child ? current.title : goalText("Instellingen","Settings"), systemImage: "chevron.left")
                }.frame(minHeight: 44).padding(.horizontal)
                .accessibilityIdentifier("settings.back")
                .disabled(session.saving || vacation.saving)
            }
            if let selected {
                InstallationView(page: selected, session: session, split: true, navigate: { page in
                    if !session.dirty && !session.saving { self.selected = page }
                }).id(selected)
            } else {
                List {
                    if current == .home { homeRows }
                    if current == .admin {
                        serverRows
                        Section("Management") {
                            if !isDemo, dashboardStore.installationReadClient != nil {
                                Button { showSoftware = true } label: {
                                    Label(goalText("Updates en herstel", "Updates and recovery"),
                                          systemImage: "arrow.triangle.2.circlepath")
                                }
                            }
                            installationRow(.overview, split: false)
                            installationRow(.diagnostics, split: false)
                            webSettings("admin")
                        }
                        remoteRows
                    }
                    if current == .personal {
                        Section { layoutLink }
                        personalRows
                    }
                    if current == .away {
                        if !isDemo, let lanClient = dashboardStore.managementClient {
                            VacationSection(client: lanClient, draft: vacation)
                        } else {
                            Text(goalText("Meld je thuis aan bij EMS om je vakantie in te stellen.",
                                          "Sign in to EMS at home to set up a vacation."))
                        }
                    }
                }.listStyle(.insetGrouped).scrollContentBackground(.hidden)
            }
        }.tint(themeColor(theme.accent))
    }

    @ViewBuilder private func webSettings(_ path: String) -> some View {
        if let client = dashboardStore.installationReadClient,
           let url = installationWebLink(client.baseURL, fragment: "manage/settings/" + path) {
            Link(destination: url) { Label("Open settings in browser", systemImage: "safari") }
        }
    }

    private var layoutLink: some View {
        Button { showHouse = true } label: {
            Label(goalText("Indeling en apparaten","Layout and devices"), systemImage: "house")
        }.accessibilityIdentifier("settings.house")
    }

    @ViewBuilder private var homeRows: some View {
        Section {
            HStack {
                VStack(alignment: .leading) {
                    Text(Area.home.title).font(.title2.bold())
                    connectionStatus.font(.caption)
                }
                Spacer()
                if let image = EnergyHomeView.illustration(at: Date(), sky: nil) {
                    ArtImage(image: image).frame(maxWidth: 136, maxHeight: 90)
                }
            }
        }.listRowBackground(themeColor(theme.secondaryPanel))
        Section {
            installationRow(.meters, split: false)
            installationRow(.charger, split: false)
            installationRow(.solar, split: false)
            layoutLink
            NavigationLink { DeviceOverviewView() } label: {
                Label(goalText("Alle apparaten","All devices"), systemImage: "list.bullet.rectangle")
            }.accessibilityIdentifier("settings.devices")
        } footer: {
            Text(goalText("Voeg hier een meter of apparaat toe en beheer de koppeling met Peblar.",
                          "Add meters or devices and manage the Peblar connection under Layout and devices."))
        }
    }

    private var deviceSettings: some View {
        List {
            serverRows
            remoteRows
            if !isDemo, let lanClient = dashboardStore.managementClient {
                VacationSection(client: lanClient, draft: vacation)
            }
            PushSettingsSection(hasPushClient: !isDemo && dashboardStore.managementClient != nil,
                                    isPaired: !isDemo && dashboardStore.isRemotelyPaired)
                .listRowBackground(themeColor(theme.panel))

            personalRows
        }.scrollContentBackground(.hidden)
    }

    @ViewBuilder private var serverRows: some View {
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

    }
    @ViewBuilder private var remoteRows: some View {
            Section("Remote access") {
                LabeledContent {
                    Text(dashboardStore.isRemotelyPaired ? LocalizedStringKey("Paired") : "Unpaired")
                } label: {
                    Label("Pairing", systemImage: "link")
                }
                if dashboardStore.isRemotelyPaired, !isDemo {
                    if dashboardStore.client?.phoneManagement == true {
                        Label(goalText("Volledig beheer thuis en onderweg", "Full management at home and away"),
                              systemImage: "checkmark.shield")
                    } else {
                        Text(goalText("Beheer per iPhone regel je in de webinterface onder Instellingen → Toegang op afstand → Telefoons.",
                                      "Manage each iPhone in the web interface under Settings → Remote access → Phones."))
                            .font(.footnote).foregroundStyle(.secondary)
                    }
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

    }
    @ViewBuilder private var personalRows: some View {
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
@Observable private final class VacationDraft {
    var enabled = false
    var start = Calendar.current.startOfDay(for: Date())
    var end = Calendar.current.date(byAdding: .day, value: 7, to: Date()) ?? Date()
    var pauseCar = true
    var loaded = false
    var saving = false
    var message: LocalizedStringKey?

    var original: [String] = []
    var snapshot: [String] { [String(enabled), String(start.timeIntervalSince1970), String(end.timeIntervalSince1970), String(pauseCar)] }
    var dirty: Bool { loaded && snapshot != original }
}

private struct VacationSection: View {
    let client: APIClient
    @Bindable var draft: VacationDraft
    var body: some View {
        Section {
            Toggle("away.toggle", isOn: $draft.enabled)
            if draft.enabled {
                DatePicker("away.from", selection: $draft.start, displayedComponents: .date)
                DatePicker("away.until", selection: $draft.end, in: draft.start..., displayedComponents: .date)
                Toggle("away.pauseCar", isOn: $draft.pauseCar)
            }
            Button("away.save") { Task { await save() } }
                .disabled(!draft.loaded || draft.saving)
        } header: {
            Text("away.title")
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text("away.hint")
                if let message = draft.message { Text(message) }
            }
        }
        .disabled(!draft.loaded || draft.saving)
        .task { if !draft.loaded { await load() } }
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
            draft.start = s
            draft.end = e
            draft.enabled = e >= Calendar.current.startOfDay(for: Date())
        }
        if case let .bool(pause)? = values["away.pause_car_advice"] { draft.pauseCar = pause }
        draft.original = draft.snapshot
        draft.loaded = true
    }

    private func save() async {
        draft.saving = true
        defer { draft.saving = false }
        let changes: [String: JSONValue] = draft.enabled
            ? ["away.start": .string(Self.dayFormat.string(from: draft.start)),
               "away.end": .string(Self.dayFormat.string(from: max(draft.start, draft.end))),
               "away.pause_car_advice": .bool(draft.pauseCar)]
            : ["away.start": .string(""), "away.end": .string("")]
        do {
            try await client.postSettings(changes)
            draft.original = draft.snapshot
            draft.message = "away.saved"
        } catch APIClientError.httpStatus(422) {
            draft.message = "away.invalid"
        } catch {
            draft.message = "away.failed"
        }
    }
}
