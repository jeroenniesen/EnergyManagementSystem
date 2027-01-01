import SwiftUI
import EMSControlCore

private let plugUpdated = Notification.Name("EMSPlugUpdated")
private let platforms = ["homewizard": "HomeWizard", "shelly": "Shelly", "matter": "Matter", "ha": "Home Assistant"]

private func measuredPlug(_ number: Double?, live: Bool) -> String {
    guard let number else { return "—" }
    return number.formatted(.number.precision(.fractionLength(0...(live ? 0 : 2)))) + (live ? " W" : " kWh")
}

private extension PlugPeriod {
    var caption: String {
        switch self {
        case .now: goalText("Nu", "Now")
        case .day: goalText("Vandaag", "Today")
        case .week: goalText("Week", "Week")
        case .month: goalText("Maand", "Month")
        case .year: goalText("Jaar", "Year")
        }
    }
}

struct PlugSection: View {
    @Environment(DashboardStore.self) private var store
    var compact = false
    var adding = false
    var anchor: String?
    var selectedPeriod: PlugPeriod?
    private var requested: PlugPeriod { selectedPeriod ?? (live ? .now : period) }
    @State private var displayed: PlugPeriod = .day
    @State private var report: PlugReport?
    @State private var period: PlugPeriod = .day
    @State private var expanded = false
    @State private var wizard = false
    @State private var editing: PlugReport.Device?
    @State private var failed = false
    @State private var revision = 0
    @State private var message = ""
    private var live: Bool { compact && !expanded || period == .now }
    private var key: String { "\(store.connectionRevision)-\(requested.rawValue)-\(anchor ?? "")-\(revision)" }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let report, !store.demoSessionActive {
                if failed {
                    Text(goalText("Bijwerken mislukt. Je ziet de laatste meting.",
                                  "Refresh failed. Showing the last reading.")).font(.footnote)
                }
                if !message.isEmpty {
                    Text(message).font(.footnote).foregroundStyle(.secondary)
                }
                if adding {
                    if report.editable { addButton }
                } else if !compact || !report.devices.isEmpty || !others(report).isEmpty {
                    if compact {
                        DisclosureGroup(isExpanded: $expanded) {
                            breakdown(report)
                        } label: {
                            Label(goalText("Apparaten", "Appliances") + " · \(report.devices.count)",
                                  systemImage: "powerplug").frame(minHeight: 44)
                        }
                    } else {
                        Text(goalText("Verbruik per apparaat", "Appliance usage")).font(.headline)
                        breakdown(report)
                    }
                }
            } else if failed && (!compact || adding) {
                Button(goalText("Apparaten opnieuw ophalen", "Retry loading appliances")) { revision += 1 }
            }
        }
        .task(id: key) {
            let current = key
            guard let client = store.client, !store.demoSessionActive else { report = nil; return }
            repeat {
                do {
                    let result = try await client.plugReport(requested, anchor: anchor)
                    guard current == key, !Task.isCancelled else { return }
                    displayed = requested
                    report = result
                    failed = false
                } catch {
                    guard current == key, !Task.isCancelled else { return }
                    failed = true
                }
                try? await Task.sleep(for: .seconds(60))
            } while !Task.isCancelled
        }
        .onReceive(NotificationCenter.default.publisher(for: plugUpdated)) { _ in
            revision += 1
        }
        .onChange(of: store.connectionRevision) { _,_ in
            wizard = false
            report = nil
            editing = nil
            message = ""
        }
        .sheet(isPresented: $wizard) {
            if let report, let client = store.installationReadClient, report.editable {
                PlugWizard(client: client, report: report, editing: editing) { action in
                    message = action == "restart"
                        ? goalText("Gekoppeld. Herstart EMS. Daarna kijkt EMS alleen mee tot je opnieuw live gaat.",
                                   "Linked. Restart EMS. After that EMS only watches until you go live again.")
                        : action == "remove" ? goalText("Stekker verwijderd", "Plug removed")
                        : goalText("Opgeslagen · bekijk Apparaten in Inzichten", "Saved · see Appliances in Insights")
                    NotificationCenter.default.post(name: plugUpdated, object: nil)
                    period = .now
                }
            }
        }
    }

    private var addButton: some View {
        VStack(alignment: .leading) {
            Button { editing = nil; wizard = true } label: {
                Label(goalText("Smart plug toevoegen", "Add smart plug"), systemImage: "powerplug")
                    .frame(minHeight: 44)
            }.accessibilityIdentifier("house.addPlug")
        }
    }

    @ViewBuilder private func breakdown(_ data: PlugReport) -> some View {
        if data.devices.isEmpty {
            Text(goalText("Meet je vaatwasser of droger met een smart plug.",
                          "Use a smart plug to measure your dishwasher or dryer.")).font(.subheadline)
        } else {
            PlugBreakdown(data: data, period: $period, displayed: displayed, pickerVisible: selectedPeriod == nil) { device in
                editing = device
                wizard = true
            }
        }
        if data.editable {
            ForEach(others(data)) { device in
                Button { editing = device; wizard = true } label: {
                    VStack(alignment: .leading) {
                        Text(device.name)
                        Text(device.purpose == "car"
                             ? goalText("Auto · telt niet mee als apparaat", "Car · not counted as an appliance")
                             : goalText("Zonnepanelen · telt niet mee als apparaat",
                                        "Solar panels · not counted as an appliance"))
                            .font(.caption).foregroundStyle(.secondary)
                    }.frame(minHeight: 44)
                }
            }
        }
        if data.editable && !compact { addButton }
    }

    private func others(_ data: PlugReport) -> [PlugReport.Device] {
        (data.others ?? []).filter { $0.archived != true }
    }
}

private struct PlugBreakdown: View {
    let data: PlugReport
    @Binding var period: PlugPeriod
    let displayed: PlugPeriod
    let pickerVisible: Bool
    let edit: (PlugReport.Device) -> Void
    @State private var selected: String?
    private let colors: [Color] = [.mint,.blue,.orange,.purple,.pink]
    private var live: Bool { displayed == .now }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if pickerVisible { ViewThatFits(in: .horizontal) {
                picker.pickerStyle(.segmented).fixedSize(horizontal: true, vertical: false)
                picker.pickerStyle(.menu)
            } }
            LabeledContent(goalText("In huis","In the home"), value: measuredPlug(data.house,live:live))
                .font(.headline)
            if data.conflict {
                Text(goalText("De metingen sluiten niet aan. Controleer de bronnen en tijdvakken.",
                              "Measurements do not match. Check sources and time windows.")).font(.footnote)
            } else if let total = data.house, total > 0 {
                GeometryReader { geo in
                    HStack(spacing: 0) {
                        ForEach(Array(data.devices.enumerated()), id: \.element.id) { index, device in
                            colors[index % colors.count].frame(width: geo.size.width * (device.value ?? 0) / total)
                        }
                    }
                }.frame(height: 11).background(.quaternary).clipShape(Capsule()).accessibilityHidden(true)
            }
            ForEach(Array(data.devices.enumerated()), id: \.element.id) { index, device in
                row(device, color: colors[index % colors.count])
                Divider()
            }
            if let other = data.other {
                LabeledContent(goalText("Overig in huis","Other home use"), value: measuredPlug(other,live:live))
            }
            Text(goalText("Zonder auto en acculaden. Ontbrekende metingen blijven onder Overig.",
                          "Excludes EV and battery charging. Gaps remain under Other."))
                .font(.footnote).foregroundStyle(.secondary)
        }.monospacedDigit()
    }

    private var picker: some View {
        Picker(goalText("Periode","Period"), selection: $period) {
            ForEach(PlugPeriod.allCases, id: \.self) { Text($0.caption).tag($0) }
        }
    }

    @ViewBuilder private func row(_ device: PlugReport.Device, color: Color) -> some View {
        Button {
            selected = selected == device.id ? nil : device.id
        } label: {
            HStack {
                Circle().fill(color).frame(width: 10, height: 10)
                VStack(alignment: .leading) {
                    Text(device.name).fontWeight(.medium)
                    let status = device.archived == true ? goalText("Verwijderd","Removed") : device.credentialError == true ? goalText("Toegang ontbreekt","Access unavailable") : (device.offline ? "Offline" : "")
                    let meta = [device.room, status,
                                device.partial ? goalText("Onvolledig","Partial") : ""]
                    Text(meta.filter{ !$0.isEmpty }.joined(separator:" · ")).font(.caption).foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                Text((device.estimated ? "≈ " : "") + measuredPlug(device.value, live: live))
                Image(systemName: selected == device.id ? "chevron.up" : "chevron.down").font(.caption)
            }.frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(.plain)
        if selected == device.id {
            VStack(alignment: .leading, spacing: 10) {
                Text((platforms[device.platform] ?? device.platform) + " · " + measuredPlug(device.watts, live:true))
                if device.value == nil {
                    Text(goalText("Nog geen geldige meting.", "No valid reading yet."))
                }
                if !device.series.isEmpty {
                    let peak = max(0.001,device.series.map(\.value).max() ?? 1)
                    HStack(alignment: .bottom, spacing: 3) {
                        ForEach(device.series, id: \.label) { item in
                            RoundedRectangle(cornerRadius: 3).fill(color)
                                .frame(height: max(1, item.value / peak * 58))
                                .accessibilityLabel(item.label + " · " + measuredPlug(item.value,live:false))
                        }
                    }
                }
                if let cost = device.cost {
                    Text(goalText("Tariefwaarde","At import prices") + " ≈ " + cost.formatted(.currency(code:"EUR")))
                }
                if device.estimated { Text(goalText("Geschat uit vermogen of verdeeld over een meetgat.","Estimated from power readings or spread over a measurement gap.")) }
                if data.editable && device.archived != true {
                    Button(goalText("Apparaat beheren","Manage appliance")) { edit(device) }
                }
            }.font(.subheadline).padding(12).background(.quaternary, in: RoundedRectangle(cornerRadius: 14))
        }
    }
}

private struct PlugWizard: View {
    @Environment(\.dismiss) private var dismiss
    let client: APIClient
    let report: PlugReport
    let editing: PlugReport.Device?
    let saved: (String) -> Void
    @State private var draft: PlugDraft
    @State private var step: Int
    @State private var devices: [PlugReply.Option] = []
    @State private var reading: PlugReply?
    @State private var busy = false
    @State private var error = ""
    @State private var remove = false
    @State private var distinct = false
    private var mixed: Bool { editing == nil && (report.devices + (report.others ?? [])).contains { $0.platform != draft.platform } }
    /// This EMS knows Shelly, purposes, switching and replacing.
    private var extended: Bool { report.others != nil }
    private var replacing: Bool { draft.target != nil }
    @State private var password = ""
    @State private var group = 0

    init(client: APIClient, report: PlugReport, editing: PlugReport.Device?, saved: @escaping (String) -> Void) {
        self.client = client
        self.report = report
        self.editing = editing
        self.saved = saved
        _draft = State(initialValue: PlugDraft(editing))
        _step = State(initialValue: editing == nil ? 0 : 4)
    }

    var body: some View {
        NavigationStack {
            Form {
                if editing == nil {
                    Section {
                        ProgressView(value: Double(step + 1), total: 5)
                    } header: {
                        Text(goalText("Stap ","Step ") + "\(step + 1) / 5")
                    }
                }
                switch step {
                case 0: sources
                case 1: choices
                case 2: check
                case 3: categories
                default: details
                }
                if busy { ProgressView() }
                if !error.isEmpty { Text(error).foregroundStyle(.secondary) }
            }
            .disabled(busy)
            .interactiveDismissDisabled(busy)
            .navigationTitle(editing?.name ?? "Smart plug")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(goalText("Annuleer","Cancel")) { dismiss() }.disabled(busy)
                }
                if step > 0 && (editing == nil || replacing) {
                    ToolbarItem(placement: .primaryAction) {
                        Button(goalText("Terug","Back")) { error = ""; password = ""; step -= 1 }.disabled(busy)
                    }
                }
            }
        }.interactiveDismissDisabled(busy)
    }

    private var sources: some View {
        Section {
            ForEach((extended ? ["shelly"] : []) + ["homewizard","matter","ha"], id: \.self) { platform in
                Button {
                    draft.platform = platform
                    send("discover")
                } label: {
                    VStack(alignment:.leading) {
                        Text(platforms[platform] ?? platform)
                        Text(hint(platform)).font(.footnote).foregroundStyle(.secondary)
                    }.frame(minHeight: 44)
                }
            }
        } header: { Text(goalText("Hoe wil je verbinden?","How do you want to connect?")) }
          footer: { Text(goalText("EMS schakelt nooit zelf. Kies één bron per stekker.",
                                  "EMS never switches by itself. Choose one source per plug.")) }
    }

    private func hint(_ platform: String) -> String {
        switch platform {
        case "shelly": goalText("Gen2 en nieuwer, zoals de Plug S Gen3","Gen2 and newer, such as the Plug S Gen3")
        case "matter": goalText("Aqara via lokale Matter Server","Aqara via local Matter Server")
        case "ha": goalText("Kies één bestaande sensor per stekker","Choose one existing sensor per plug")
        default: goalText("Energy Socket op je thuisnetwerk","Energy Socket on your network")
        }
    }

    private var choices: some View {
        Section(platforms[draft.platform] ?? draft.platform) {
            if devices.isEmpty { Text(goalText("Geen stekkers gevonden.","No plugs found.")) }
            ForEach(devices) { device in
                Button {
                    draft.id = device.id
                    send("check")
                } label: {
                    VStack(alignment:.leading) {
                        Text(device.name)
                        Text(status(device)).font(.footnote).foregroundStyle(.secondary)
                    }
                }.disabled(!device.usable || (replacing && device.linked == draft.target ? false : device.used))
            }
            Button(goalText("Opnieuw zoeken","Search again")) { send("discover") }
        }
    }

    private func status(_ option: PlugReply.Option) -> String {
        if replacing && option.linked == draft.target { return goalText("Deze stekker","This plug") }
        if option.used { return goalText("Al gekoppeld","Already paired") }
        if !option.usable { return goalText("Geen energiemeting","No energy readings") }
        if let watts = option.watts { return measuredPlug(watts,live:true) }
        if let kwh = option.kwh { return measuredPlug(kwh,live:false) }
        return goalText("Toegang vragen","Request access")
    }

    private var check: some View {
        Section(devices.first { $0.id == draft.id }?.name ?? "Smart plug") {
            if reading?.password == true {
                SecureField(goalText("Wachtwoord uit de Shelly-app","Password from the Shelly app"), text: $password)
                    .textContentType(.oneTimeCode)
                Button(goalText("Verbinden","Connect")) { send("check") }.disabled(password.isEmpty)
            } else if reading?.confirm == true {
                Text(goalText("Druk op de knop van de Energy Socket en controleer binnen 30 seconden opnieuw.",
                              "Press the Energy Socket button, then check again within 30 seconds."))
                Button(goalText("Bevestiging controleren","Check approval")) { send("check") }
            } else {
                LabeledContent(goalText("Vermogen","Power"), value: measuredPlug(reading?.watts,live:true))
                if let kwh = reading?.kwh {
                    LabeledContent(goalText("Teller","Meter"),value:measuredPlug(kwh,live:false))
                } else {
                    Text(goalText("kWh wordt geschat uit vermogen.","kWh will be estimated from power."))
                }
                if replacing {
                    Button(goalText("Koppelen en geschiedenis houden","Link and keep history")) { send("relink") }
                } else {
                    Button(goalText("Kies het apparaat","Choose appliance")) { step = 3 }
                }
            }
        }
    }

    private var categories: some View {
        Section(goalText("Wat is er aangesloten?","What is plugged in?")) {
            Picker(goalText("Categorie","Category"),selection:$group) {
                Text(goalText("Keuken","Kitchen")).tag(0)
                Text(goalText("Was & huis","Laundry & home")).tag(1)
                Text(goalText("Wonen & werk","Living & work")).tag(2)
                Text(goalText("Klimaat & tuin","Climate & garden")).tag(3)
            }
            ForEach(Array(report.kinds.enumerated()), id: \.element.id) { index, kind in
                if index / 7 == group || kind.id == "other" {
                    Button(goalText(kind.nl,kind.en)) {
                        draft.kind = kind.id
                        draft.name = kind.id == "other" ? "" : goalText(kind.nl,kind.en)
                        step = 4
                    }
                }
            }
        }
    }

    private var details: some View {
        Section {
            TextField(goalText("Naam","Name"),text:$draft.name)
            TextField(goalText("Ruimte","Room"),text:$draft.room)
            if !report.parents.isEmpty {
                Picker(goalText("Gemeten door","Measured by"),selection:$draft.parent) {
                    Text(goalText("Huis","Home")).tag("")
                    ForEach(report.parents) { Text($0.name).tag($0.id) }
                }
            }
            if extended {
                Picker(goalText("Wat meet deze stekker?","What does this plug measure?"),
                       selection: Binding(get: { draft.purpose ?? "appliance" }, set: { draft.purpose = $0 })) {
                    Text(goalText("Een apparaat","An appliance")).tag("appliance")
                    Text(goalText("Het laden van de auto","Charging the car")).tag("car")
                    Text(goalText("Zonnepanelen","Solar panels")).tag("solar")
                }
                Toggle(goalText("In EMS aan en uit kunnen zetten","Allow switching on and off in EMS"),
                       isOn: Binding(get: { draft.switching ?? false }, set: { draft.switching = $0 }))
            }
            if mixed {
                Toggle(goalText("Deze stekker is niet al via een ander platform gekoppeld.",
                                "This plug isn't linked through another platform."), isOn: $distinct)
            }
            Button(goalText("Opslaan","Save")) { send(editing == nil ? "save" : "edit") }
                .disabled(draft.name.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty ||
                          draft.name.count > 40 || draft.room.count > 40 || (mixed && !distinct))
            if let editing {
                if extended {
                    Button(goalText("Opnieuw koppelen of vervangen","Link again or replace")) {
                        draft.target = editing.id
                        step = 0
                    }
                }
                Button(goalText("Verwijderen","Remove"),role:.destructive) { remove = true }
                    .confirmationDialog(goalText("Wat doen we met de meetgeschiedenis?",
                                                 "What about the measurement history?"),isPresented:$remove,titleVisibility:.visible) {
                        if extended {
                            Button(goalText("Stekker weg, geschiedenis houden","Remove plug, keep history")) {
                                send("remove", keepingHistory: true)
                            }
                        }
                        Button(goalText("Alles verwijderen","Remove everything"), role:.destructive) { send("remove") }
                    }
            }
        } footer: {
            Text(goalText("De meting telt één keer mee. Auto en zonnepanelen tellen niet als apparaat.",
                          "This reading counts once. A car or solar panels do not count as an appliance."))
        }
    }

    private func send(_ action: String, keepingHistory: Bool = false) {
        guard !busy else { return }
        busy = true
        error = ""
        draft.action = action
        draft.password = action == "check" && !password.isEmpty ? password : nil
        draft.keep_history = keepingHistory ? true : nil
        Task {
            defer { busy = false }
            do {
                let result = try await client.updatePlug(draft)
                switch action {
                case "discover": distinct = false; devices = result.options ?? []; step = 1
                case "check" where result.options != nil:
                    password = ""
                    devices = result.options ?? []
                    step = 1
                case "check":
                    reading = result
                    if result.password != true { password = "" }
                    step = 2
                default: saved(result.restartRequired == true ? "restart" : action); dismiss()
                }
            } catch APIClientError.httpStatus(409) {
                self.error = goalText("Deze keuze is verlopen of al gekoppeld. Zoek opnieuw.",
                                      "Expired or already paired. Search again.")
            } catch {
                self.error = goalText("Controleer de verbinding en probeer opnieuw.",
                                      "Check the connection and try again.")
                if action == "discover" && draft.platform == "matter" {
                    self.error += goalText(" Deel de stekker eerst met Matter Server op de EMS-host.",
                                           " First share the plug with Matter Server on the EMS host.")
                }
            }
        }
    }
}
