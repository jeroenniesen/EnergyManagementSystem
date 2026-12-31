import SwiftUI
import EMSControlCore

// Weekly digest in Insights and the notification list reached from Dashboard.

// Mirrors the web WeekDigest panel's hierarchy: headline sentence, hero saved-€, three facts
// (self-sufficient %, solar kWh, battery adjustments), best day, one tweak, coverage note, and
// the same ‹ › week stepper. Numbers the week can't measure show "--", never a fabricated €0.
struct WeekDigestPanel: View {
    @State private var comparedWeek: String?
    @State private var comparison: Double?
    let store: NotificationsStore
    let theme: EMSTheme

    var body: some View {
        if let digest = store.digest {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("Your week")
                        .font(.headline)
                        .foregroundStyle(themeColor(theme.text))
                    Spacer(minLength: 8)
                    weekStepper(digest)
                }

                if !digest.headline.isEmpty {
                    Text(digest.headline)
                        .font(.subheadline)
                        .foregroundStyle(themeColor(theme.text))
                        .fixedSize(horizontal: false, vertical: true)
                }

                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(euro(digest.savedEur))
                        .font(.title2.weight(.bold))
                        .foregroundStyle(themeColor(heroColor(digest)))
                    Text("saved this week")
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                }
                .accessibilityElement(children: .combine)

                if comparedWeek == digest.mondayAnchor, let comparison {
                    if abs(comparison) < 0.005 {
                        Text("Same saving as the previous week").font(.caption)
                    } else {
                        Text(comparison >= 0
                             ? "Saved \(euro(abs(comparison))) more than the previous week"
                             : "Saved \(euro(abs(comparison))) less than the previous week").font(.caption)
                    }
                }

                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) { facts(digest) }
                    VStack(alignment: .leading, spacing: 8) { facts(digest) }
                }

                if let best = digest.bestDay {
                    Text("Best day: \(best.date) (\(euro(best.savedEur)))")
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                }

                if let tweak = digest.tweak, !tweak.isEmpty {
                    Label(tweak, systemImage: "lightbulb")
                        .font(.footnote)
                        .foregroundStyle(themeColor(theme.informationText))
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 8)
                        .background(themeColor(theme.winter).opacity(0.12))
                        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                }

                if digest.partial {
                    Text("\(digest.daysMeasured) of \(digest.daysTotal) days measured")
                        .font(.caption2)
                        .foregroundStyle(themeColor(theme.muted))
                }
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .notifCardBackground(theme)
            .accessibilityElement(children: .contain)
            .accessibilityLabel("Your week")
            .task(id: digest) {
                comparedWeek = nil
                let difference = await store.priorWeekSavingDifference(for: digest)
                guard !Task.isCancelled else { return }
                comparison = difference
                comparedWeek = digest.mondayAnchor
            }
        }
    }

    // The same ‹ › stepper as the web panel; disabled in demo/disconnected mode or when the
    // week label carries no parseable Monday.
    private func weekStepper(_ digest: WeekDigest) -> some View {
        HStack(spacing: 6) {
            Button {
                Task { await store.stepDigestWeek(direction: -1) }
            } label: {
                Image(systemName: "chevron.left")
                    .font(.caption.weight(.semibold))
                    .frame(width: 26, height: 26)
            }
            .buttonStyle(.bordered)
            .disabled(!store.canStepDigestWeek)
            .accessibilityLabel("Previous week")

            Text(digest.weekLabel)
                .font(.caption.weight(.semibold))
                .foregroundStyle(themeColor(theme.muted))
                .lineLimit(1)
                .minimumScaleFactor(0.8)

            Button {
                Task { await store.stepDigestWeek(direction: 1) }
            } label: {
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .frame(width: 26, height: 26)
            }
            .buttonStyle(.bordered)
            .disabled(!store.canStepDigestWeek)
            .accessibilityLabel("Next week")
        }
    }

    @ViewBuilder
    private func facts(_ digest: WeekDigest) -> some View {
        DigestFact(
            value: percent(digest.selfSufficiencyPct),
            name: "self-sufficient",
            theme: theme
        )
        DigestFact(
            value: "\(digest.solarKwh.formatted(.number.precision(.fractionLength(0 ... 1)))) kWh",
            name: "from the sun",
            theme: theme
        )
        DigestFact(
            value: "\(digest.adjustmentsTotal)",
            name: "battery adjustments",
            theme: theme,
            // The web puts this breakdown in the fact's tooltip; here it rides accessibility.
            detail: "\(digest.actions.modeSwitches) battery mode changes, "
                + "\(digest.actions.negativeSoaks) paid-to-charge, "
                + "\(digest.actions.overrides) manual"
        )
    }

    private func heroColor(_ digest: WeekDigest) -> HexColor {
        guard let saved = digest.savedEur else { return theme.muted }
        return saved >= 0 ? theme.accent : theme.text
    }
}

private struct DigestFact: View {
    let value: String
    let name: String
    let theme: EMSTheme
    var detail: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(value)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(themeColor(theme.text))
                .lineLimit(1)
                .minimumScaleFactor(0.75)
            Text(name)
                .font(.caption2)
                .foregroundStyle(themeColor(theme.muted))
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(value) \(name)")
        .accessibilityValue(detail ?? "")
    }
}

struct NotificationsListView: View {
    @Environment(NotificationRouter.self) private var router
    @Environment(\.dismiss) private var dismiss
    let store: NotificationsStore
    var systemAlerts: [DashboardAlert] = []
    @State private var markReadFailure: RemoteAccessFailure?
    @Environment(\.colorScheme) private var colorScheme

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    var body: some View {
        ZStack {
            themeColor(theme.background).ignoresSafeArea()

            let items = incidentRows
            let updates = items.filter { $0.key == "weekly_digest" }
            let messages = items.filter { $0.key != "weekly_digest" }
            let canSplit = !updates.isEmpty && (!systemAlerts.isEmpty || !messages.isEmpty)
            DuoViewport(supportsColumns: canSplit, supportsTabletop: canSplit) { layout in
                if let columns = layout.columns {
                    columns.arrange {
                        ScrollView { notices(messages).padding() }
                    } trailing: {
                        ScrollView { overviews(updates).padding() }
                    }
                } else if let table = layout.table {
                    table.arrange {
                        ScrollView { notices(messages).padding() }
                    } lower: {
                        ScrollView { overviews(updates).padding() }
                    }
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 18) {
                            notices(messages)
                            if !updates.isEmpty { overviews(updates) }
                        }
                        .frame(maxWidth: 620, alignment: .leading)
                        .padding()
                        .frame(maxWidth: .infinity)
                    }
                }
            }
        }
        .emsDemoBanner()
        .navigationTitle("Notifications")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("Mark all read") {
                    Task { markReadFailure = await store.markAllRead() }
                }
                .disabled(store.unread == 0)
            }
        }
        .onChange(of: store.client?.isAway) { _, _ in markReadFailure = nil }
        .refreshable { await store.refresh() }
        .task {
            // Fresh feed on arrival (the web bell polls; a fetch-on-open is the modest mirror).
            if store.client != nil {
                await store.refresh()
            }
        }
    }

    private func notices(_ messages: [NotificationItem]) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if !systemAlerts.isEmpty {
                Label("System alerts", systemImage: "exclamationmark.triangle")
                    .font(.headline).accessibilityAddTraits(.isHeader)
                ForEach(systemAlerts.sorted(by: { severityRank($0) < severityRank($1) })) { alert in
                    systemAlert(alert)
                }
            }
            if let markReadFailure {
                Text(LocalizedStringKey(markReadFailure.messageKey)).font(.footnote)
            }
            if let error = store.errorMessage, store.items.isEmpty {
                emptyNote("Could not load notifications. \(error)", systemImage: "wifi.exclamationmark")
            } else if store.items.isEmpty {
                emptyNote("No notifications yet.", systemImage: "bell")
            } else if !messages.isEmpty {
                Label("Recent notifications", systemImage: "bell")
                    .font(.headline).accessibilityAddTraits(.isHeader)
                ForEach(messages) { item in
                    if item.key == "negative_hour" {
                        DisclosureGroup {
                            PriceHourSummary(stamp: item.priceStart, expanded: true)
                        } label: {
                            PriceHourSummary(stamp: item.priceStart, expanded: false)
                        }
                    } else if ["ev_departure_risk", "appliance_tip", "weekly_digest", "charge_goal_risk", "charge_goal_reached", "ev_plug_in", "ev_tibber_link", "charge_blocked_by_cap", "ev_charging_expensive"].contains(item.key) {
                        Button {
                            dismiss()
                            router.openNotification(key: item.key, body: item.body)
                        } label: {
                            HStack {
                                NotificationRow(item: item, theme: theme, demo: store.isDemo)
                                Image(systemName: "chevron.right").foregroundStyle(.secondary)
                            }
                        }
                        .buttonStyle(.plain)
                    } else if let key = IncidentIdentity.family(item.key) {
                        NavigationLink {
                            IncidentDetailView(key: key, episode: IncidentIdentity.episode(item), store: store)
                        } label: {
                            NotificationRow(item: item, theme: theme, demo: store.isDemo)
                        }
                        .buttonStyle(.plain)
                    } else {
                        NotificationRow(item: item, theme: theme, demo: store.isDemo)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func overviews(_ updates: [NotificationItem]) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("Weekly reports", systemImage: "calendar")
                .font(.headline).accessibilityAddTraits(.isHeader)
                .accessibilityIdentifier("notifications.reports")
            ForEach(updates) { item in
                NotificationRow(item: item, theme: theme, demo: store.isDemo)
            }
        }
    }

    private var incidentRows: [NotificationItem] {
        var seen = Set<String>()
        return store.items.filter { item in
            guard let episode = IncidentIdentity.episode(item) else { return true }
            return seen.insert(episode).inserted
        }
    }

    private func severityRank(_ alert: DashboardAlert) -> Int {
        switch alert.severity {
        case "critical": 0
        case "warning": 1
        default: 2
        }
    }

    private func systemAlert(_ alert: DashboardAlert) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            switch alert.severity {
            case "critical":
                Label("Critical alert", systemImage: "exclamationmark.octagon")
            case "warning":
                Label("Warning", systemImage: "exclamationmark.triangle")
            default:
                Label("Information", systemImage: "info.circle")
            }
            Text(alert.message).font(.headline)
            if let emsDoing = alert.emsDoing { Text(emsDoing) }
            if let safe = alert.safe { Text(safe) }
            if let action = alert.action { Text(action).fontWeight(.semibold) }
        }
        .font(.subheadline)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .notifCardBackground(theme)
    }

    private func emptyNote(_ text: String, systemImage: String) -> some View {
        Label(text, systemImage: systemImage)
            .font(.subheadline)
            .foregroundStyle(themeColor(theme.muted))
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .notifCardBackground(theme)
    }
}

private struct NotificationRow: View {
    let item: NotificationItem
    let theme: EMSTheme

    let demo: Bool

    private var incident: Bool { IncidentIdentity.family(item.key) != nil }
    private var recovered: Bool { IncidentIdentity.recovered(item.key) }
    private var warning: Bool { item.key == "backup_failed" || (incident && !recovered) }

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: warning ? "exclamationmark.triangle" :
                    recovered ? "checkmark.circle" : item.key == "weekly_digest" ? "chart.bar" : "bell")
                .foregroundStyle(themeColor(warning ? theme.warningText : theme.accent))
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 6) {
                if !item.read {
                    Label("Unread", systemImage: "circle.fill")
                        .foregroundStyle(themeColor(theme.accent))
                        .font(.caption.bold())
                }
                (demo ? Text(LocalizedStringKey(item.title)) : Text(verbatim: item.title))
                    .font(.headline)
                if !item.body.isEmpty {
                    (demo ? Text(LocalizedStringKey(item.body)) : Text(verbatim: item.body))
                        .font(.subheadline)
                        .foregroundStyle(themeColor(theme.muted))
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let date = ISOTimestamp.parse(item.ts) {
                    Text(date.formatted(date: .abbreviated, time: .shortened))
                        .font(.footnote).foregroundStyle(themeColor(theme.muted))
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if incident {
                Image(systemName: "chevron.right").foregroundStyle(.secondary).accessibilityHidden(true)
            }
        }
        .padding(16)
        .residentPanel(theme, prominent: item.key == "weekly_digest")
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Helpers

private func euro(_ value: Double?) -> String {
    guard let value else { return "--" }
    return value.formatted(.currency(code: "EUR"))
}

private func percent(_ value: Double?) -> String {
    guard let value else { return "--" }
    return "\(value.formatted(.number.precision(.fractionLength(0))))%"
}

// Shared card chrome, matching the dashboard panels.
private extension View {
    func notifCardBackground(_ theme: EMSTheme) -> some View {
        self
            .background(themeColor(theme.panel))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(theme.line), lineWidth: 1)
            }
    }
}


enum IncidentIdentity {
    static func family(_ key: String) -> String? {
        switch key {
        case "battery_down", "battery_up", "battery_stale", "battery_missing": "battery_contact"
        case "p1_down", "p1_up", "grid_stale", "grid_missing": "grid_contact"
        case "battery_not_following", "battery_following_again": "battery_following"
        default: nil
        }
    }

    static func episode(_ item: NotificationItem) -> String? {
        guard let family = family(item.key),
              let stamp = item.dedupeKey?.split(separator: ":", maxSplits: 1).last else { return nil }
        return family + ":" + stamp
    }

    static func recovered(_ key: String) -> Bool {
        ["battery_up", "p1_up", "battery_following_again"].contains(key)
    }
}

struct IncidentDetailView: View {
    @Environment(DashboardStore.self) private var dashboard
    @Environment(\.requestEMSHelp) private var requestHelp
    @State private var sourceMeasuredAt: Date?
    let key: String
    var episode: String? = nil
    let store: NotificationsStore

    private var history: [NotificationItem] {
        let matching = store.items.filter { (IncidentIdentity.family($0.key) ?? $0.key) == key }
        guard let group = episode ?? matching.first.flatMap(IncidentIdentity.episode) else { return matching }
        return matching.filter { IncidentIdentity.episode($0) == group }
    }

    var body: some View {
        List {
            if dashboard.failureState.showUnreachableBanner {
                Label("The app cannot reach EMS", systemImage: "wifi.slash")
                if let date = dashboard.lastUpdatedAt {
                    LabeledContent("Last contact", value: date.formatted(date: .abbreviated, time: .shortened))
                }
            } else {
                let active = dashboard.snapshot?.alerts.alerts.first { (IncidentIdentity.family($0.key) ?? $0.key) == key }
                if let latest = history.first, IncidentIdentity.recovered(latest.key), episode != nil || active == nil {
                    Label("Recovery confirmed by EMS", systemImage: "checkmark.circle")
                } else if let alert = active {
                    Section {
                        Label("Open incident", systemImage: "exclamationmark.triangle")
                        Text(alert.message).font(.headline)
                        if let safe = alert.safe { Text(safe) }
                        if let doing = alert.emsDoing { Text(doing) }
                        if let action = alert.action { Text(action) }
                    }
                } else if !history.isEmpty {
                    Label("Waiting for recovery confirmation", systemImage: "clock")
                } else {
                    Text("No current incident details are available.")
                }
                if let last = sourceMeasuredAt {
                    LabeledContent("Last source reading", value: last.formatted(date: .abbreviated, time: .shortened))
                }
                if let next = dashboard.nextRefreshAt, next > Date() {
                    LabeledContent("Next check", value: next.formatted(date: .omitted, time: .shortened))
                }
                if let contact = dashboard.lastUpdatedAt {
                    LabeledContent("Last checked", value: contact.formatted(date: .omitted, time: .shortened))
                }
            }
            if !history.isEmpty {
                Section("Incident history") {
                    ForEach(history) { item in
                        VStack(alignment: .leading, spacing: 5) {
                            Text(item.title).font(.headline)
                            Text(item.body)
                            if let date = ISOTimestamp.parse(item.ts) {
                                Text(date.formatted(date: .abbreviated, time: .shortened)).font(.caption)
                            }
                        }
                    }
                }
            }
            Button("Ask for an explanation") {
                requestHelp(HelpTopic(title: String(localized: "System incident"),
                                      question: String(localized: "What can I check to resolve this incident?"),
                                      status: key, date: dashboard.lastUpdatedAt))
            }
        }
        .navigationTitle("System incident")
        .task { await refreshDetails() }
        .refreshable {
            await dashboard.refresh()
            await refreshDetails()
        }
    }

    private func refreshDetails() async {
        guard let client = store.client else { return }
        async let notices: Void = store.refresh()
        let signal = switch key {
        case "battery_contact", "battery_following": "battery"
        case "grid_contact": "grid"
        default: key.split(separator: "_").first.map(String.init) ?? key
        }
        let measured = try? await client.lastSourceReading(for: signal)
        if !Task.isCancelled { sourceMeasuredAt = measured }
        await notices
    }
}

// Resolve the exact archived message after a push. Never substitute today's cheapest slot.
struct PriceHourDetail: View {
    let store: NotificationsStore
    let bodyText: String?
    @State private var loading = true

    var body: some View {
        ScrollView {
            if loading {
                ProgressView()
            } else {
                let item = store.items.first { $0.key == "negative_hour" && $0.body == bodyText }
                PriceHourSummary(stamp: item?.priceStart, expanded: true).padding()
            }
        }
        .navigationTitle(goalText("Negatieve stroomprijs", "Negative price"))
        .task(id: bodyText) {
            loading = true
            await store.refresh()
            if !Task.isCancelled { loading = false }
        }
    }
}

private struct PriceHourSummary: View {
    let stamp: String?
    let expanded: Bool

    var body: some View {
        TimelineView(.everyMinute) { context in
            VStack(alignment: .leading, spacing: 8) {
                if !expanded { Label(goalText("Negatieve stroomprijs", "Negative price"), systemImage: "bolt") }
                if let stamp, let start = ISOTimestamp.parse(stamp) {
                    let end = start.addingTimeInterval(3600)
                    let expired = context.date >= end
                    let range = start.formatted(date: .abbreviated, time: .shortened) + " – "
                        + end.formatted(date: .abbreviated, time: .shortened)
                    Text(range).font(.subheadline)
                    if expired {
                        Text(goalText("Dit uur is voorbij", "This hour has passed")).bold()
                    } else if expanded {
                        Text(goalText("In dit uur ligt de stroomprijs inclusief kosten onder nul.",
                                      "The price including fees is below zero during this hour."))
                    }
                    if expanded {
                        Text(goalText("Lokale tijd op dit toestel", "Local time on this device")).font(.caption)
                        ForEach(0..<4, id: \.self) { slot in
                            let at = start.addingTimeInterval(Double(slot * 900))
                            Text(at.formatted(date: .omitted, time: .shortened) + " – "
                                 + at.addingTimeInterval(900).formatted(date: .omitted, time: .shortened))
                                .monospacedDigit()
                        }
                    }
                } else {
                    Text(goalText("Oorspronkelijk tijdvak niet beschikbaar.", "Original time unavailable."))
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}
