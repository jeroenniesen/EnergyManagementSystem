import EMSControlCore
import Network
import SafariServices
import SwiftUI

private let callbackAddress = "http://localhost:8080/tibber-return.html"

struct TibberVehicleReading: View {
    let value: TibberVehicleStatus

    private var message: String {
        switch value.status {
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
                Text("\(level.formatted())% · \(value.status == "current" ? "Tibber" : goalText("Laatst bekend", "Last known"))")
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
            Text(message).font(.subheadline)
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
    @State private var relayLink: URL?
    @State private var retryDiscovery = false
    private var useRelay: Bool { result?.relayCallback != nil && !localOnly }
    private var redirect: String { useRelay ? result?.relayCallback ?? callbackAddress : callbackAddress }
    private var demo: Bool { store.demoSessionActive }

    var body: some View {
        NavigationStack {
            Form {
                if let problem { Text(problem).foregroundStyle(.secondary) }
                if busy && !polling { ProgressView() }
                if transaction?.cars != nil {
                    Section(goalText("Kies je auto", "Select your car")) {
                        ForEach(transaction?.cars ?? [], id: \.key) { car in
                            Button(car.name) { run("select", choice: car.key) }
                                .accessibilityIdentifier("tibber.car")
                        }
                    }
                } else if retryDiscovery {
                    Section(goalText("Toestemming ontvangen", "Access granted")) {
                        Button(goalText("Opnieuw zoeken", "Find cars again")) { run("discover") }
                        Button(goalText("Andere account gebruiken", "Use another account")) { run("cancel"); reconnect = true }
                    }
                } else if transaction?.relay == true {
                    Section(goalText("Wachten op Tibber", "Waiting for Tibber")) {
                        Text(transaction?.check ?? "").font(.title.monospacedDigit())
                        Text(goalText("Vergelijk de code op het volgende scherm. Na toestemming zoekt EMS je auto.",
                                      "Match the code on the next screen. Once approved, EMS will find your car."))
                        if let url = relayLink {
                            Button(goalText("Open Tibber", "Open Tibber")) {
                                browser = url
                                relayLink = nil
                                polling = true
                            }
                        } else if !polling {
                            Button(goalText("Opnieuw controleren", "Check again")) { polling = true }
                        }
                        Button(goalText("Koppeling annuleren", "Cancel pairing")) { run("cancel") }
                    }
                } else if let result, result.linked == true, !reconnect {
                    connection(result)
                } else if demo || result != nil {
                    setup
                } else if !busy {
                    Button(goalText("Opnieuw proberen", "Try again")) { run("status") }
                }
            }
            .disabled(busy)
            .navigationTitle("Tibber").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(goalText("Sluiten", "Close")) {
                        if let flow = transaction?.flow, let client = store.installationReadClient, !demo {
                            let old = result?.revision
                            Task { _ = try? await client.tibberVehicle("cancel", revision: old, flow: flow) }
                        }
                        dismiss()
                    }
                        .disabled(busy).accessibilityIdentifier("tibber.close")
                }
            }
        }
        .task { if !demo && result == nil { run("status") } }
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

    private var setup: some View {
        Section {
            Text(goalText("EMS leest alleen de accustand. Tibber blijft het laden regelen.",
                          "EMS only reads your battery level. Tibber keeps scheduling charging."))
            if demo {
                Button(goalText("Simuleer toestemming","Simulate approval")) { run("begin") }
                    .accessibilityIdentifier("tibber.allow")
            } else {
                if result?.relayCallback != nil {
                    Toggle(goalText("Mijn client gebruikt localhost", "My client uses localhost"), isOn: $localOnly)
                    if useRelay {
                        Text(goalText("Voeg dit adres één keer toe aan je Tibber-client. Daarna gaat het vanzelf.",
                                      "Add this address to your Tibber client once for automatic return."))
                        Text(redirect).font(.footnote.monospaced()).textSelection(.enabled)
                        Button(goalText("Kopieer adres", "Copy address")) { UIPasteboard.general.string = redirect }
                    }
                }
                DisclosureGroup(goalText("Client-ID en toestemming", "Client ID and permissions")) {
                    Link("Tibber ↗", destination: URL(string: "https://data-api.tibber.com/clients/manage/")!)
                    Text(goalText("Maak een EMS-client met leesrechten voor gebruiker, woningen, voertuigen en offline toegang. Kopieer dit terugkeeradres.",
                                  "Create an EMS client with user, homes, vehicles and offline access. Copy this redirect URI."))
                    if !useRelay {
                        Text(callbackAddress).font(.footnote.monospaced()).textSelection(.enabled)
                        Button(goalText("Kopieer adres", "Copy address")) { UIPasteboard.general.string = callbackAddress }
                    }
                }
                TextField("Client ID", text: $clientID)
                    .autocorrectionDisabled().textInputAutocapitalization(.never)
                Button(useRelay ? goalText("Ga verder", "Continue") : goalText("Geef toestemming bij Tibber", "Allow access in Tibber")) { run("begin") }
                    .disabled(clientID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                if transaction?.url != nil && browser == nil {
                    DisclosureGroup(goalText("Niet automatisch teruggekeerd?", "Didn’t return automatically?")) {
                        Text(goalText("Plak het volledige adres van het laatste Tibber-scherm alleen hier.",
                                      "Paste the full address of the last Tibber screen here only."))
                        SecureField(goalText("Terugkeeradres", "Return URL"), text: $returnAddress)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                        Button(goalText("Auto’s ophalen", "Find cars")) {
                            run("exchange", callback: returnAddress.trimmingCharacters(in: .whitespacesAndNewlines))
                            returnAddress = ""
                        }.disabled(!returnAddress.hasPrefix(callbackAddress + "?"))
                    }
                }
            }
        }
    }

    @ViewBuilder private func connection(_ value: TibberVehicleStatus) -> some View {
        Section {
            if let name = value.name { Text(name).font(.headline).accessibilityIdentifier("tibber.connected") }
            TibberVehicleReading(value: value)
            if let checked = value.checkedAt.flatMap(ISOTimestamp.parse) {
                Text(goalText("Gecontroleerd", "Checked") + " · " + checked.formatted(date: .abbreviated, time: .shortened)).font(.footnote)
            }
            Button(goalText("Controleer verbinding", "Check connection")) { run("check") }
            if value.managed != true {
                Button(goalText("Opnieuw verbinden", "Reconnect")) { reconnect = true }
                Button(goalText("Ontkoppel", "Disconnect"), role: .destructive) { confirm = true }
                    .confirmationDialog(goalText("EMS stopt met uitlezen. Trek voor volledige intrekking ook de toestemming bij Tibber in. Slim laden blijft actief.",
                                                 "EMS stops reading. To revoke access fully, also remove permission in Tibber. Smart charging stays active."), isPresented: $confirm, titleVisibility: .visible) {
                        Button(goalText("Ontkoppel", "Disconnect"), role: .destructive) { run("disconnect") }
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
            } else {
                transaction = nil
                result = action == "disconnect" ? nil :
                    try? JSONDecoder().decode(TibberVehicleStatus.self, from: Data(linked.utf8))
                reconnect = false
            }
            return
        }
        guard !busy, let client = store.installationReadClient else { return }
        busy = true
        problem = nil
        let revision = store.connectionRevision
        Task { @MainActor in
            defer { busy = false }
            do {
                let response = try await client.tibberVehicle(action, revision: result?.revision, flow: transaction?.flow,
                    clientID: action == "begin" ? clientID.trimmingCharacters(in: .whitespacesAndNewlines) : nil,
                    callback: callback, choice: choice, via: action == "begin" && useRelay ? "relay" : nil)
                guard revision == store.connectionRevision else { return }
                guard action != "poll" || (polling && transaction?.flow == response.flow) else { return }
                if response.waiting == true { return }
                polling = false
                retryDiscovery = false
                if action == "begin", response.relay == true {
                    guard useRelay, let link = response.url, let url = URL(string: link),
                          url.scheme == "https", url.host == "relay.smart-energy-manager.com",
                          url.user == nil, url.password == nil, url.port == nil,
                          url.path == "/v1/tibber/start", response.flow != nil, response.check?.count == 6 else { throw URLError(.badURL) }
                    listener.stop()
                    transaction = response
                    relayLink = url
                } else if action == "begin" {
                    guard let link = response.url, let url = URL(string: link), url.scheme == "https",
                          url.host == "thewall.tibber.com", url.path == "/connect/authorize",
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
                    reconnect = action == "cancel"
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
                    case "relay_unavailable":
                        problem = goalText("De relay is niet bereikbaar. Probeer het later of gebruik localhost.",
                                           "Relay unavailable. Try later or use localhost.")
                    case "permission_missing", "consent_failed", "exchange_failed":
                        transaction = nil
                        retryDiscovery = false
                        problem = goalText("Controleer het terugkeeradres en de leesrechten voor je auto. Geef opnieuw toestemming.",
                                           "Check the redirect URI and vehicle read permissions. Approve access again.")
                    case "expired", "changed":
                        retryDiscovery = false
                        transaction = nil
                        result = nil
                        reconnect = false
                        problem = goalText("De koppeling is verlopen of gewijzigd. Begin opnieuw.", "The connection expired or changed. Start again.")
                    case "busy", "limited", "offline":
                        problem = goalText("Verbinding tijdelijk niet beschikbaar. Probeer het straks opnieuw.", "Temporarily unavailable. Try again shortly.")
                    case "no_reading", "wrong_car":
                        problem = goalText("Controleer of je de auto en accustand in Tibber ziet.", "Check that your car and battery level appear in Tibber.")
                    case "storage":
                        problem = goalText("Controleer de opslag van EMS.", "Check EMS storage.")
                    case "denied":
                        transaction = nil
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
