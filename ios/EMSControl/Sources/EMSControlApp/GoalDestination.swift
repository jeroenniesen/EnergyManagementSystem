import SwiftUI
import EMSControlCore
import ActivityKit

struct GoalRequest: Identifiable {
    let id = UUID()
    let subject: GoalSubject
    var link: GoalLink?
    var reference: String?
    var reminder: String?
    var scope: String?
}

@MainActor
enum LiveGoals {
    static func content(_ r: GoalReading) -> ActivityContent<GoalReading> {
        ActivityContent(state: r, staleDate: r.nextChange(.now))
    }

    nonisolated static func stop(_ link: GoalLink) async {
        for activity in Activity<EMSActivity>.activities where activity.attributes.link == link {
            await activity.end(nil, dismissalPolicy: .immediate)
        }
    }

    static func sync(_ store: DashboardStore) async {
        for activity in Activity<EMSActivity>.activities {
            let link = activity.attributes.link
            guard let snapshot = store.snapshot, !store.demoSessionActive, !store.isStale,
                  store.goalScope == link.scope, let reading = snapshot.reading(link.subject),
                  !reading.demo, reading.identity == link.identity,
                  reading.hasGoal(.now), let target = reading.target,
                  let level = reading.level(.now), level < target else {
                await activity.end(nil, dismissalPolicy: .immediate)
                continue
            }
            if reading != activity.content.state { await activity.update(content(reading)) }
        }
    }
}

struct GoalButton: View {
    @Environment(NotificationRouter.self) private var router
    let subject: GoalSubject
    var body: some View {
        Button { router.openGoal(GoalRequest(subject: subject)) } label: {
            Label(goalText("Meting en doel", "Reading and goal"), systemImage: "livephoto")
        }.accessibilityIdentifier("goal.open." + subject.rawValue)
    }
}

struct GoalDestination: View {
    let request: GoalRequest
    @Environment(DashboardStore.self) private var store
    @Environment(PushRegistration.self) private var push
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @State private var accepted: GoalLink?
    @State private var reading: GoalReading?
    @State private var failed = false
    @State private var changed = false
    @State private var following = false
    @State private var activityError = false
    @State private var revision = 0
    @State private var reminder: ReminderStatus = .idle
    @AppStorage(PersonalArt.key) private var style = ""
    private var nl: Bool { Bundle.main.preferredLocalizations.first?.hasPrefix("nl") == true }

    var body: some View {
        NavigationStack {
            Group {
                if failed {
                    ContentUnavailableView {
                        Label(goalText("Geen actuele gegevens", "Data unavailable"), systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(goalText("Controleer je verbinding, toegang en doel.", "Check your connection, access and goal."))
                    } actions: {
                        Button(goalText("Probeer opnieuw", "Retry")) { revision += 1 }
                    }
                } else if changed, let reading {
                    ContentUnavailableView {
                        Label(goalText("Doel gewijzigd", "Goal changed"), systemImage: "arrow.triangle.2.circlepath")
                    } description: {
                        Text(goalText("Dit doel is gewijzigd of vervallen.", "This goal changed or expired."))
                    } actions: {
                        Button(goalText("Bekijk huidige situatie", "View current status")) {
                            accepted = GoalLink(reading, scope: store.goalScope)
                            changed = false
                        }
                    }
                } else if let reading {
                    VStack(spacing: 0) {
                        if reminder != .idle {
                            HStack {
                                Text(reminder.message)
                                if reminder == .scheduled || reminder == .cancelFailed {
                                    Button(goalText("Ongedaan maken", "Undo")) {
                                        Task { await schedule(cancel: true) }
                                    }
                                }
                            }.padding()
                        }
                        GoalPanels(reading: reading, style: store.snapshot?.appearance?.code ?? style, following: following,
                               activityError: activityError, toggle: toggle)
                    }
                } else { ProgressView() }
            }
            .navigationTitle(request.subject.title(nl))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(goalText("Sluit", "Close")) { dismiss() }.accessibilityIdentifier("goal.close")
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { revision += 1 } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                }
            }
        }
        .task(id: revision) { await load() }
        .onChange(of: store.lastUpdatedAt) { _, _ in
            if failed && !store.isStale { revision += 1 }
            else if !store.isStale, reading != nil, let fresh = store.snapshot?.reading(request.subject, demo: store.demoSessionActive) {
                present(fresh)
            } else if reading != nil { revision += 1 }
        }
        .onChange(of: store.isStale) { _, stale in if stale { reading = nil; failed = true } }
        .onChange(of: phase) { _, next in
            if next == .background { reading = nil }
            if next == .active && reading == nil { revision += 1 }
        }
    }

    private func load() async {
        failed = false
        let scope = store.goalScope
        guard !scope.isEmpty, ((accepted ?? request.link)?.scope ?? request.scope ?? scope) == scope else {
            reading = nil
            failed = true
            return
        }
        let fresh: GoalReading?
        if store.demoSessionActive {
            fresh = store.snapshot?.reading(request.subject, demo: true)
        } else {
            fresh = try? await store.client?.goalReading(request.subject)
        }
        guard !Task.isCancelled else { return }
        guard store.goalScope == scope, let fresh else { reading = nil; failed = true; return }
        present(fresh)
        if !changed, reminder == .idle, request.reminder != nil,
           fresh.notificationReference == request.reference, fresh.hasGoal(.now), !fresh.demo {
            await schedule(cancel: false)
        }
    }

    private func schedule(cancel: Bool) async {
        guard let ticket = request.reminder, let client = store.client,
              accepted?.scope == store.goalScope, !store.demoSessionActive else { return }
        reminder = .working
        do {
            guard let token = push.reminderToken else { reminder = .failed; return }
            let sender = store.isRemotelyPaired ? try await GoalAccess.client() : client
            guard let sender, accepted?.scope == store.goalScope else { reminder = .failed; return }
            let pending = try await sender.setCableReminder(ticket, cancel: cancel, token: token)
            reminder = pending ? .scheduled : .cancelled
        } catch { reminder = cancel ? .cancelFailed : .failed }
    }

    private func present(_ value: GoalReading) {
        let link = GoalLink(value, scope: store.goalScope)
        if let prior = accepted ?? request.link, prior.scope != link.scope {
            reading = nil; failed = true
            return
        }
        changed = (accepted ?? request.link).map { $0 != link } ?? false
        if accepted == nil, let reference = request.reference {
            changed = reference != value.notificationReference
        }
        if !changed { accepted = link }
        reading = value
        following = Activity<EMSActivity>.activities.contains { $0.attributes.link == link }
    }

    private func toggle() {
        guard let reading, let link = accepted, link.scope == store.goalScope else { return }
        activityError = false
        if following {
            Task { await LiveGoals.stop(link); following = false }
        } else {
            guard !reading.demo, reading.hasGoal(.now), reading.level(.now) != nil else { return }
            do {
                _ = try Activity<EMSActivity>.request(attributes: EMSActivity(link: link),
                                                     content: LiveGoals.content(reading), pushType: nil)
                following = true
            } catch { activityError = true }
        }
    }
}

private enum ReminderStatus {
    case idle, working, scheduled, cancelled, failed, cancelFailed
    @MainActor var message: String {
        switch self {
        case .idle, .working: return goalText("Even geduld…", "One moment…")
        case .scheduled: return goalText("Over 10 minuten als de kabel nog los is.", "In 10 minutes if still unplugged.")
        case .cancelled: return goalText("Herinnering geannuleerd.", "Reminder cancelled.")
        case .failed: return goalText("Herinnering niet bevestigd. Controleer je verbinding en rit.",
                                      "Reminder unconfirmed. Check your connection and trip.")
        case .cancelFailed: return goalText("Annuleren niet bevestigd.", "Cancellation unconfirmed.")
        }
    }
}

private struct GoalPanels: View {
    let reading: GoalReading
    let style: String
    let following, activityError: Bool
    let toggle: () -> Void
    @Environment(\.locale) private var locale
    private var nl: Bool { locale.language.languageCode?.identifier == "nl" }

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { tick in
            DuoViewport { layout in
                if let columns = layout.columns {
                    columns.arrange { ScrollView { measurement(tick.date) } } trailing: {
                        ScrollView { details(tick.date) }
                    }
                } else if let table = layout.table {
                    table.arrange { ScrollView { measurement(tick.date) } } lower: {
                        ScrollView { details(tick.date) }
                    }
                } else {
                    ScrollView { measurement(tick.date); details(tick.date) }
                }
            }
        }
    }

    private func measurement(_ now: Date) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if reading.demo { Text("Demo").foregroundStyle(.secondary) }
            Label(reading.verdict(now, nl: nl), systemImage: reading.subject.symbol)
                .font(.title2.bold()).accessibilityIdentifier("goal.verdict")
            if let value = reading.level(now) {
                Text(GoalReading.pct(value)).font(.largeTitle.bold()).monospacedDigit()
                ProgressView(value: value, total: 100).tint(.mint)
            }
            Text(reading.stamp(now, nl: nl)).foregroundStyle(.secondary)
            if let art = PersonalArt(style) ?? PersonalArt(PersonalArt.initial) {
                if reading.subject == .car, art.size < 4 {
                    CarPaint(art: art).aspectRatio(640.0/277, contentMode: .fit).frame(maxHeight: 150)
                } else if reading.subject == .home {
                    ResidenceImage(art: art, phase: .day, includeCar: false, fallback: UIImage())
                        .aspectRatio(400.0/252, contentMode: .fit).frame(maxHeight: 150)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading).padding()
    }

    private func details(_ now: Date) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            if let goal = reading.goalLine(now, nl: nl) { Text(goal).font(.headline) }
            if reading.tibber { Text(goalText("Tibber regelt het laden.", "Tibber manages charging.")) }
            if reading.level(now) == nil {
                Text(reading.subject == .car
                     ? goalText("Controleer de stand in de app van je auto.", "Check your car’s app for the current level.")
                     : goalText("Controleer de verbinding met de thuisaccu.", "Check your home battery connection."))
            }
            if following || (!reading.demo && reading.hasGoal(now) && (reading.level(now) ?? 101) < (reading.target ?? 0)) {
                Button(action: toggle) {
                    Text(following ? goalText("Stop met volgen", "Stop following")
                         : goalText("Volg op toegangsscherm", "Follow on Lock Screen"))
                        .frame(maxWidth: .infinity)
                }.buttonStyle(.borderedProminent).controlSize(.large)
                Text(goalText("Dit verandert alleen de weergave. Open EMS voor een nieuwe meting.",
                              "This only changes the display. Open EMS to refresh the reading."))
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if activityError {
                Text(goalText("Controleer Live activiteiten in Instellingen.", "Check Live Activities in Settings."))
            }
        }.frame(maxWidth: .infinity, alignment: .leading).padding()
    }
}
