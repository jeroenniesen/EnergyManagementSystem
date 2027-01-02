import EMSControlCore
import SwiftUI

private func softwareEvent(_ code: String) -> String {
    switch code {
    case "clock_skew": goalText("Controleer de klok van de Mini en Docker", "Check the Mini and Docker clocks")
    case "healthy": goalText("EMS gereed", "EMS ready")
    case "unexpected_exit": goalText("Onverwacht gestopt", "Unexpected stop")
    case "starting", "warming": goalText("Opstarten", "Starting")
    case "engine_offline": goalText("Docker onbereikbaar", "Docker unavailable")
    case "start_limit": goalText("Herstarts gepauzeerd", "Restarts paused")
    case "degraded": goalText("Gezondheidscontrole mislukt", "Health check failed")
    case "scheduled": goalText("Ingepland", "Scheduled")
    case "staged": goalText("Voorbereid", "Prepared")
    case "trial": goalText("Proefstart", "Trial startup")
    case "committed": goalText("Nieuwe versie controleren", "Checking new version")
    case "draining": goalText("Regeling veilig stoppen", "Stopping control safely")
    case "returning", "rollback": goalText("Vorige versie controleren", "Checking previous version")
    case "installed": goalText("Update geïnstalleerd", "Update installed")
    case "rolled_back": goalText("Vorige versie weer actief", "Previous version running again")
    case "cancelled": goalText("Planning geannuleerd", "Schedule cancelled")
    case "busy": goalText("Wacht op een veilig moment", "Waiting for a safe moment")
    case "verification_failed", "outdated_metadata": goalText("Updatecontrole mislukt", "Update check failed")
    case "window_expired": goalText("Tijdvenster verstreken. Kies opnieuw.", "Window expired. Choose again.")
    case "release_changed": goalText("Versie gewijzigd. Bekijk opnieuw.", "Version changed. Review again.")
    case "recovery_required", "stopped_unverified": goalText("Controleer lokaal", "Check locally")
    default: goalText("Controleer lokaal", "Check locally") + " · " + code
    }
}

private extension SoftwareStatus {
    func stamp(_ value: Int?) -> String {
        guard let value, value > 0, let timeZone else { return "—" }
        var format = Date.FormatStyle(date: .abbreviated, time: .standard)
        format.timeZone = timeZone
        return Date(timeIntervalSince1970: Double(value)).formatted(format)
    }

    var headline: String {
        if !managed { return goalText("Lokaal geïnstalleerd", "Local installation") }
        if !fresh { return goalText("Wachten op de Mini", "Waiting for the Mini") }
        if let health, health != "healthy" { return softwareEvent(health) }
        if trusted != true { return goalText("Updatebron instellen", "Set up an update source") }
        if let phase, !["idle", "scheduled", "staged"].contains(phase) { return softwareEvent(phase) }
        if let planned { return goalText("Gepland voor ", "Scheduled for ") + stamp(planned) }
        if let available { return "EMS " + available }
        if let result { return softwareEvent(result) }
        return (checked ?? 0) > 0 ? goalText("Je bent bij", "Up to date") : goalText("Nog niet gecontroleerd", "Not checked yet")
    }

    var guidance: String {
        if !managed { return goalText("Werk lokaal bij op de Mac. Voor beheer in EMS is de Supervisor nodig.",
                                      "Update on the Mac. In-app updates require the Supervisor.") }
        if !fresh { return goalText("Controleer de Supervisor en Docker Desktop.", "Check the Supervisor and Docker Desktop.") }
        if let health, health != "healthy" {
            return goalText("Softwarebeheer gepauzeerd. Bekijk Herstel.", "Software management paused. See Recovery.")
        }
        if trusted != true { return goalText("Koppel een ondertekende updatebron op de Mini.", "Connect a signed update source on the Mini.") }
        if !canManage { return goalText("Alleen bekijken. Gebruik thuis een beheerderssessie.", "View only. Use a local administrator session at home.") }
        if enabled != true { return goalText("Geef op de Mini toestemming voor softwarebeheer.", "Enable software management on the Mini.") }
        if !watching && available != nil {
            return goalText("Accuregeling actief of onbekend. Bijwerken wacht tot Alleen meekijken is bevestigd.",
                            "Battery control active or unknown. Updates require confirmed Watch only mode.")
        }
        if let phase, planned != nil { return zone + " · " + softwareEvent(phase) }
        return goalText("Alleen goedgekeurde versies worden geïnstalleerd.", "Only approved versions are installed.")
    }

    var recoveryTitle: String {
        if !fresh { return goalText("Status onbekend", "Status unknown") }
        if let health, health != "healthy" { return softwareEvent(health) }
        return goalText("Mini bereikbaar", "Mini reachable")
    }

    var backupText: String {
        if backupOk == false { return goalText("Mislukt · controleer vrije ruimte", "Failed · check free space") }
        guard backupOk == true, let lastBackup else { return "—" }
        let format = ISO8601DateFormatter()
        format.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        guard let date = format.date(from: lastBackup) ?? ISO8601DateFormatter().date(from: lastBackup) else { return "—" }
        return stamp(Int(date.timeIntervalSince1970))
    }
}

struct SoftwareView: View {
    private enum Step { case review, plan, now, cancel }
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var scheme
    @Environment(\.scenePhase) private var scene
    @Environment(\.dynamicTypeSize) private var type
    @State private var status: SoftwareStatus?
    @State private var pinned: SoftwareStatus?
    @State private var date = Date()
    @State private var step = Step.review
    @State private var recovery = false
    @State private var offline = false
    @State private var unavailable = false
    @State private var posting = false
    @State private var ticket: String?
    @State private var deadline = Date()
    @State private var message = ""

    private var theme: EMSTheme { scheme == .dark ? .dark : .light }
    private var local: Bool { store.managementClient?.isAway == false }
    private var busy: Bool { posting || ticket != nil || status?.pending == true }
    private var help: String {
        goalText("Controleer je netwerk. Na stroomuitval moet je mogelijk inloggen op de Mini en Docker Desktop starten. Controleer lokaal de status vóór je EMS opnieuw start.",
                 "Check your network. After a power cut you may need to sign in on the Mini and start Docker Desktop. Check local status before restarting EMS.")
    }

    var body: some View {
        NavigationStack {
            DuoViewport { layout in
                if let columns = layout.columns {
                    columns.arrange { ScrollView { primary } } trailing: { ScrollView { secondary } }
                } else if let table = layout.table {
                    table.arrange { ScrollView { primary } } lower: { ScrollView { secondary } }
                } else {
                    GeometryReader { proxy in
                        if proxy.size.width >= 660 && !type.isAccessibilitySize {
                            HStack(alignment: .top, spacing: 0) {
                                ScrollView { primary }
                                ScrollView { secondary }
                            }
                        } else {
                            ScrollView { primary; secondary }
                        }
                    }
                }
            }
            .background(themeColor(theme.background))
            .navigationTitle(goalText("Updates en herstel", "Updates and recovery"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(goalText("Sluiten", "Close")) {
                        if pinned != nil { pinned = nil } else { dismiss() }
                    }
                }
            }
        }
        .tint(themeColor(theme.accent))
        .task(id: scene) {
            guard scene == .active else { return }
            while !Task.isCancelled {
                await refresh()
                do { try await Task.sleep(for: .seconds(ticket == nil ? 8 : 2)) } catch { return }
            }
        }
    }

    private var primary: some View {
        VStack(spacing: 14) {
            if pinned == nil {
                Picker(goalText("Onderdeel", "Section"), selection: $recovery) {
                    Text("Updates").tag(false)
                    Text(goalText("Herstel", "Recovery")).tag(true)
                }.pickerStyle(.segmented)
            }
            Image(systemName: "macmini.fill").font(.system(size: 60))
                .foregroundStyle(.linearGradient(colors: [.white, .gray], startPoint: .top, endPoint: .bottom))
                .shadow(color: themeColor(theme.accent).opacity(0.4), radius: 22, y: 8)
                .padding(.vertical, 16).accessibilityHidden(true)
            if let pinned {
                Text("EMS " + (pinned.available ?? "")).font(.title2.bold())
                if let notes = pinned.notes, !notes.isEmpty {
                    Text(notes)
                } else {
                    Text(goalText("Geen versienotities meegeleverd.", "No release notes provided."))
                }
                Text(goalText("Tijdens de herstart zijn de app en metingen kort onderbroken. De laadinstellingen blijven behouden.",
                              "The app and readings pause briefly during restart. Charging settings are preserved."))
                    .foregroundStyle(.secondary)
            } else if unavailable {
                Text(goalText("Deze versie of verbinding ondersteunt geen softwarebeheer.",
                              "Software management is unavailable on this version or connection."))
            } else if offline {
                Text(goalText("Status niet beschikbaar", "Status unavailable")).font(.headline)
                Text(help)
            } else if let status {
                Text(recovery ? status.recoveryTitle : status.headline)
                    .font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Text(recovery ? (status.fresh ? status.stamp(status.observed) + " · " + status.zone : help) : status.guidance)
                    .foregroundStyle(.secondary)
                if !recovery { actions(status) }
            } else { ProgressView() }
            if !message.isEmpty { Text(message).font(.callout) }
            else if busy { ProgressView() }
        }
        .multilineTextAlignment(.center).frame(maxWidth: .infinity)
        .padding(18).background(themeColor(theme.panel), in: RoundedRectangle(cornerRadius: 22)).padding(12)
    }

    @ViewBuilder private func actions(_ s: SoftwareStatus) -> some View {
        if s.available != nil && s.fresh {
            Button(s.planned == nil ? goalText("Update bekijken", "Review update") : goalText("Planning bekijken", "Review schedule")) {
                let start = s.planned ?? ((s.observed ?? 0) + 3600)
                date = Date(timeIntervalSince1970: Double(start / 60 * 60))
                step = .review
                pinned = s
            }.buttonStyle(PrimaryEMSButtonStyle(theme: theme))
            if s.planned != nil && s.editable && local {
                Button(goalText("Planning annuleren", "Cancel schedule")) { step = .cancel; pinned = s }.disabled(busy)
            }
        } else if s.editable && local {
            Button(goalText("Controleer op updates", "Check for updates")) { submit(.check, s) }
                .buttonStyle(.bordered).disabled(busy || (s.observed ?? 0) - (s.checked ?? 0) < 60)
        }
    }

    private var secondary: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let pinned {
                confirmation(pinned)
                Button(goalText("Terug", "Back")) { self.pinned = nil }.buttonStyle(.bordered).controlSize(.large)
            } else if let status {
                Text(recovery ? goalText("Recente gebeurtenissen", "Recent events") : goalText("Op deze Mini", "On this Mini")).font(.headline)
                Text("EMS " + status.version + " · " + status.stamp(status.observed) + " · " + status.zone).foregroundStyle(.secondary)
                if recovery {
                    LabeledContent(goalText("Laatste meting", "Last reading"), value: status.stamp(status.sample))
                    if let gap = status.gap, gap.count == 2 {
                        LabeledContent(goalText("Tijd tussen metingen", "Interval between readings"),
                                       value: String((gap[1] - gap[0] + 30)/60) + " min")
                        Text(status.stamp(gap[0]) + " – " + status.stamp(gap[1])).font(.footnote)
                    }
                    ForEach(Array((status.events ?? []).enumerated()), id: \.offset) { _, event in
                        LabeledContent(softwareEvent(event.code), value: status.stamp(event.at))
                    }
                    DisclosureGroup(goalText("Hulp bij herstel", "Recovery help")) {
                        Text(help)
                        Text(goalText("Bij herhaalde fouten stop je lokaal, bewaar je de actuele gegevens en onderzoek je de oorzaak. Start geen tweede installatie.",
                                      "For repeated failures, stop locally, preserve current data and investigate the cause. Never start a second installation."))
                    }
                } else { details(status) }
            } else if offline { Text(goalText("Probeer het later opnieuw.", "Try again later.")) }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(18)
        .background(themeColor(theme.panel), in: RoundedRectangle(cornerRadius: 22)).padding(12)
    }

    @ViewBuilder private func details(_ s: SoftwareStatus) -> some View {
        if let result = s.result { LabeledContent(goalText("Laatste resultaat", "Last result"), value: softwareEvent(result)) }
        LabeledContent(goalText("Updatecontrole", "Last checked"), value: s.stamp(s.checked))
        LabeledContent("Back-up", value: s.backupText)
        if let backup = s.backup { LabeledContent(goalText("Vorige gegevenskopie", "Previous data copy"), value: s.stamp(backup)) }
        LabeledContent(goalText("Auto", "Car"), value: s.tibber ? "Tibber" : goalText("Bekijk laadinstellingen", "See charging settings"))
        LabeledContent(goalText("Elke nacht vol", "Full every night"), value: s.nightly ? goalText("Aan", "On") : goalText("Uit", "Off"))
        if s.canManage && s.fresh && local {
            Toggle(goalText("Meld updates en herstel", "Notify about updates and recovery"),
                   isOn: Binding(get: { s.alerts }, set: { _ in submit(.alerts, s) })).disabled(offline || busy)
        }
    }

    @ViewBuilder private func confirmation(_ s: SoftwareStatus) -> some View {
        if offline || status?.revision != s.revision || status?.sequence != s.sequence {
            Text(goalText("Controleer de actuele status en open de update opnieuw.", "Check current status and open the update again."))
        } else if let current = status, current.editable && !busy && local {
            if step == .cancel {
                Button(goalText("Ja, planning annuleren", "Yes, cancel schedule"), role: .destructive) { submit(.cancel, s) }
                    .buttonStyle(.bordered).controlSize(.large)
            } else if !current.watching || !s.watching {
                Text(current.guidance)
            } else if step == .plan {
                Text(goalText("Binnen 30 dagen", "Within 30 days") + " · " + s.zone)
                DatePicker(goalText("Tijd", "Time"), selection: $date, displayedComponents: [.date, .hourAndMinute])
                    .environment(\.timeZone, s.timeZone ?? .current)
                if !current.validTime(date) {
                    Text(goalText("Kies een eenduidig tijdstip in de toekomst.", "Choose an unambiguous future time."))
                }
                Button(goalText("Planning bevestigen", "Confirm schedule")) {
                    submit(s.planned == nil ? .schedule : .reschedule, s, date)
                }
                .buttonStyle(PrimaryEMSButtonStyle(theme: theme))
                .disabled(!current.validTime(date))
                .opacity(current.validTime(date) ? 1 : 0.5)
            } else if step == .now {
                Button(goalText("Ja, nu bijwerken", "Yes, update now")) { submit(s.planned == nil ? .schedule : .reschedule, s) }
                    .buttonStyle(PrimaryEMSButtonStyle(theme: theme))
            } else {
                Button(s.planned == nil ? goalText("Inplannen", "Schedule") : goalText("Tijd wijzigen", "Change time")) { step = .plan }
                    .buttonStyle(PrimaryEMSButtonStyle(theme: theme))
                Button(goalText("Nu bijwerken", "Update now")) { step = .now }
                    .buttonStyle(.bordered).controlSize(.large)
            }
        } else { Text(status?.guidance ?? help) }
    }

    private func refresh() async {
        guard let client = store.installationReadClient else { offline = true; return }
        do {
            let next = try await client.fetchSoftware()
            guard !Task.isCancelled else { return }
            status = next
            unavailable = false
            offline = false
            if let ticket, next.receipt?.id == ticket || Date() > deadline {
                message = next.receipt?.id == ticket && next.receipt?.accepted == true
                    ? goalText("Verzoek bevestigd door de Mini.", "Request confirmed by the Mini.")
                    : goalText("Niet bevestigd. Controleer de status.", "Unconfirmed. Check status.")
                self.ticket = nil
            }
        } catch APIClientError.httpStatus(let code) where [401, 403, 404].contains(code) {
            status = nil
            pinned = nil
            unavailable = true
        } catch { if !Task.isCancelled { offline = true } }
    }

    private func submit(_ action: SoftwareApproval.Action, _ s: SoftwareStatus, _ date: Date? = nil) {
        guard !busy, !offline, let client = store.managementClient, !client.isAway,
              let approval = SoftwareApproval(action, snapshot: s, date: date) else {
            message = goalText("Controleer thuis je beheerrechten en de planning.", "Check local administrator access and the schedule.")
            return
        }
        posting = true
        pinned = nil
        message = ""
        Task {
            defer { posting = false }
            do {
                let id = try await client.submitSoftware(approval)
                if !id.isEmpty {
                    ticket = id
                    deadline = Date().addingTimeInterval(35)
                    message = goalText("Wachten op bevestiging van de Mini…", "Awaiting confirmation from the Mini…")
                }
            } catch APIClientError.httpStatus(409) {
                message = goalText("Controleer de versie, het tijdstip en Alleen meekijken.",
                                   "Check the version, time and Watch only mode.")
            } catch { message = goalText("Niet bevestigd. Controleer de status.", "Unconfirmed. Check status.") }
            await refresh()
        }
    }
}

#if targetEnvironment(simulator)
struct SoftwareFixture: HTTPTransport {
    static let client = APIClient(baseURL: URL(string: "https://ems.invalid")!, transport: SoftwareFixture())
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        guard let url = request.url, url.path == "/api/system/software", request.httpMethod == "GET",
              let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)
        else { throw APIClientError.invalidResponse }
        let json = """
        {"version":"1.0.0","zone":"Europe/Amsterdam","managed":true,"fresh":true,
         "watching":true,"can_manage":true,"alerts":false,"nightly":true,"tibber":true,
         "pending":false,"available":"1.0.1","enabled":true,"trusted":true,"revision":7,
         "phase":"idle","health":"healthy","observed":\(Int(Date().timeIntervalSince1970)),"sequence":"8"}
        """
        return (Data(json.utf8), response)
    }
}
#endif
