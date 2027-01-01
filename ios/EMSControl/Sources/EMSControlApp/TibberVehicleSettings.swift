import EMSControlCore
import Network
import SafariServices
import SwiftUI

private struct VehicleFields: View {
    let report: TibberVehicleStatus.Inventory

    private var history: String {
        var result = goalText("Onbekend", "Unknown")
        if let values = report.resolutions {
            result = values.isEmpty ? goalText("Geen bekende intervallen", "No recognized intervals") : values.joined(separator: ", ")
        }
        if let days = report.retentionDays { result += " · \(days)" + goalText(" dagen", " days") }
        return result
    }

    private var reportText: String? {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        guard let data = try? encoder.encode(report) else { return nil }
        return String(decoding: data, as: UTF8.self)
    }

    var body: some View {
        DisclosureGroup(goalText("Wat deelt Tibber?", "What does Tibber share?")) {
            let age = ["recent": "< 5 min", "current": "5–15 min", "older": "> 15 min"]
            Text(goalText("Laatste controle. Een laadgrens zegt niets over je vertrektijd. EMS gebruikt je eigen rit of weekschema.",
                          "Last check. A charge limit does not give a departure time. EMS uses your trip or weekly schedule."))
            Text(goalText("Contact met de auto", "Vehicle contact") + " · " + (age[report.contact] ?? goalText("Onbekend", "Unknown")))
            ForEach(report.fields.indices, id: \.self) { i in
                let field = report.fields[i]
                Text(verbatim: "\(field.field) · \(field.shape) \(field.unit ?? "") (\(field.group))")
                    .font(.footnote.monospaced()).textSelection(.enabled)
            }
            Text(goalText("Overige velden", "Other fields") + " · \(report.other) (\(report.otherDates) " + goalText("met datumtype)", "date fields)"))
            if !report.missing.isEmpty {
                Text(goalText("Ontbreekt", "Missing") + " · " + report.missing.joined(separator: ", "))
            }
            Text(goalText("Beschikbare historie", "History support") + " · " + history)
            Text(goalText("Alleen veldinformatie en de ouderdom van het contact. Geen accupercentage of identificatie.",
                          "Only field information and contact age. No battery level or identifiers."))
                .foregroundStyle(.secondary)
            if let text = reportText {
                DisclosureGroup(goalText("Veldrapport", "Field report")) {
                    Text(verbatim: text).textSelection(.enabled).font(.caption.monospaced())
                }
            }
        }
        .font(.footnote)
        .fixedSize(horizontal: false, vertical: true)
    }
}

struct LinkedCarAction {
    let open: @MainActor () -> Void
}

extension EnvironmentValues {
    @Entry var openLinkedCar: LinkedCarAction? = nil
}

private struct PairingAction: View {
    let title: String
    let perform: () -> Void

    init(_ title: String, perform: @escaping () -> Void) {
        self.title = title
        self.perform = perform
    }

    private var action: some View {
        Button(action: perform) {
            Text(title).multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, minHeight: 34)
        }
    }

    var body: some View {
        if #available(iOS 26, *) {
            action.buttonStyle(.glassProminent)
        } else {
            action.buttonStyle(.borderedProminent).buttonBorderShape(.capsule)
        }
    }
}

private let callbackAddress = "http://localhost:8080/tibber-return.html"

extension TibberVehicleStatus {
    var currentForTrial: Bool {
        guard status == "current", fresh != false, let date = reportedAt.flatMap(ISOTimestamp.parse) else { return false }
        return (-5...900).contains(Date().timeIntervalSince(date))
    }
}

struct TibberVehicleReading: View {
    let value: TibberVehicleStatus
    var hideConnected = false
    var checkAge = false
    private var current: Bool { checkAge ? value.currentForTrial : value.status == "current" }

    private var message: String {
        switch value.status == "current" && !current ? "older" : value.status {
        case "current": goalText("Verbonden", "Connected")
        case "older": goalText("Je auto kan slapen. EMS wacht op Tibber voor een nieuw plan.",
                              "Your car may be asleep. EMS is waiting for Tibber before planning.")
        case "authorization", "changed": goalText("Controleer de auto en verbind opnieuw.", "Check your car and reconnect.")
        case "offline", "limited": goalText("Tibber tijdelijk onbereikbaar. EMS probeert het opnieuw.",
                                           "Tibber unavailable. EMS will retry.")
        case "unlinked": goalText("Koppel je auto om het accupercentage automatisch te zien.",
                                  "Connect your car to see its battery level automatically.")
        case "invalid": goalText("Controleer de accustand in Tibber.", "Check your battery level in Tibber.")
        case "storage": goalText("Controleer de opslag van EMS.", "Check EMS storage.")
        default: goalText("Wachten op Tibber", "Waiting for Tibber")
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let level = value.pct {
                Text("\(level.formatted())% · \(current ? "Tibber" : goalText("Laatst bekend", "Last known"))")
                    .font(.headline).monospacedDigit()
            }
            if let stamp = value.reportedAt.flatMap(ISOTimestamp.parse) {
                Text(goalText("Tibber-contact", "Tibber contact") + " · " +
                     stamp.formatted(date: .abbreviated, time: .shortened))
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if let estimate = value.estimatedPct {
                Label(goalText("Schatting met Peblar", "Peblar estimate") + " · \(estimate.formatted())%",
                      systemImage: "bolt.car").font(.subheadline)
            }
            if !hideConnected || !current { Text(message).font(.subheadline) }
        }.fixedSize(horizontal: false, vertical: true)
    }
}

// OAuth returns to this phone, not to the EMS host. Listen only on loopback,
// only while the system browser is presented, and only for this random state.
@MainActor
private final class LocalReturn {
    private var listener: NWListener?
    private var peers: [NWConnection] = []
    private var timeout: Task<Void, Never>?

    func stop() {
        timeout?.cancel()
        listener?.cancel()
        listener = nil
        peers.forEach { $0.cancel() }
        peers.removeAll()
    }

    func start(state: String, ready: @escaping @MainActor () -> Void,
               finish: @escaping @MainActor (String?) -> Void) throws {
        stop()
        let settings = NWParameters.tcp
        settings.requiredInterfaceType = .loopback
        let server = try NWListener(using: settings, on: 8080)
        listener = server
        server.stateUpdateHandler = { [weak self, weak server] status in
            Task { @MainActor in
                guard let self, let server, self.listener === server else { return }
                switch status {
                case .ready: ready()
                case .failed: self.stop(); finish(nil)
                default: break
                }
            }
        }
        server.newConnectionHandler = { [weak self, weak server] connection in
            Task { @MainActor in
                guard let self, let server, self.listener === server, self.peers.count < 8,
                      case let .hostPort(host, _) = connection.endpoint,
                      ["127.0.0.1","::1","::ffff:127.0.0.1"].contains(String(describing: host).components(separatedBy: "%")[0])
                else { connection.cancel(); return }
                self.peers.append(connection)
                connection.start(queue: .main)
                self.receive(connection, server, Data(), state, finish)
            }
        }
        server.start(queue: .main)
        timeout = Task { [weak self] in
            try? await Task.sleep(for: .seconds(600))
            if !Task.isCancelled { self?.stop(); finish(nil) }
        }
    }

    private func receive(_ connection: NWConnection, _ server: NWListener, _ buffer: Data, _ state: String,
                         _ finish: @escaping @MainActor (String?) -> Void) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 8192) { [weak self] bytes, _, done, error in
            Task { @MainActor in
                guard let self, self.listener === server, error == nil, let bytes,
                      buffer.count + bytes.count <= 8192 else { connection.cancel(); return }
                let data = buffer + bytes
                let request = String(decoding: data, as: UTF8.self)
                if !done && !request.contains("\r\n\r\n") {
                    self.receive(connection, server, data, state, finish)
                    return
                }
                let lines = request.components(separatedBy: "\r\n")
                let parts = lines[0].split(separator: " ")
                guard parts.count == 3, parts[0] == "GET", parts[1].hasPrefix("/tibber-return.html?"),
                      lines.contains(where: { $0.lowercased() == "host: localhost:8080" }),
                      let url = URLComponents(string: "http://localhost:8080" + parts[1]),
                      url.queryItems?.filter({ $0.name == "state" }).map(\.value) == [state],
                      let result = url.string else { connection.cancel(); return }
                let reply = "HTTP/1.1 200 OK\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Length: 3\r\n\r\nEMS"
                connection.send(content: Data(reply.utf8), completion: .contentProcessed { _ in
                    Task { @MainActor in
                        guard self.listener === server else { return }
                        self.stop()
                        finish(result)
                    }
                })
            }
        }
    }
}

private struct TibberBrowser: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> SFSafariViewController { SFSafariViewController(url: url) }
    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {}
}

struct TibberVehicleSettings: View {
    @Environment(DashboardStore.self) private var store
    let ready: Bool
    @State private var show = false
    @State private var result: TibberVehicleStatus?

    var body: some View {
        if ready {
            if let result { TibberVehicleReading(value: result) }
            Button {
                show = true
            } label: {
                Label(result?.linked == true ? goalText("Beheer Tibber", "Manage Tibber") :
                      goalText("Verbind met Tibber", "Connect Tibber"), systemImage: "car.side")
            }
            .accessibilityIdentifier("tibber.open")
            .sheet(isPresented: $show) {
                VehicleWizard(result: $result)
            }
            .task(id: ready) {
                guard !store.demoSessionActive else { return }
                let revision = store.connectionRevision
                while !Task.isCancelled {
                    if !show, let status = try? await store.installationReadClient?.tibberVehicle("status"),
                       !Task.isCancelled, !show, revision == store.connectionRevision {
                        result = status
                    }
                    do { try await Task.sleep(for: .seconds(60)) } catch { return }
                }
            }
        } else {
            Text(goalText("Zet laadadvies aan en sla op om Tibber te koppelen.",
                          "Enable charging advice and save to connect Tibber.")).font(.footnote)
        }
    }
}

private struct VehicleWizard: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(DashboardStore.self) private var store
    @Binding var result: TibberVehicleStatus?
    @Environment(\.openLinkedCar) private var openLinkedCar
    @Environment(\.dynamicTypeSize) private var typeSize
    private enum SetupStep { case intro, guide, client }
    @State private var step: SetupStep = .intro
    @State private var copied = false
    @State private var installed = false
    @State private var manage = false
    @State private var clientID = ""
    @State private var returnAddress = ""
    @State private var transaction: TibberVehicleStatus?
    @State private var browser: URL?
    @State private var listener = LocalReturn()
    @State private var busy = false
    @State private var reconnect = false
    @State private var confirm = false
    @State private var problem: String?
    @State private var localOnly = false
    @State private var polling = false
    @State private var cancelAfterPoll = false
    @State private var relayLink: URL?
    @State private var retryDiscovery = false
    private var useRelay: Bool { result?.relayCallback != nil && !localOnly }
    private var redirect: String { useRelay ? result?.relayCallback ?? callbackAddress : callbackAddress }
    private var demo: Bool { store.demoSessionActive }

    private func approvalProblem(_ reason: String) -> String {
        switch reason {
        case "client_not_allowed":
            goalText("Tibber staat deze aanmeldmethode niet toe voor deze client. Controleer de registratie in de Tibber Data API.",
                     "Tibber does not allow this sign-in method for this client. Check the registration in the Tibber Data API.")
        case "client_without_secret":
            goalText("Tibber weigerde de aanmelding zonder Client Secret. Vul de Client ID en het Client Secret samen in via de EMS-webinterface.",
                     "Tibber rejected sign-in without a Client Secret. Enter both the Client ID and Client Secret in the EMS web interface.")
        case "client_rejected":
            goalText("EMS heeft het Client Secret meegestuurd. Tibber heeft de aanmelding geweigerd. Controleer of beide gegevens uit dezelfde actieve registratie komen.",
                     "EMS sent the Client Secret. Tibber rejected sign-in. Check that both credentials belong to the same active registration.")
        case "client_auth":
            goalText("Tibber heeft de clientgegevens geweigerd. Vul de Client ID en het bijbehorende Client Secret in via de EMS-webinterface op de Mac mini.",
                     "Tibber rejected the credentials. Enter the Client ID and matching Client Secret in the EMS web interface on the Mac mini.")
        case "permission_missing":
            goalText("Sta leestoegang toe voor profiel, e-mail, woningen en voertuigen en geef offline toegang.",
                     "Allow read access to profile, email, homes and vehicles and enable offline access.")
        case "exchange_failed", "exchange_limited":
            goalText("EMS kon de toestemming niet bevestigen bij Tibber. Wacht enkele minuten en geef opnieuw toestemming.",
                     "EMS could not confirm access with Tibber. Wait a few minutes and approve again.")
        case "denied":
            goalText("Geen toestemming gegeven.", "Access declined.")
        default:
            goalText("Controleer het terugkeeradres en geef opnieuw toestemming bij Tibber.",
                     "Check the redirect URI and approve access again in Tibber.")
        }
    }

    private var closeButton: some View {
        Button(goalText("Sluiten", "Close")) {
            if let flow = transaction?.flow, let client = store.installationReadClient, !demo {
                let old = result?.revision
                Task { _ = try? await client.tibberVehicle("cancel", revision: old, flow: flow) }
            }
            dismiss()
        }
            .disabled(busy).accessibilityIdentifier("tibber.close")
    }

    var body: some View {
        NavigationStack {
            Form {
                if let problem { Text(problem).foregroundStyle(.secondary) }
                if busy && !polling {
                    ProgressView(transaction?.cars == nil ? goalText("Verbinden…", "Connecting…") :
                                    goalText("Eerste accustand controleren…", "Checking first reading…"))
                }
                if transaction?.cars != nil {
                    Section(goalText("3 van 3 · Auto kiezen", "3 of 3 · Select car")) {
                        if let cars = transaction?.cars, cars.count == 1, let car = cars.first {
                            Text(goalText("Is dit jouw auto?", "Is this your car?")).font(.title3.bold())
                            Label(car.name, systemImage: "car.fill").font(.headline)
                            Text(goalText("Na je bevestiging controleert EMS de eerste accustand.",
                                          "EMS will check the first battery reading after you confirm."))
                            PairingAction(goalText("Ja, koppel deze auto", "Yes, connect this car")) { run("select", choice: car.key) }
                                .accessibilityIdentifier("tibber.car")
                        } else {
                            ForEach(transaction?.cars ?? [], id: \.key) { car in
                                Button(car.name) { run("select", choice: car.key) }
                            }
                        }
                        Button(goalText("Ander account gebruiken", "Use another account")) { run("cancel") }
                    }
                } else if retryDiscovery {
                    Section(goalText("Toestemming ontvangen", "Access granted")) {
                        PairingAction(goalText("Opnieuw zoeken", "Find cars again")) { run("discover") }
                        Button(goalText("Ander account gebruiken", "Use another account")) { run("cancel") }
                    }
                } else if transaction?.relay == true {
                    Section(goalText("2 van 3 · Toestemming", "2 of 3 · Approval")) {
                        Label(goalText("Controlecode", "Verification code"), systemImage: "checkmark.shield")
                        Text(transaction?.check ?? "").font(.title.monospacedDigit()).textSelection(.enabled)
                        if let url = relayLink {
                            Text(goalText("Ga alleen verder als je op het volgende scherm dezelfde code ziet. Geef daarna bij Tibber toestemming.",
                                          "Continue only if the next screen shows the same code. Then approve access in Tibber."))
                            PairingAction(goalText("Controleer de code", "Check the code")) {
                                browser = url
                                relayLink = nil
                                polling = true
                            }
                        } else if polling {
                            ProgressView(goalText("Wachten op Tibber…", "Waiting for Tibber…"))
                            Text(goalText("Na toestemming zoekt EMS je auto automatisch. Houd dit scherm open.",
                                          "EMS will find your car automatically after approval. Keep this screen open."))
                        } else {
                            Button(goalText("Opnieuw controleren", "Check again")) { polling = true }
                        }
                        Button(goalText("Koppeling annuleren", "Cancel pairing")) { run("cancel") }
                    }
                } else if let result, result.resumeFlow != nil, !reconnect {
                    Section {
                        Text(result.check == nil ? goalText("Toestemming ontvangen", "Access granted") :
                            goalText("Je hebt een koppeling gestart.", "You started connecting a car."))
                        if let check = result.check {
                            Text(check).font(.title.monospacedDigit())
                            Text(goalText("Geef toestemming in het eerder geopende scherm. Is dat scherm weg? Annuleer deze poging en begin opnieuw.",
                                          "Approve in the original window. If you closed it before approval, cancel this attempt and start again."))
                        }
                        PairingAction(goalText("Verder met koppelen", "Resume pairing")) {
                            run(result.check == nil ? "discover" : "poll")
                        }
                        Button(goalText("Poging annuleren", "Cancel attempt")) { run("cancel") }
                    }
                } else if let result, result.linked == true, !reconnect {
                    connection(result)
                } else if demo || result != nil {
                    setup
                } else if !busy {
                    Button(goalText("Opnieuw proberen", "Try again")) { run("status") }
                }
                // A compact sheet can hide the navigation bar at accessibility sizes.
                if typeSize.isAccessibilitySize { Section { closeButton } }
            }
            .disabled(busy && !polling)
            .navigationTitle("Tibber").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    if !typeSize.isAccessibilitySize { closeButton }
                }
            }
        }
        .task { if !demo { run("status") } }
        .task(id: polling) {
            while polling && !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(3)) } catch { return }
                if !busy && polling && !Task.isCancelled { run("poll") }
            }
        }
        .interactiveDismissDisabled(busy || transaction != nil)
        .onDisappear { listener.stop() }
        .sheet(isPresented: Binding(get: { browser != nil }, set: { if !$0 { browser = nil; listener.stop() } })) {
            if let browser { TibberBrowser(url: browser).ignoresSafeArea() }
        }
    }

    @ViewBuilder private var setup: some View {
        if transaction?.url != nil && browser == nil {
            Section(goalText("2 van 3 · Toestemming", "2 of 3 · Approval")) {
                Text(goalText("Is de terugkeerpagina niet geopend? Plak het volledige adres met code en state alleen hier.",
                              "If the return page failed, paste the complete address including code and state here only."))
                SecureField(goalText("Terugkeeradres", "Return URL"), text: $returnAddress)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                PairingAction(goalText("Auto’s ophalen", "Find cars")) {
                    run("exchange", callback: returnAddress.trimmingCharacters(in: .whitespacesAndNewlines))
                    returnAddress = ""
                }.disabled(returnAddress.isEmpty)
                Button(goalText("Opnieuw toestemming geven", "Approve again")) { run("cancel") }
            }
        } else {
            Section(goalText("1 van 3 · Eenmalig instellen", "1 of 3 · One-time setup")) {
                if step == .intro {
                    Text(goalText("Heb je al een client-ID voor EMS?", "Already have a client ID for EMS?")).font(.title3.bold())
                    Text(goalText("Tibber geeft je deze code wanneer je EMS aanmeldt. EMS leest de accustand. Tibber blijft het laden regelen.",
                                  "Tibber provides this ID when you register EMS. EMS reads the battery level. Tibber still schedules charging."))
                    PairingAction(goalText("Help me aan een client-ID", "Help me get a client ID")) { step = .guide }
                        .accessibilityIdentifier("tibber.guide")
                    Button(goalText("Ik heb al een client-ID", "I already have a client ID")) { step = .client }
                        .accessibilityIdentifier("tibber.existing")
                } else {
                    if step == .guide {
                        Text(goalText("Meld EMS aan bij Tibber", "Register EMS with Tibber")).font(.title3.bold())
                        Text(goalText("Maak bij Tibber een client met de naam EMS. Gebruik dit exacte terugkeeradres.",
                                      "Create a client named EMS in Tibber. Use this exact redirect URI."))
                    } else {
                        Text(goalText("Controleer het adres bij Tibber", "Check the redirect URI in Tibber")).font(.headline)
                    }
                    Text(redirect).font(.footnote.monospaced()).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    Button(copied ? goalText("Adres gekopieerd", "Address copied") : goalText("Kopieer adres", "Copy address")) {
                        UIPasteboard.general.string = redirect
                        copied = true
                    }
                    Text(goalText("Sta leestoegang toe voor je account, profiel, e-mail, woningen en voertuigen. Met offline toegang kan EMS de accustand ook later bijwerken.",
                                  "Allow read access to your account, profile, email, homes and vehicles. Offline access lets EMS update the battery level later."))
                    if !demo {
                        Link(goalText("Beheer clients bij Tibber ↗", "Manage clients in Tibber ↗"),
                             destination: URL(string: "https://data-api.tibber.com/clients/manage/")!)
                    }
                    if step == .guide {
                        PairingAction(goalText("Ik heb mijn client-ID", "I have my client ID")) { step = .client }
                    } else if demo {
                        PairingAction(goalText("Simuleer toestemming","Simulate approval")) { run("begin") }
                            .accessibilityIdentifier("tibber.allow")
                    } else {
                        Text(goalText("Heb je een Client Secret? Vul beide gegevens in via de EMS-webinterface. Gebruik thuis het lokale adres van je Mac mini of open op de Mini zelf het adres hieronder. Laat het terugkeeradres bij Tibber ongewijzigd.",
                                      "Have a Client Secret? Enter both credentials in the EMS web interface. At home, use your Mac mini’s local address or open the address below on the Mini itself. Keep the Tibber redirect URI unchanged."))
                        Text(verbatim: "http://localhost:8080/#manage/settings/ev")
                            .font(.footnote.monospaced()).textSelection(.enabled)
                        DisclosureGroup(goalText("Mijn client werkt zonder geheim", "My client works without a secret")) {
                            TextField("Client ID", text: $clientID)
                                .autocorrectionDisabled().textInputAutocapitalization(.never)
                            PairingAction(useRelay ? goalText("Ga verder", "Continue") : goalText("Geef toestemming bij Tibber", "Allow access in Tibber")) { run("begin") }
                                .disabled(clientID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        }
                    }
                    Button(goalText("Terug", "Back")) { step = .intro; problem = nil }
                }
            }
            if result?.relayCallback != nil && !demo {
                Section {
                    DisclosureGroup(goalText("Andere koppelmethode", "Other connection method")) {
                        Toggle(goalText("Mijn client gebruikt localhost", "My client uses localhost"), isOn: $localOnly)
                            .onChange(of: localOnly) { copied = false; problem = nil }
                        Text(goalText("Gebruik dit alleen voor een eerder geregistreerd localhost-adres.",
                                      "Use this only for an existing localhost redirect URI.")).font(.footnote)
                    }
                }
            }
        }
    }

    @ViewBuilder private func connection(_ value: TibberVehicleStatus) -> some View {
        Section {
            if installed || value.status == "current" {
                Label(goalText("Verbonden met Tibber", "Connected to Tibber"), systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.tint)
            }
            if let name = value.name { Text(name).font(.headline).accessibilityIdentifier("tibber.connected") }
            TibberVehicleReading(value: value, hideConnected: true)
            if let pct = value.pct {
                ProgressView(value: pct, total: 100).accessibilityLabel(goalText("Accustand", "Battery level"))
            }
            if let checked = value.checkedAt.flatMap(ISOTimestamp.parse) {
                Text(goalText("Gecontroleerd", "Checked") + " · " + checked.formatted(date: .abbreviated, time: .shortened)).font(.footnote)
            }
            if installed {
                Text(goalText("EMS werkt je accustand automatisch bij. Tibber blijft het laden regelen.",
                              "EMS updates your battery level automatically. Tibber still schedules charging."))
                PairingAction(openLinkedCar == nil ? goalText("Gereed", "Done") : goalText("Bekijk mijn auto", "View my car")) {
                    dismiss()
                    openLinkedCar?.open()
                }
            }
            if let report = value.diagnostics { VehicleFields(report: report) }
            DisclosureGroup(goalText("Verbinding beheren", "Manage connection"), isExpanded: $manage) {
                Button(goalText("Controleer verbinding", "Check connection")) { run("check") }
                if value.managed != true {
                    Button(goalText("Opnieuw verbinden", "Reconnect")) { reconnect = true; installed = false; step = .intro }
                    Button(goalText("Ontkoppel", "Disconnect"), role: .destructive) { confirm = true }
                        .confirmationDialog(goalText("EMS stopt met uitlezen. Trek voor volledige intrekking ook de toestemming bij Tibber in. Slim laden blijft actief.",
                                                     "EMS stops reading. To revoke access fully, also remove permission in Tibber. Smart charging stays active."), isPresented: $confirm, titleVisibility: .visible) {
                            Button(goalText("Ontkoppel", "Disconnect"), role: .destructive) { run("disconnect") }
                        }
                }
            }
        }
    }


    private func run(_ action: String, callback: String? = nil, choice: String? = nil) {
        if demo {
            let cars = #"{"cars":[{"name":"Tesla Model Y","key":"demo"}]}"#
            let linked = #"{"name":"Tesla Model Y","status":"current","linked":true,"pct":68,"fresh":true}"#
            if action == "begin" {
                transaction = try? JSONDecoder().decode(TibberVehicleStatus.self, from: Data(cars.utf8))
            } else if action == "cancel" {
                transaction = nil
                step = .intro
            } else {
                installed = action == "select"
                transaction = nil
                result = action == "disconnect" ? nil :
                    try? JSONDecoder().decode(TibberVehicleStatus.self, from: Data(linked.utf8))
                reconnect = false
            }
            return
        }
        if action == "cancel", busy, polling {
            polling = false
            cancelAfterPoll = true
            return
        }
        guard !busy, let client = store.installationReadClient else { return }
        let handle = transaction?.flow ?? result?.resumeFlow
        if action == "poll" { polling = true }
        busy = true
        problem = nil
        let revision = store.connectionRevision
        Task { @MainActor in
            defer {
                busy = false
                if cancelAfterPoll {
                    cancelAfterPoll = false
                    if revision == store.connectionRevision { run("cancel") }
                }
            }
            do {
                let response = try await client.tibberVehicle(action, revision: result?.revision, flow: handle,
                    clientID: action == "begin" ? clientID.trimmingCharacters(in: .whitespacesAndNewlines) : nil,
                    callback: callback, choice: choice, via: action == "begin" && useRelay ? "relay" : nil)
                guard revision == store.connectionRevision else { return }
                guard action != "poll" || (polling && handle == response.flow) else { return }
                if response.waiting == true {
                    if transaction == nil { transaction = response }
                    return
                }
                polling = false
                retryDiscovery = false
                if action == "begin", response.relay == true {
                    guard useRelay, let link = response.url, let url = URL(string: link),
                          url.scheme == "https", url.host == "relay.smart-energy-manager.com",
                          url.user == nil, url.password == nil, url.port == nil,
                          url.path == "/v1/tibber/start", response.flow != nil, let check = response.check,
                          check.utf8.count == 6, check.utf8.allSatisfy({ (48...57).contains($0) }) else { throw URLError(.badURL) }
                    listener.stop()
                    transaction = response
                    relayLink = url
                } else if action == "begin" {
                    guard let link = response.url, let url = URL(string: link), url.scheme == "https",
                          url.host == "thewall.tibber.com", url.path == "/connect/authorize",
                          url.user == nil, url.password == nil, url.port == nil,
                          let state = URLComponents(url: url, resolvingAgainstBaseURL: false)?
                            .queryItems?.first(where: { $0.name == "state" })?.value else { throw URLError(.badURL) }
                    returnAddress = ""
                    transaction = response
                    try listener.start(state: state) {
                        browser = url
                    } finish: { address in
                        browser = nil
                        if let address { run("exchange", callback: address) }
                        else { problem = goalText("Probeer opnieuw of gebruik de lokale webinterface.", "Try again or use the local web interface.") }
                    }
                } else if ["exchange", "discover", "poll"].contains(action) {
                    browser = nil
                    transaction = response
                } else {
                    transaction = nil
                    result = response
                    if action == "status", let status = response.status {
                        manage = ["authorization", "changed", "invalid", "storage", "offline", "limited"].contains(status)
                    }
                    reconnect = false
                    if let reason = response.resumeError {
                        problem = approvalProblem(reason)
                        reconnect = true
                        step = .client
                    }
                    if action == "cancel" {
                        step = .client
                        relayLink = nil
                        listener.stop()
                        returnAddress = ""
                    }
                    if ["select", "check", "disconnect"].contains(action) {
                        installed = action == "select"
                        manage = action == "check"
                        await store.refresh()
                    }
                }
            } catch {
                guard revision == store.connectionRevision else { return }
                if action == "poll" {
                    guard polling else { return }
                    polling = false
                    browser = nil
                }
                if action == "begin", transaction?.url != nil {
                    transaction = nil
                    problem = goalText("Kan Tibber hier niet openen. Gebruik de lokale EMS-webinterface.", "Cannot open Tibber here. Use the local EMS web interface.")
                } else if let issue = error as? VehicleLinkError {
                    switch issue.detail {
                    case "invalid_callback", "wrong_session":
                        problem = goalText("Kopieer het volledige adres met code en state van deze poging.",
                                           "Copy the full address with code and state from this attempt.")
                    case "no_car", "no_home", "discovery_offline", "discovery_limited", "discovery_invalid":
                        retryDiscovery = true
                        problem = issue.detail == "no_car" || issue.detail == "no_home"
                            ? goalText("Controleer je woning en je auto in Tibber en zoek opnieuw.",
                                       "Check your home and car in Tibber, then search again.")
                            : goalText("Tibber gaf geen lijst terug. Probeer het straks opnieuw.",
                                       "Tibber did not return a list. Try again shortly.")
                    case "relay_limited":
                        problem = goalText("Te veel koppelpogingen. Probeer het over tien minuten opnieuw.",
                                           "Too many connection attempts. Try again in ten minutes.")
                    case "relay_unavailable":
                        problem = goalText("De relay is niet bereikbaar. Probeer het later of gebruik localhost.",
                                           "Relay unavailable. Try later or use localhost.")
                    case "permission_missing", "consent_failed", "exchange_failed", "exchange_limited", "client_auth", "invalid_grant",
                         "client_without_secret", "client_rejected", "client_not_allowed":
                        transaction = nil
                        retryDiscovery = false
                        step = .client
                        reconnect = true
                        problem = approvalProblem(issue.detail)
                    case "expired", "changed":
                        retryDiscovery = false
                        transaction = nil
                        let latest = try? await client.tibberVehicle("status")
                        guard revision == store.connectionRevision else { return }
                        result = latest
                        reconnect = action != "cancel" && latest != nil && latest?.resumeFlow == nil
                        step = .client
                        problem = goalText("Deze poging is verlopen of gewijzigd. Controleer je client-ID en geef opnieuw toestemming.",
                                           "This attempt expired or changed. Check your client ID and approve again.")
                    case "busy", "limited", "offline":
                        problem = goalText("Verbinding tijdelijk niet beschikbaar. Probeer het straks opnieuw.", "Temporarily unavailable. Try again shortly.")
                    case "no_reading", "wrong_car":
                        problem = goalText("Controleer of je de auto en accustand in Tibber ziet.", "Check that your car and battery level appear in Tibber.")
                    case "storage":
                        problem = goalText("Controleer de opslag van EMS.", "Check EMS storage.")
                    case "denied":
                        transaction = nil
                        reconnect = true
                        step = .client
                        problem = goalText("Geen toestemming gegeven. Je instellingen zijn behouden.", "Permission declined. Your settings are unchanged.")
                    case "managed":
                        problem = goalText("Deze koppeling wordt op de EMS-server beheerd.", "This connection is managed on the EMS server.")
                    case "local_admin":
                        problem = goalText("Open EMS thuis als beheerder.", "Open EMS at home as an administrator.")
                    default:
                        problem = goalText("Controleer je client-ID en toestemming bij Tibber.", "Check your client ID and permission in Tibber.")
                    }
                } else if case APIClientError.httpStatus(403) = error {
                    problem = goalText("Open EMS thuis als beheerder.", "Open EMS at home as an administrator.")
                } else if action == "select" {
                    problem = goalText("Controleer de accustand in Tibber of begin opnieuw.", "Check the battery in Tibber or start again.")
                } else {
                    problem = goalText("Geen toegang gekregen. Controleer je client-ID en probeer opnieuw.",
                                       "Access not granted. Check your client ID and try again.")
                }
            }
        }
    }
}
