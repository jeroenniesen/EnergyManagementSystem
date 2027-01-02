import SwiftUI
import EMSControlCore

private func say(_ words: DeviceOverview.Words) -> String { goalText(words.nl, words.en) }

/// Watts below 1000, kilowatts from there, as on the dashboard.
func wattText(_ watts: Double) -> String {
    let large = abs(watts) >= 1000
    return (large ? watts / 1000 : watts).formatted(.number.precision(.fractionLength(0...(large ? 2 : 0))))
        + (large ? " kW" : " W")
}

private func reading(_ entity: DeviceOverview.Entity, kind: String) -> String {
    if let text = entity.text { return say(text) }
    guard let value = entity.value else { return "—" }
    let watts = entity.unit == "W"
    let whole = ["W", "V", "%", "var", "VA", "dBm", "h", "km"].contains(entity.unit)
    let direction = entity.key == "power" ? PowerDirection(kind: kind, watts: value) : nil
    let amount = direction == nil ? value : abs(value)
    let number = watts ? wattText(amount) : amount.formatted(.number.precision(.fractionLength(0...(whole ? 0 : 2))))
    let unit = watts || entity.unit.isEmpty ? "" : (entity.unit == "%" ? "%" : " " + entity.unit)
    let way: String
    switch direction {
    case .importing: way = goalText("Afname ", "Importing ")
    case .exporting: way = goalText("Teruglevering ", "Exporting ")
    case .charging: way = goalText("Laadt ", "Charging ")
    case .discharging: way = goalText("Ontlaadt ", "Discharging ")
    case nil: way = ""
    }
    return way + (entity.estimated ? "≈ " : "") + number + unit
}

/// Every device EMS reads, with its latest readings. Away from home this is read-only.
struct DeviceOverviewView: View {
    @Environment(DashboardStore.self) private var store
    @State private var overview: DeviceOverview?
    @State private var failed = false
    @State private var revision = 0

    var body: some View {
        List {
            if let overview, !store.demoSessionActive {
                ForEach(overview.sourceChanges ?? []) { change in
                    SourceChangeSection(change: change)
                }
                devices(overview.devices.filter { !$0.isSmall }, title: goalText("Energie in huis", "Home energy"))
                devices(overview.devices.filter(\.isSmall),
                        title: goalText("Stekkers en apparaten", "Plugs and appliances"))
                Section {
                    if overview.editable, let client = store.installationReadClient {
                        PlugManager(client: client, plug: nil) { revision += 1 }
                    }
                } footer: {
                    if failed {
                        Text(goalText("Bijwerken mislukt. Je ziet de laatste meting.",
                                      "Refresh failed. Showing the last reading."))
                    } else if overview.demo {
                        Text(goalText("Dit zijn voorbeeldgegevens.", "This is sample data."))
                    } else if overview.appliancesPending {
                        Text(goalText("Je slimme apparaten verschijnen zodra EMS ze heeft uitgelezen.",
                                      "Your smart appliances appear once EMS has read them."))
                    }
                }
            } else if store.demoSessionActive {
                Text(goalText("Verbind met je eigen EMS om je apparaten te zien.",
                              "Connect to your own EMS to see your devices."))
            } else if failed {
                Button(goalText("Opnieuw proberen", "Try again")) { revision += 1 }
            } else {
                ProgressView()
            }
        }
        .navigationTitle(goalText("Alle apparaten", "All devices"))
        .navigationBarTitleDisplayMode(.inline)
        .task(id: "\(store.connectionRevision)-\(revision)") {
            guard let client = store.client, !store.demoSessionActive else { overview = nil; return }
            repeat {
                do {
                    let result = try await client.deviceOverview()
                    guard !Task.isCancelled else { return }
                    overview = result
                    failed = false
                } catch {
                    guard !Task.isCancelled else { return }
                    failed = true
                }
                try? await Task.sleep(for: .seconds(30))
            } while !Task.isCancelled
        }
        .onChange(of: store.connectionRevision) { _, _ in overview = nil }
    }

    @ViewBuilder private func devices(_ list: [DeviceOverview.Device], title: String) -> some View {
        if !list.isEmpty {
            Section(title) {
                ForEach(list) { device in
                    NavigationLink {
                        DeviceDetail(id: device.id, overview: $overview, changed: { revision += 1 })
                    } label: { row(device) }
                }
            }
        }
    }

    private func row(_ device: DeviceOverview.Device) -> some View {
        Label {
            VStack(alignment: .leading, spacing: 4) {
                Text(say(device.name)).fontWeight(.medium)
                let about = [device.brand, device.room, purpose(device)].filter { !$0.isEmpty }
                if !about.isEmpty {
                    Text(about.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                }
                let trouble = status(device)
                if !trouble.isEmpty { Text(trouble).font(.caption.weight(.semibold)).foregroundStyle(.orange) }
                let values = device.summary.map { reading($0, kind: device.kind) }
                Text(values.isEmpty ? "—" : values.joined(separator: " · ")).font(.subheadline).monospacedDigit()
            }
        } icon: {
            Image(systemName: symbol(device.kind)).accessibilityHidden(true)
        }.frame(minHeight: 44)
    }

    private func symbol(_ kind: String) -> String {
        switch kind {
        case "grid": "gauge.with.dots.needle.67percent"
        case "solar": "sun.max"
        case "battery": "battery.75percent"
        case "charger": "ev.charger"
        case "car-meter": "chart.bar"
        case "car": "car"
        default: "powerplug"
        }
    }

    private func purpose(_ device: DeviceOverview.Device) -> String {
        switch device.purpose {
        case "solar": goalText("Zonnepanelen", "Solar panels")
        case "car": goalText("Auto", "Car")
        default: ""
        }
    }

    private func status(_ device: DeviceOverview.Device) -> String {
        if device.accessLost == true { return goalText("Toegang ontbreekt", "Access unavailable") }
        switch device.state {
        case "missing": return goalText("Geen meting", "No reading")
        case "stale":
            guard let at = device.lastReading else { return goalText("Verouderd", "Outdated") }
            return goalText("Laatste meting ", "Last reading ")
                + at.formatted(.dateTime.weekday(.abbreviated).hour().minute())
        default: return ""
        }
    }
}

private struct SourceChangeSection: View {
    let change: DeviceOverview.SourceChange

    private func names(_ sources: [DeviceOverview.Words]) -> String {
        sources.isEmpty ? "—" : sources.map(say).joined(separator: " + ")
    }

    var body: some View {
        Section(change.role == "solar" ? goalText("Zon", "Solar") : goalText("Autoladen", "Car charging")) {
            LabeledContent(goalText("Nu in gebruik", "In use"), value: names(change.active))
            LabeledContent(goalText("Na herstart", "After restart"), value: names(change.saved))
        }
    }
}

private struct DeviceDetail: View {
    @Environment(DashboardStore.self) private var store
    let id: String
    @Binding var overview: DeviceOverview?
    let changed: () -> Void
    @State private var busy = false
    @State private var note = ""
    @State private var turningOff: DeviceOverview.Action?
    @State private var risky: DeviceOverview.Setting?

    private var device: DeviceOverview.Device? { overview?.devices.first { $0.id == id } }

    var body: some View {
        List {
            if let device {
                if device.accessLost == true {
                    Section {
                        Text(goalText("Het wachtwoord of token klopt niet meer. Koppel de stekker opnieuw. Je geschiedenis blijft.",
                                      "The password or token no longer works. Link the plug again. Your history stays."))
                        if overview?.editable == true, let plug = device.plug,
                           let client = store.installationReadClient {
                            PlugManager(client: client, plug: plug, relinking: true, changed: changed)
                        }
                    }
                }
                Section { rows(device.main, kind: device.kind) }
                ForEach(device.parts) { part in
                    Section(say(part.name)) { rows(part.entities, kind: part.kind) }
                }
                if overview?.editable == true, let plug = device.plug, let client = store.installationReadClient {
                    controls(device, plug: plug, client: client)
                }
                if overview?.editable == true, let plug = device.plug, let client = store.installationReadClient {
                    Section { PlugManager(client: client, plug: plug, changed: changed) }
                }
                if !device.more.isEmpty || !device.model.isEmpty {
                    Section {
                        DisclosureGroup(goalText("Meer gegevens", "More data")) {
                            if !device.model.isEmpty {
                                LabeledContent(goalText("Model", "Model"), value: device.model)
                            }
                            rows(device.more, kind: device.kind)
                        }
                    } footer: {
                        Text(goalText("EMS rekent hier niet mee.", "EMS does not calculate with these."))
                    }
                }
            } else {
                Text(goalText("Dit apparaat is niet meer gekoppeld.", "This device is no longer linked."))
            }
        }
        .navigationTitle(device.map { say($0.name) } ?? "")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func rows(_ entities: [DeviceOverview.Entity], kind: String) -> some View {
        ForEach(entities) { entity in
            LabeledContent(say(entity.name), value: reading(entity, kind: kind)).monospacedDigit()
        }
    }

    @ViewBuilder private func controls(_ device: DeviceOverview.Device, plug: String,
                                       client: APIClient) -> some View {
        if !device.settings.isEmpty || !device.actions.isEmpty {
            Section {
                if let on = device.isOn {
                    Text(on ? goalText("Staat aan", "Is on") : goalText("Staat uit", "Is off")).fontWeight(.semibold)
                }
                ForEach(device.offered) { action in
                    Button(say(action.name), role: action.confirm ? .destructive : nil) {
                        if action.confirm { turningOff = action } else {
                            send(PlugCommand(id: plug, action: action.key, confirm: false), client)
                        }
                    }.disabled(busy)
                }
                if !device.settings.isEmpty {
                    Text(goalText("Instellingen in het apparaat", "Settings in the device")).fontWeight(.semibold)
                }
                ForEach(device.settings) { setting in
                    Picker(say(setting.name), selection: Binding(
                        get: { setting.value },
                        set: { value in
                            guard value != setting.value else { return }
                            if setting.confirm == value {
                                risky = setting
                            } else {
                                send(PlugCommand(id: plug, setting: setting.key, value: value, confirm: false), client)
                            }
                        }
                    )) {
                        ForEach(setting.options) { Text(say($0.name)).tag($0.key) }
                    }.disabled(busy || !setting.allowed)
                }
                if busy { ProgressView() }
                if !note.isEmpty { Text(note).foregroundStyle(.orange) }
            } footer: {
                if device.actions.contains(where: { !$0.allowed }) || device.settings.contains(where: { !$0.allowed }) {
                    Text(goalText("Schakelen staat uit. Je zet het aan bij Stekker beheren.",
                                  "Switching is off. Turn it on under Manage plug."))
                }
            }
            .confirmationDialog(
                goalText("\(say(device.name)) uitzetten? Alles op deze stekker valt uit.",
                         "Turn off \(say(device.name))? Everything on this plug loses power."),
                isPresented: Binding(get: { turningOff != nil }, set: { if !$0 { turningOff = nil } }),
                titleVisibility: .visible, presenting: turningOff
            ) { action in
                Button(say(action.name), role: .destructive) {
                    send(PlugCommand(id: plug, action: action.key, confirm: true), client)
                }
            }
            .confirmationDialog(
                risky?.key == "switch_lock"
                    ? goalText("De stekker gaat dan aan en kan niet meer uit.",
                               "The plug then turns on and cannot be turned off.")
                    : goalText("Na een stroomstoring blijft dit apparaat dan uit.",
                               "After a power cut this device then stays off."),
                isPresented: Binding(get: { risky != nil }, set: { if !$0 { risky = nil } }),
                titleVisibility: .visible, presenting: risky
            ) { setting in
                Button(goalText("Doorgaan", "Continue"), role: .destructive) {
                    send(PlugCommand(id: plug, setting: setting.key, value: setting.confirm, confirm: true), client)
                }
            }
        }
    }

    /// The same words as the web app.
    private func explain(_ code: String) -> String {
        switch code {
        case "access_denied": goalText("De stekker weigert de toegang. Koppel opnieuw.",
                                       "The plug refused access. Link it again.")
        case "locked": goalText("De stekker is vergrendeld op aan.", "The plug is locked on.")
        case "switching_off": goalText("Schakelen staat uit voor deze stekker.", "Switching is off for this plug.")
        case "local_admin_required": goalText("Meld je thuis aan als beheerder of geef deze iPhone volledig beheer.", "Sign in at home as an administrator or allow full management on this iPhone.")
        default: goalText("Niet gelukt. Probeer opnieuw.", "That did not work. Try again.")
        }
    }

    private func send(_ command: PlugCommand, _ client: APIClient) {
        guard !busy else { return }
        busy = true
        note = ""
        Task {
            defer { busy = false }
            do {
                try await client.runPlug(command)
                if let fresh = try? await client.deviceOverview() { overview = fresh }
            } catch let refusal as PlugRefusal {
                note = explain(refusal.detail)
            } catch is APIClientError {
                note = explain("")
            } catch {
                note = goalText("Geen verbinding met EMS.", "Unable to reach EMS.")
            }
            changed()
        }
    }
}
