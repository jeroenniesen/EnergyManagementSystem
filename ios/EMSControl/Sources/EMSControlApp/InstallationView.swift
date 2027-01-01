import SwiftUI
import EMSControlCore

extension InstallationSettings {
    var supplierTitle: String {
        switch supplier {
        case "", "tibber": "Tibber"
        case "other": String(localized: "Other supplier")
        default: supplier.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }
}

extension InstallationPage {
    var title: LocalizedStringKey {
        switch self {
        case .overview: "Installation status"
        case .battery: LocalizedStringKey(goalText("Thuisaccu","Home battery"))
        case .contract: "Energy contract"
        case .car: "Car and charging"
        case .diagnostics: "Diagnostics"
        case .meters: LocalizedStringKey(goalText("Netaansluiting en laadgroep", "Grid connection and charger circuit"))
        case .charger: LocalizedStringKey(goalText("Laadpaal","Charger"))
        case .solar: "Solar & location"
        case .notifications: "Notifications"
        }
    }

    var symbol: String {
        switch self {
        case .overview: "waveform.path.ecg"
        case .battery: "battery.75percent"
        case .contract: "receipt"
        case .car: "car"
        case .diagnostics: "stethoscope"
        case .meters: "gauge.with.dots.needle.67percent"
        case .charger: "ev.charger"
        case .solar: "sun.max"
        case .notifications: "bell"
        }
    }
}

private extension InstallationField {
    var title: LocalizedStringKey {
        switch self {
        case .carBattery: "Usable car battery"
        case .chargerPower: "Charger power"
        case .circuit: "Charger circuit per phase"
        case .gridLimit: "Grid limit"
        case .capacity: "Usable capacity"
        case .minimum: "Minimum reserve"
        case .night: "Night reserve"
        case .peak: "Array size"
        case .tilt: "Panel tilt"
        case .azimuth: "Panel azimuth"
        case .gridCap: "Daily grid charge limit"
        case .markup: "Supplier markup"
        case .importFee: "Import fee"
        case .exportFee: "Export fee"
        case .feedIn: "Fixed feed-in tariff"
        }
    }
}

/// One session across all destinations, including a change of fold or text size.
@MainActor @Observable
final class InstallationSession {
    var data: InstallationSettings?
    var report: InstallationDiagnostics?
    var readings: StatusSnapshot?
    var checking = false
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
        report = nil
        readings = nil
        checking = false
        if store.demoSessionActive {
            data = .demo
            report = .demo
            readings = store.snapshot?.status
            return
        }
        checkingHome = false
        if store.client?.restrictedAway == true {
            await checkHome(store)
            guard !Task.isCancelled, store.connectionRevision == current else { return }
        }
        guard let client = store.installationReadClient ?? store.client else { return }
        do {
            let response: InstallationSettings
            if client.restrictedAway {
                response = try await client.fetchPlanPreferences()
            } else {
                guard store.installationReadClient != nil else { return }
                response = try await client.fetchInstallation()
            }
            guard !Task.isCancelled, store.connectionRevision == current else { return }
            data = response
            await diagnose(store)
        } catch {
            if case APIClientError.httpStatus(401) = error, store.isRemotelyPaired,
               !Task.isCancelled, store.connectionRevision == current {
                // Refresh falls back to the paired phone if the user's LAN session expired.
                await store.refresh()
            }
            if !Task.isCancelled && store.connectionRevision == current { failed = true }
        }
    }

    func diagnose(_ store: DashboardStore) async {
        let current = store.connectionRevision
        guard revision == current, !checking, let client = store.installationReadClient else { return }
        checking = true
        report = nil
        readings = nil
        defer { if revision == current { checking = false } }
        async let status = try? client.fetchStatus()
        let result = try? await client.fetchInstallationDiagnostics()
        let power = await status
        guard !Task.isCancelled, store.connectionRevision == current, revision == current else { return }
        readings = power
        report = result
    }

    func checkHome(_ store: DashboardStore) async {
        guard !checkingHome else { return }
        checkingHome = true
        defer { checkingHome = false }
        // A successful route change restarts the settings task via connectionRevision.
        await store.recheckHomeConnection()
    }

    func save(_ page: InstallationPage, store: DashboardStore, confirmed: Bool = false) async {
        let current = store.connectionRevision
        let winter = store.snapshot?.strategy?.active == "winter"
        guard !saving, revision == current, let draft = data,
              let changes = draft.changes(for: page, winter: winter), !changes.isEmpty else { return }
        let requiresRestart = (draft.controlChanged && page == .battery)
            || changes[InstallationField.markup.rawValue] != nil
        guard !draft.controlChanged || page != .battery || confirmed else { return }
        if store.demoSessionActive {
            data?.accept(changes, for: page)
            messages[page] = "Saved for this demo only."
            return
        }
        guard let client = store.installationReadClient ?? store.client,
              !client.restrictedPhone || draft.canChangePlan else { return }
        saving = true
        defer { if revision == current { saving = false } }
        do {
            let response = try await client.saveInstallation(draft, page: page, winter: winter,
                                                             confirmedControl: confirmed)
            guard current == store.connectionRevision, revision == current else { return }
            data?.accept(response, for: page)
            messages[page] = requiresRestart ? "Saved. Restart EMS in the web interface to apply this change." : "Settings saved."
            if page == .car || page == .meters || page == .charger || page == .battery { await store.refresh() }
        } catch {
            guard current == store.connectionRevision, revision == current else { return }
            switch error {
            case APIClientError.httpStatus(403): messages[page] = "You do not have permission to change these settings."
            case APIClientError.httpStatus(409) where page == .meters || page == .charger:
                messages[page] = LocalizedStringKey(goalText(
                    "Elders gewijzigd. Sluit de instellingen en open ze opnieuw om de actuele waarden te zien.",
                    "Changed elsewhere. Close and reopen settings to see the current values."))
            case APIClientError.httpStatus(409): messages[page] = "Check the go-live checklist in EMS before enabling control."
            case APIClientError.httpStatus(422): messages[page] = "Check your values and try again."
            case APIClientError.httpStatus(429):
                messages[page] = LocalizedStringKey(goalText("Te veel wijzigingen. Probeer het later opnieuw.",
                                                              "Too many changes. Try again later."))
            default: messages[page] = "Could not save your settings. Try again."
            }
        }
    }
}

private struct InstallationCarPicker: View {
    @Environment(DashboardStore.self) private var store
    let session: InstallationSession
    let model: InstallationSettings
    @State private var cars: [CarModel]?
    @State private var retry = 0
    @State private var failed = false
    @State private var showing = false
    @State private var query = ""

    private var currentID: String { model.selection(.carModel)?.string ?? "" }
    private var selected: CarModel? { cars?.first { $0.id == currentID } }
    private var title: String {
        if let car = selected { return car.brand + " " + car.model }
        return currentID.isEmpty ? goalText("Zelf invullen", "Custom") : currentID
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button {
                query = ""
                showing = true
            } label: {
                LabeledContent(goalText("Automodel", "Car model")) {
                    HStack {
                        Text(verbatim: title).multilineTextAlignment(.trailing)
                        if model.editable(.carModel) { Image(systemName: "chevron.right").font(.caption) }
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(!model.editable(.carModel) || session.saving || cars == nil)
            .accessibilityIdentifier("installation.ev.car_id")
            if failed {
                Button(goalText("Modellen opnieuw laden", "Reload car models")) { retry += 1 }
            } else if cars == nil {
                ProgressView()
            } else if let car = selected {
                details(car)
            } else if !currentID.isEmpty {
                Text(goalText("Dit model staat niet meer in de lijst.", "This model is no longer listed."))
                    .font(.footnote)
            }
        }
        .task(id: retry) {
            failed = false
            let revision = store.connectionRevision
            if store.demoSessionActive {
                cars = [CarModel(id: "tesla-model-3-rwd", brand: "Tesla", model: "Model 3 RWD",
                                 batteryNetKwh: 57.5, maxAcKw: 11, years: "2021–")]
                return
            }
            guard let client = store.installationReadClient else { failed = true; return }
            let catalog = try? await client.fetchCars()
            guard !Task.isCancelled, store.connectionRevision == revision else { return }
            cars = catalog?.cars
            failed = cars == nil
        }
        .sheet(isPresented: $showing) { picker }
    }

    @ViewBuilder private func details(_ car: CarModel) -> some View {
        if let profiles = car.acProfiles, !profiles.isEmpty {
            ForEach(profiles, id: \.phases) { profile in
                LabeledContent(profile.phases == 1 ? goalText("1 fase", "1 phase") : goalText("3 fasen", "3 phases"),
                               value: "\(profile.minKw.formatted()) – \(profile.maxKw.formatted()) kW")
            }
            Text(goalText("Rekenwaarden vanaf 6 A per fase. De auto kan meer nodig hebben om te starten.",
                          "Estimates from 6 A per phase. The car may need more to start."))
                .font(.footnote).foregroundStyle(.secondary)
        } else {
            LabeledContent(goalText("Maximaal via AC", "AC limit"), value: "\(car.maxAcKw.formatted()) kW")
        }
    }

    private func choose(_ car: CarModel?) {
        guard session.revision == store.connectionRevision, !session.saving else { return }
        if car?.id != currentID { session.data?.pickCar(car) }
        session.messages[.car] = nil
        showing = false
    }

    private var picker: some View {
        NavigationStack {
            List {
                Button(goalText("Zelf invullen", "Custom")) { choose(nil) }
                ForEach((cars ?? []).filter {
                    query.isEmpty || ($0.brand + " " + $0.model).localizedStandardContains(query)
                }) { car in
                    Button { choose(car) } label: {
                        HStack {
                            VStack(alignment: .leading) {
                                Text(verbatim: car.brand + " " + car.model)
                                Text(verbatim: "\(car.batteryNetKwh.formatted()) kWh · \(car.maxAcKw.formatted()) kW AC · \(car.years)")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if car.id == currentID { Image(systemName: "checkmark") }
                        }
                    }
                    .accessibilityIdentifier("car.model." + car.id)
                }
            }
            .searchable(text: $query, prompt: Text(goalText("Merk of model", "Brand or model")))
            .navigationTitle(goalText("Kies je auto", "Choose your car"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(goalText("Annuleren", "Cancel")) { showing = false }
                }
            }
        }
    }
}

func homeFuseLabel(_ key: String) -> String {
    switch key {
    case "unset": goalText("Nog niet bevestigd", "Unconfirmed")
    case "custom": goalText("Eigen limiet", "Custom limit")
    default: key.replacingOccurrences(of: "x", with: " × ") + " A"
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
    let navigate: (InstallationPage) -> Void
    @State private var showPrograms = false
    @State private var confirmGrid = false
    @State private var confirmControl = false
    @State private var editTrip = false
    private var theme: EMSTheme { scheme == .dark ? .dark : .light }
    private var winter: Bool { store.snapshot?.strategy?.active == "winter" }

    var body: some View {
        List {
            if split {
                Label(page.title, systemImage: page.symbol)
                    .font(.title2.bold()).listRowBackground(Color.clear)
            }
            if page == .notifications {
                PushSettingsSection(hasPushClient: !store.demoSessionActive && store.managementClient != nil,
                                    isPaired: !store.demoSessionActive && store.isRemotelyPaired)
                    .listRowBackground(themeColor(theme.panel))
            } else if store.client?.restrictedAway == true, !store.demoSessionActive,
                      (page == .battery || page == .car), !session.failed {
                if session.revision == store.connectionRevision, let model = session.data {
                    controls(model)
                } else {
                    ProgressView("Loading settings…").listRowBackground(Color.clear)
                }
            } else if store.client?.restrictedAway == true, session.failed, page == .battery || page == .car {
                Section {
                    Text(goalText("Plankeuzes niet beschikbaar. Controleer je verbinding en de versie van EMS thuis.",
                                  "Plan preferences unavailable. Check your connection and EMS version at home."))
                    Button("Try again") { Task { await session.load(store) } }
                }.listRowBackground(themeColor(theme.panel))
            } else if !store.demoSessionActive && store.installationReadClient == nil {
                Section {
                    if session.checkingHome {
                        ProgressView("Checking home connection…")
                    } else {
                        if store.client?.restrictedAway == true {
                            Label(goalText("Volledig beheer nodig", "Full management required"), systemImage: "lock")
                            Text(goalText("Geef deze beheerderstelefoon eenmalig toegang in de webinterface onder Instellingen → Toegang op afstand → Telefoons.",
                                          "Approve this administrator’s phone once in the web interface under Settings → Remote access → Phones."))
                                .font(.subheadline).foregroundStyle(.secondary)
                            Button("Try again") { Task { await store.refresh() } }
                        } else {
                            Label("No local connection to EMS", systemImage: "house")
                            Text("Check that your phone and EMS are on the same network and that EMS has local network access in iOS Settings.")
                                .font(.subheadline).foregroundStyle(.secondary)
                            Button("Try again") { Task { await session.checkHome(store) } }
                        }
                    }
                }.listRowBackground(themeColor(theme.panel))
            } else if session.revision == store.connectionRevision, let model = session.data {
                switch page {
                case .overview, .diagnostics: diagnostics(model)
                case .car, .contract:
                    controls(model)
                    browserSection()
                case .charger:
                    controls(model)
                case .battery, .meters, .solar:
                    if page == .battery, model.selection(.nightlyFull)?.bool != nil,
                       !store.demoSessionActive || BatteryProgramView.sample != nil {
                        Section {
                            Button {
                                showPrograms = true
                            } label: {
                                Label(goalText("Batterijmodi vergelijken", "Compare battery modes"),
                                      systemImage: "battery.75percent")
                            }
                            .accessibilityIdentifier("battery.compare")
                            .disabled(session.dirty || session.saving)
                            .fullScreenCover(isPresented: $showPrograms) {
                                BatteryProgramView(session: session)
                                    .id(store.connectionRevision)
                            }
                        }
                    }
                    if page != .meters { connections(model) }
                    if !page.primary.isEmpty || (page == .meters && model.selection(.loadBalancing)?.bool != nil) {
                        controls(model)
                    }
                    if page == .meters { connections(model) }
                case .notifications: EmptyView()
                }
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
        .confirmationDialog(goalText("Wijziging controleren", "Review change"), isPresented: $confirmGrid, titleVisibility: .visible) {
            Button("Save changes") { Task { await session.save(page, store: store) } }
            Button("Cancel", role: .cancel) {}
        } message: { Text(gridReview) }
        .confirmationDialog("Change battery control?", isPresented: $confirmControl, titleVisibility: .visible) {
            Button("Confirm and save") { Task { await session.save(page, store: store, confirmed: true) } }
            Button("Cancel", role: .cancel) {}
        } message: {
            if session.data?.selection(.watch)?.bool == false && session.data?.selection(.operate)?.bool == true {
                Text("After restart, EMS may control the battery if all safety checks pass.")
            } else {
                Text("After restart, EMS will only monitor the battery.")
            }
        }
        .sheet(isPresented: $editTrip) {
            if let plan = store.snapshot?.carPlan, let client = store.managementClient {
                CarNextTripEditor(client: client, initialTrip: plan.nextTrip,
                                  nextDeadline: plan.plan?.deadlines.first, revision: plan.tripRevision)
                    .environment(\.timeZone, plan.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current)
            }
        }
        .toolbar {
            if focused != nil {
                ToolbarItemGroup(placement: .keyboard) {
                    Spacer()
                    Button("Done") { focused = nil }
                }
            }
        }
    }

    private var gridReview: String {
        guard let draft = session.data else { return "" }
        var original = draft
        original.discard(.meters)
        var lines: [String] = []
        func amps(_ n: Double?) -> String {
            if let n, n > 0 { return n.formatted() + " A" }
            return goalText("Onbekend","Unknown")
        }
        if draft.value(.circuit) != original.value(.circuit) {
            lines.append(goalText("Laadgroep","Charger circuit") + " · " + amps(original.value(.circuit)) + " → " + amps(draft.value(.circuit)))
        }
        if let fuse = draft.selection(.gridFuse)?.string, fuse != original.selection(.gridFuse)?.string {
            lines.append(homeFuseLabel(original.selection(.gridFuse)?.string ?? "unset") + " → " + homeFuseLabel(fuse))
        }
        if draft.selection(.gridFuse)?.string == "custom", let watts = draft.value(.gridLimit),
           watts != original.value(.gridLimit) || original.selection(.gridFuse)?.string != "custom" {
            lines.append(goalText("Netlimiet","Grid limit") + " · " + watts.formatted() + " W")
        }
        return lines.joined(separator: "\n")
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
            default: EmptyView()
            }
            if model.access == .admin, let client = store.lanClient, let destination = installationWebLink(client.baseURL, fragment: "setup") {
                Link(destination: destination) { Label("Open Setup in EMS", systemImage: "arrow.up.right.square") }
            } else if let client = store.installationReadClient, client.restrictedPhone,
                      let destination = installationWebLink(client.baseURL, fragment: "manage/settings/" + (page == .solar ? "site" : page.rawValue)) {
                Link(destination: destination) { Label("Open settings in browser", systemImage: "safari") }
            }
        } header: {
            switch page {
            case .battery: Text(goalText("Thuisaccu", "Home battery"))
            case .meters: Text("HomeWizard")
            case .solar: Text("Home location")
            default: EmptyView()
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
                } else if store.installationReadClient?.restrictedPhone == true {
                    if model.canChangePlan {
                        Text(goalText("Je kunt je plan hier aanpassen. Voor installatiebeheer geef je deze iPhone volledig beheer bij Telefoons.",
                                      "You can edit your plan here. For installation settings, allow full management under Phones."))
                    } else {
                        Text(goalText("Alleen lezen. Controleer je beheerdersrol en de toestemming bij Telefoons in EMS.",
                                      "Read only. Check your admin role and permission under Phones in EMS."))
                    }
                } else if model.access != .admin {
                    Text("Read only")
                }
            }
        }
        .listRowBackground(themeColor(theme.panel))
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
        if store.client?.restrictedAway == true && !store.demoSessionActive {
            if page == .battery { nightlySection(model) }
            Section {
                if page == .battery {
                    editor(.night, model)
                    if winter { Text("Night reserve is inactive during winter.") }
                } else if model.selection(.advice)?.bool != nil {
                    toggle(.advice, "Charging advice", model)
                }
            } footer: {
                if !model.canChangePlan {
                    Text(goalText("Alleen lezen. Voor wijzigen heb je een beheerdersaccount en toestemming voor bediening op deze telefoon nodig.",
                                  "Read only. Changes require an admin account and control permission for this phone."))
                }
            }.listRowBackground(themeColor(theme.panel))
        } else if page == .contract {
            contract(model)
        } else if page == .car {
            car(model)
        } else if page == .charger {
            Section {
                editor(.chargerPower, model)
                if model.configuredLimits?.contains("ev.charger_kw") == false {
                    Text(goalText("Standaardwaarde voor het laadadvies.", "Default for charging advice.")).font(.footnote)
                }
                toggle(.loadBalancing, "Dynamic load balancing at the charger", model)
                Button(goalText("Netaansluiting en laadgroep","Grid connection and charger circuit")) { navigate(.meters) }
                    .disabled(session.saving || session.dirty)
            } footer: {
                Text("Turn this on only if your charger already adjusts to your home’s power use. EMS uses this for simulations and does not change your charger settings.")
            }.listRowBackground(themeColor(theme.panel))
        } else if page == .meters {
            Section {
                if let fuse = model.selection(.gridFuse)?.string {
                    Picker(goalText("Hoofdzekering", "Main fuse"), selection: Binding(
                        get: { fuse }, set: { value in
                            session.data?.select(.gridFuse, .string(value))
                            session.messages[page] = nil
                        }
                    )) {
                        ForEach(InstallationSettings.fuseOptions, id: \.self) { Text(homeFuseLabel($0)).tag($0) }
                    }
                    .disabled(!model.editable(.gridFuse) || session.saving)
                    .accessibilityIdentifier("installation.control.grid_fuse")
                    if fuse == "custom" { editor(.gridLimit, model) }
                    if fuse != "unset", model.configuredLimits?.contains("control.grid_fuse") == false {
                        Text(goalText("Afgeleid uit de netlimiet", "Derived from the grid limit")).font(.footnote)
                    }
                    Text(goalText("Controleer de aansluiting in de meterkast. Opslaan wijzigt ook de netlimiet voor de thuisbatterij.",
                                  "Check the connection at the meter. Saving also changes the grid limit for the home battery."))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if model.numbers[.circuit] != nil {
                    editor(.circuit, model)
                    Text(goalText("Neem het aantal ampère per fase van de aparte groepsautomaat. De laadlimiet van je laadpaal kan afwijken. Laat op 0 bij twijfel.",
                                  "Use the dedicated circuit breaker rating per phase. The charger limit may differ. Leave at 0 if unknown."))
                        .font(.footnote).foregroundStyle(.secondary)
                }
                if let saved = model.numbers[.circuit] {
                    LabeledContent(goalText("Opgeslagen laadgroep","Saved circuit"),
                        value: saved > 0 ? saved.formatted() + " A" : goalText("Onbekend","Unknown"))
                }
            } header: {
                Text("Home grid connection")
            }
            .listRowBackground(themeColor(theme.panel))
        } else {
            Section {
                ForEach(page.primary, id: \.self) { field in editor(field, model) }
                if page == .battery, let capacity = model.value(.capacity), let reserve = model.value(.minimum) {
                    let amount = (capacity * reserve / 100).formatted(.number.precision(.fractionLength(2)))
                    Text("Available as reserve: \(amount) kWh").font(.footnote).foregroundStyle(.secondary)
                }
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

            if page == .battery { strategy(model) }
        }

        if model.dirty(page) || session.messages[page] != nil {
            Section {
                if model.dirty(page) {
                    Button("Save changes") {
                        focused = nil
                        if page == .meters { confirmGrid = true }
                        else if page == .battery && model.controlChanged { confirmControl = true }
                        else { Task { await session.save(page, store: store) } }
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
                get: { session.data?.edits[field] ?? (field == .circuit && value == 0 ? "" : value.formatted(.number.grouping(.never).precision(.fractionLength(0...8)))) },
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
                        if field == .circuit && value == 0 { Text(goalText("Onbekend","Unknown")) }
                        else { Text(value, format: .number) }
                    }
                    if editable || field != .circuit || value != 0 { Text(verbatim: field.unit).foregroundStyle(.secondary) }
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

private extension InstallationView {
    @ViewBuilder func diagnostics(_ model: InstallationSettings) -> some View {
        if let report = session.report {
            let devices = report.devices(model, status: session.readings)
            let current = devices.filter { $0.state == "fresh" }.count
            Section {
                HStack(spacing: 16) {
                    if !devices.isEmpty {
                        ZStack {
                            Circle().stroke(Color.secondary.opacity(0.18), lineWidth: 5)
                            Circle().trim(from: 0, to: CGFloat(current) / CGFloat(devices.count))
                                .stroke(current == devices.count ? themeColor(theme.accent) : themeColor(theme.warningText),
                                        style: StrokeStyle(lineWidth: 5, lineCap: .round))
                                .rotationEffect(.degrees(-90))
                            Text(verbatim: "\(current)/\(devices.count)").font(.headline).minimumScaleFactor(0.6)
                        }.frame(width: 62, height: 62).accessibilityHidden(true)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        if devices.isEmpty { Text("No devices configured") }
                        else if current == devices.count { Text("All readings are up to date") }
                        else { Text("Check your readings") }
                        Text("Current readings: \(current) of \(devices.count)")
                            .font(.subheadline).foregroundStyle(.secondary)
                        if store.demoSessionActive || session.readings?.devMode == "mock" {
                            Text("Example data").font(.caption).foregroundStyle(.secondary)
                        }
                    }.font(.headline)
                }.padding(.vertical, 8).accessibilityElement(children: .combine)
                    .accessibilityIdentifier("installation.health")
                if page == .overview && !devices.isEmpty {
                    ForEach(devices) { device in deviceDetail(device) }
                }
            }.listRowBackground(themeColor(theme.panel))
        }
        Section {
            if session.checking { ProgressView("Checking…") }
            else if session.report == nil { Text("Could not check the latest readings.") }
            else if session.readings == nil { Text("Power readings unavailable") }
            if page == .diagnostics, let report = session.report {
                if !store.demoSessionActive { Label("EMS reachable", systemImage: "checkmark.circle") }
                ForEach(report.devices(model, status: session.readings).filter { $0.state != "fresh" }) { device in
                    VStack(alignment: .leading, spacing: 5) {
                        Label(device.address, systemImage: "exclamationmark.triangle")
                        Text("Check the power, network and configured address.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
            if let version = session.report?.version { LabeledContent("EMS version", value: version) }
            if let date = session.report?.checkedAt.flatMap(ISOTimestamp.parse) {
                LabeledContent("Last check", value: date.formatted(date: .abbreviated, time: .shortened))
            }
            if !store.demoSessionActive {
                Button {
                    Task { await session.diagnose(store) }
                } label: { Label("Check again", systemImage: "arrow.clockwise") }
                    .disabled(session.checking)
            }
            let target: InstallationPage = page == .diagnostics ? .overview : .diagnostics
            Button { navigate(target) } label: { Label(target.title, systemImage: target.symbol) }
                .accessibilityIdentifier("installation.navigate." + target.rawValue)
        } footer: {
            if page == .diagnostics {
                Text("EMS checks the latest meter readings. A new measurement may take a few minutes.")
            }
        }.listRowBackground(themeColor(theme.panel))
    }

    func deviceDetail(_ device: InstallationDiagnostics.Device) -> some View {
        let tower = device.towerNumber != nil
        let name: LocalizedStringKey = switch device.id {
        case "solar": "Solar meter"
        case "ev": "EV meter"
        case "grid": "Grid meter (P1)"
        default: device.towerNumber == 1 ? "Main tower" : "Tower \(device.towerNumber ?? 1)"
        }
        let status: LocalizedStringKey = switch device.state {
        case "fresh": "Up to date"
        case "stale": "Outdated"
        case "missing": "No signal"
        default: "Unknown"
        }
        let layout = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout())
        return DisclosureGroup {
            if let date = device.updatedAt.flatMap(ISOTimestamp.parse) {
                LabeledContent("Last reading", value: date.formatted(date: .abbreviated, time: .shortened))
            }
            if let capacity = device.capacity { LabeledContent("Capacity", value: capacity.formatted() + " kWh") }
            if device.state != "fresh" {
                Text("Check the power, network and configured address.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            Button("View connection") { navigate(tower ? .battery : .meters) }
        } label: {
            layout {
                VStack(alignment: .leading, spacing: 4) {
                    Text(name).font(.headline)
                    Text(verbatim: device.address).font(.caption).monospacedDigit().foregroundStyle(.secondary)
                }
                if !size.isAccessibilitySize { Spacer(minLength: 4) }
                VStack(alignment: size.isAccessibilitySize ? .leading : .trailing, spacing: 4) {
                    if let value = device.reading {
                        Text(verbatim: value.formatted(.number.precision(.fractionLength(0))) + (tower ? "%" : " W"))
                            .font(.subheadline.bold()).monospacedDigit()
                    }
                    Text(status).font(.caption).foregroundStyle(device.state == "fresh" ? themeColor(theme.accent) : themeColor(theme.warningText))
                }
            }.padding(.vertical, 4)
        }
    }

    func toggle(_ key: InstallationChoice, _ label: LocalizedStringKey, _ model: InstallationSettings) -> some View {
        Toggle(label, isOn: Binding(
            get: { session.data?.selection(key)?.bool == true },
            set: { session.data?.select(key, .bool($0)); session.messages[page] = nil }
        ))
        .accessibilityIdentifier("installation." + key.rawValue)
        .disabled(!model.editable(key) || session.saving)
    }

    @ViewBuilder private func nightlySection(_ model: InstallationSettings) -> some View {
        if model.selection(.nightlyFull)?.bool != nil {
            Section {
                toggle(.nightlyFull, "Full every night", model)
            } footer: {
                Text("EMS picks the cheapest charging window between 23:00 and 07:00 to reach 100%, even if it saves no money. Price and charging limits still apply. A one-time target takes priority.")
            }.listRowBackground(themeColor(theme.panel))
        }
    }

    @ViewBuilder func strategy(_ model: InstallationSettings) -> some View {
        Section {
            if model.selection(.watch)?.bool != nil { toggle(.watch, "Watch only", model) }
            if model.selection(.operate)?.bool != nil { toggle(.operate, "Allow battery control", model) }
            if let status = store.snapshot?.status {
                if let level = status.socPct, status.batteryReachable != false,
                   store.snapshot?.freshness.values["battery"] == "fresh", let capacity = model.numbers[.capacity] {
                    let stored = (level * capacity / 100).formatted(.number.precision(.fractionLength(1)))
                    LabeledContent("Charge level", value: level.formatted() + "% · " + stored + " kWh")
                }
                LabeledContent("Current operation") {
                    Text(status.writingState == .live ? LocalizedStringKey("Live control") : "Monitoring")
                }
            }
        } header: { Text("Battery control") } footer: {
            Text("Changing control requires an administrator and a restart. Watch only always takes precedence.")
        }.listRowBackground(themeColor(theme.panel))
        nightlySection(model)
        if let snapshot = store.snapshot {
            Section("Current plan") {
                if let strategy = snapshot.strategy {
                    LabeledContent("Strategy") {
                        if strategy.active == "summer" { Text("Summer") }
                        else if strategy.active == "winter" { Text("Winter") }
                        else { Text(verbatim: strategy.active.capitalized) }
                    }
                }
                if let block = snapshot.batteryPlan.graph.plannedActions.first(where: {
                    $0.action == "grid_charge" && (ISOTimestamp.parse($0.start) ?? .distantPast) > Date()
                }), let date = ISOTimestamp.parse(block.start) {
                    LabeledContent("Next grid charge", value: date.formatted(date: .abbreviated, time: .shortened))
                }
            }.listRowBackground(themeColor(theme.panel))
        }
    }

    func exportTitle(_ option: String) -> LocalizedStringKey {
        switch option {
        case "fixed": "Fixed feed-in tariff"
        case "net_metering": "Net metering"
        case "spot_minus_tax": "Market price less export fees"
        default: "Unknown"
        }
    }

    @ViewBuilder func contract(_ model: InstallationSettings) -> some View {
        Section {
            LabeledContent("Energy supplier", value: model.supplierTitle)
            if let current = model.selection(.export)?.string {
                Picker("Export model", selection: Binding(
                    get: { current },
                    set: { session.data?.select(.export, .string($0)); session.messages[page] = nil }
                )) {
                    ForEach(model.exportOptions, id: \.self) { option in Text(exportTitle(option)).tag(option) }
                    if !model.exportOptions.contains(current) { Text(exportTitle(current)).tag(current).disabled(true) }
                }.disabled(!model.editable(.export) || session.saving)
            }
            if model.usesMarkup { editor(.markup, model) }
            if !model.includesImportFee { editor(.importFee, model) }
            editor(.exportFee, model)
            if model.selection(.export)?.string == "fixed" || model.edits[.feedIn] != nil {
                editor(.feedIn, model)
            }
        } header: { Text("Electricity tariff") } footer: {
            Text("Change supplier in EMS. A new supplier markup requires a restart.")
        }.listRowBackground(themeColor(theme.panel))
        if let example = model.tariffExample {
            Section {
                LabeledContent("Import", value: example.buy.formatted(.currency(code: "EUR").precision(.fractionLength(2...5))))
                LabeledContent("Export", value: example.sell.formatted(.currency(code: "EUR").precision(.fractionLength(2...5))))
            } header: { Text("Example per kWh") } footer: {
                Text("Based on €0.24 before additional fees. Check the rates on your contract.")
            }.listRowBackground(themeColor(theme.secondaryPanel))
        }
    }

    @ViewBuilder func car(_ model: InstallationSettings) -> some View {
        Section {
            if model.selection(.advice)?.bool != nil { toggle(.advice, "Charging advice", model) }
            if model.selection(.tibberSmart)?.bool != nil {
                toggle(.tibberSmart, LocalizedStringKey(goalText("Ik gebruik Slim laden via Tibber", "I use Tibber Smart Charging")), model)
                Text(goalText("EMS vergelijkt alleen. Zet dit uit zodra Tibber het laden niet meer regelt.",
                              "EMS only compares. Turn this off when Tibber stops managing charging."))
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if let current = model.selection(.carSource)?.string {
                Picker(goalText("Bron van de accustand", "Car battery source"), selection: Binding(
                    get: { current },
                    set: { session.data?.select(.carSource, .string($0)); session.messages[page] = nil }
                )) {
                    Text(goalText("Zelf invullen", "Manual")).tag("manual")
                    Text(verbatim: "Tibber").tag("tibber")
                    Text(verbatim: "Home Assistant").tag("home_assistant")
                }.disabled(!model.editable(.carSource) || session.saving)
                if current == "tibber" || store.demoSessionActive {
                    if store.demoSessionActive || (model.editable(.carSource) && store.installationReadClient?.restrictedPhone == false) {
                        TibberVehicleSettings(ready: store.demoSessionActive || (!session.dirty && !session.saving && model.selection(.advice)?.bool == true))
                            .id(store.connectionRevision)
                    } else if let url = store.installationReadClient?.baseURL,
                              let link = installationWebLink(url, fragment: "manage/settings/ev") {
                        Link(goalText("Beheer Tibber via de lokale beheerpagina", "Manage Tibber in local admin settings"), destination: link)
                    }
                } else if current != "manual" {
                    Text(goalText("Koppel de dienst eerst op de EMS-server. Zelf invullen blijft mogelijk.",
                                  "Connect the service on the EMS server first. Manual entry remains available."))
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            if model.selection(.carModel)?.string != nil {
                InstallationCarPicker(session: session, model: model).id(session.revision)
            }
            editor(.carBattery, model)
            Button(goalText("Laadpaal en laadvermogen", "Charger and charging power")) { navigate(.charger) }
                .disabled(session.dirty || session.saving)
        } header: { Text(goalText("Auto en laadpaal", "Car and charger")) }
            .listRowBackground(themeColor(theme.panel))
        Section {
            if let plan = store.snapshot?.carPlan, let soc = plan.soc, soc.stale == false, let level = soc.socPct {
                LabeledContent("Charge level", value: level.formatted() + "%")
                let deadline = plan.plan?.deadlines.first
                let time = plan.nextTrip?.readyBy ?? deadline?.readyBy
                let target = plan.nextTrip.map { Double($0.minPct) } ?? deadline?.minPct
                if let ready = time.flatMap(ISOTimestamp.parse), let target {
                    LabeledContent("Departure", value: ready.formatted(date: .abbreviated, time: .shortened))
                    LabeledContent("Charge target", value: target.formatted() + "%")
                    if let capacity = model.carCapacity {
                        let need = max(0, target - level) * capacity / 100
                        Text("Energy needed before losses: \(need.formatted(.number.precision(.fractionLength(1)))) kWh")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
                if plan.enabled, plan.nextTripSupported == true, plan.canOperate != false,
                   model.access != .readOnly, store.managementClient != nil, !store.demoSessionActive {
                    Button(plan.nextTrip == nil ? "Set a one-time departure" : "Change the one-time departure") {
                        editTrip = true
                    }.disabled(session.saving || model.dirty(.car))
                }
            } else if store.snapshot?.carPlan.tibberVehicle != nil {
                Text(goalText("Voor je rit is een recente accustand van Tibber nodig.",
                              "Your trip needs a recent battery level from Tibber."))
                    .font(.subheadline).foregroundStyle(.secondary)
            } else {
                Text("Enable charging advice and update the charge level in Car to plan a trip.")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
        } header: { Text("Next trip") } footer: {
            Text("This changes the advice for one day. EMS advises when to charge and does not operate the charger.")
        }.listRowBackground(themeColor(theme.panel))
    }

    @ViewBuilder func browserSection() -> some View {
        if let client = store.installationReadClient, !client.isAway,
           let url = installationWebLink(client.baseURL, fragment: "manage/settings/" + (page == .contract ? "prices" : "ev")) {
            Section {
                Link(destination: url) { Label("Open settings in browser", systemImage: "safari") }
            } footer: {
                if client.restrictedPhone {
                    Text(goalText("Voor installatiebeheer meld je je lokaal aan als beheerder.",
                                  "For installation management, sign in locally as an administrator."))
                }
            }.listRowBackground(themeColor(theme.panel))
        }
    }
}

func installationWebLink(_ url: URL, fragment: String) -> URL? {
    guard var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
    parts.user = nil
    parts.password = nil
    parts.query = nil
    parts.fragment = fragment
    return parts.url
}
