import SwiftUI
import EMSControlCore

struct ActivityView: View {
    let store: ActivityStore
    let recoveryItems: [NotificationItem]
    @State private var search = ""
    @State private var filter = "all"
    private var filtered: [AuditEntry] {
        store.entries.filter { entry in
            (filter == "all" || entry.state == filter || entry.category == filter) &&
            (search.isEmpty || [entry.summary, entry.category, entry.explanation ?? "", entry.result ?? ""]
                .joined(separator: " ").localizedCaseInsensitiveContains(search))
        }
    }
    @Environment(\.colorScheme) private var colorScheme

    private var theme: EMSTheme {
        return colorScheme == .dark ? .dark : .light
    }

    var body: some View {
        NavigationStack {
            ZStack {
                background

                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        Group {
                            if !store.upcoming.isEmpty && search.isEmpty && filter == "all" {
                                PlannedRows(rows: store.upcoming, zone: store.timeZone, theme: theme)
                            }
                            Picker("Filter activity", selection: $filter) {
                                Text("All changes").tag("all")
                                Text("Battery decisions").tag("battery_decision")
                                Text("Manual changes").tag("manual")
                                Text("Needs attention").tag("attention")
                                Text("Departure time").tag("car_departure")
                            }
                            .pickerStyle(.menu)
                            TextField("Search activity", text: $search)
                                .textFieldStyle(.roundedBorder)
                        }

                        if store.isStale {
                            StaleBanner(lastUpdatedAt: store.lastUpdatedAt, theme: theme)
                        }

                        if let error = store.errorMessage, store.entries.isEmpty {
                            MessagePanel(text: "Could not load activity. \(error)", systemImage: "wifi.exclamationmark", theme: theme)
                        } else if store.isLoading && store.entries.isEmpty {
                            ProgressView()
                                .frame(maxWidth: .infinity)
                                .padding(28)
                                .background(themeColor(theme.panel))
                                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        } else if store.entries.isEmpty && recoveryItems.isEmpty {
                            MessagePanel(text: "No activity recorded yet.", systemImage: "clock.arrow.circlepath", theme: theme)
                        } else {
                            if days.isEmpty { Text("No results") }
                            ForEach(days) { day in
                                VStack(alignment: .leading, spacing: 10) {
                                    if let date = day.date {
                                        Text(date.formatted(date: .abbreviated, time: .omitted))
                                            .font(.headline).accessibilityAddTraits(.isHeader)
                                    }
                                    ForEach(day.entries) { entry in
                                        ActivityRow(entry: entry, theme: theme, isDemo: store.isDemo)
                                            .accessibilityIdentifier(entry.id == filtered.first?.id
                                                ? "activity.entry.first" : "activity.entry.\(entry.id)")
                                    }
                                    ForEach(day.recoveries) { item in
                                        DisclosureGroup {
                                            Text(item.body).padding(.top, 6)
                                        } label: {
                                            Label(item.title, systemImage: "checkmark.circle")
                                        }
                                        .padding(12)
                                    }
                                }
                            }
                        }
                    }
                    .padding()
                }
            }
            .environment(\.timeZone, store.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current)
            .emsDemoBanner()
            .navigationTitle("Activity")
            .refreshable { await store.refresh() }
        }
    }

    private struct Day: Identifiable {
        let date: Date?
        let entries: [AuditEntry]
        let recoveries: [NotificationItem]
        var id: Date? { date }
    }

    private var days: [Day] {
        var calendar = Calendar.current
        calendar.timeZone = store.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current
        func day(_ stamp: String) -> Date? {
            ISOTimestamp.parse(stamp).map { calendar.startOfDay(for: $0) }
        }
        let entries = Dictionary(grouping: filtered, by: { day($0.ts) })
        let recovery = Dictionary(grouping: filter == "all" ? recoveryItems.filter { search.isEmpty || ($0.title + " " + $0.body).localizedCaseInsensitiveContains(search) } : [], by: { day($0.ts) })
        return Set(entries.keys).union(recovery.keys).sorted {
            ($0 ?? .distantPast) > ($1 ?? .distantPast)
        }.map { Day(date: $0, entries: entries[$0] ?? [], recoveries: recovery[$0] ?? []) }
    }


    private var background: some View {
        LinearGradient(
            colors: [
                themeColor(theme.background),
                themeColor(theme.secondaryPanel).opacity(colorScheme == .dark ? 0.72 : 0.55),
                themeColor(theme.background)
            ],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
        .ignoresSafeArea()
    }
}

private struct ActivityRow: View {
    let entry: AuditEntry
    @Environment(\.timeZone) private var zone
    let theme: EMSTheme
    let isDemo: Bool

    var body: some View {
        DisclosureGroup {
            VStack(alignment: .leading, spacing: 8) {
                LabeledContent("Timestamp", value: entry.ts)
                LabeledContent("Event type", value: entry.category)
                if let actor = entry.detail?["actor"]?.string ?? entry.detail?["user"]?.string {
                    LabeledContent("Changed by", value: actor)
                } else if entry.category == "battery_decision" {
                    LabeledContent("Changed by", value: "EMS")
                }
                if let detail = entry.detail, !detail.isEmpty {
                    let encoder = JSONEncoder()
                    if let data = try? encodedDetail(detail, encoder: encoder),
                       let raw = String(data: data, encoding: .utf8) {
                        Text(raw).font(.caption.monospaced()).textSelection(.enabled)
                    }
                }
            }
            .padding(.top, 8)
        } label: {
            summary
        }
        .padding(12)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private func encodedDetail(_ detail: [String: JSONValue], encoder: JSONEncoder) throws -> Data {
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return try encoder.encode(detail)
    }

    private var summary: some View {
        HStack(alignment: .top, spacing: 12) {
            Circle()
                .fill(themeColor(accent))
                .frame(width: 9, height: 9)
                .padding(.top, 5)

            VStack(alignment: .leading, spacing: 4) {
                if let state = entry.state, provenOutcome == nil {
                    Text(stateLabel(state)).font(.caption.bold())
                        .foregroundStyle(themeColor(state == "attention" ? theme.amber : theme.accent))
                }
                (isDemo ? Text(LocalizedStringKey(entry.summary)) : Text(verbatim: entry.summary))
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.text))
                    .fixedSize(horizontal: false, vertical: true)

                if let why = entry.explanation, !why.isEmpty, why != entry.summary {
                    Text(why).foregroundStyle(themeColor(theme.muted)).font(.footnote)
                }
                HStack(spacing: 8) {
                    Text(LocalizedStringKey(categoryLabel))
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(themeColor(accent))
                    if let outcome = provenOutcome {
                        Text(outcome)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(themeColor(theme.muted))
                    }
                    Text(timestampLabel)
                        .font(.caption2)
                        .foregroundStyle(themeColor(theme.muted))
                }
            }

            Spacer(minLength: 0)
        }
    }

    private var provenOutcome: LocalizedStringKey? {
        guard entry.category == "battery_decision" else { return nil }
        if entry.detail?["decided_only"]?.bool == true { return "Planned" }
        switch entry.detail?["outcome"]?.string {
        case "applied": return "Confirmed"
        case "failed_recovered", "failed_unrecovered": return "Attempted"
        default: return nil
        }
    }


    private func stateLabel(_ state: String) -> LocalizedStringKey {
        switch state {
        case "manual": "Manual change"
        case "not_applied": "Not applied"
        case "attention": "Needs attention"
        case "applied": "Applied"
        default: "Recorded"
        }
    }

    private var categoryLabel: String {
        switch entry.category {
        case "battery_decision":
            String(localized: "Battery decision")
        case "manual_override":
            String(localized: "Set manually")
        case "config_change":
            String(localized: "Config change")
        case "ai_validation":
            String(localized: "AI validation")
        case "auth":
            String(localized: "Access")
        default:
            entry.category.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private var timestampLabel: String {
        guard let date = ISOTimestamp.parse(entry.ts) else { return entry.ts }
        return date.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, timeZone: zone))
    }

    private var accent: HexColor {
        switch entry.category {
        case "battery_decision":
            theme.accent
        case "manual_override":
            theme.amber
        case "ai_validation":
            theme.winter
        default:
            theme.muted
        }
    }
}

private struct MessagePanel: View {
    let text: String
    let systemImage: String
    let theme: EMSTheme

    var body: some View {
        Label(text, systemImage: systemImage)
            .font(.subheadline)
            .foregroundStyle(themeColor(theme.muted))
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(themeColor(theme.panel))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(theme.line), lineWidth: 1)
            }
    }
}

private struct PlannedRows: View {
    let rows: [PlannedActivity]
    let zone: String?
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("Planned · not yet executed", systemImage: "clock").font(.headline)
            ForEach(rows) { item in
                VStack(alignment: .leading, spacing: 4) {
                    Text(title(item.action)).font(.subheadline.bold())
                    Text(time(item.start) + " – " + time(item.end)).font(.caption)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding()
        .background(themeColor(theme.secondaryPanel), in: RoundedRectangle(cornerRadius: 16))
    }

    private func time(_ stamp: String) -> String {
        let format = Date.FormatStyle(timeZone: zone.flatMap(TimeZone.init(identifier:)) ?? .current)
        return ISOTimestamp.parse(stamp)?.formatted(format.weekday(.abbreviated).hour().minute()) ?? stamp
    }

    private func title(_ action: String) -> LocalizedStringKey {
        switch action {
        case "car": "Car charging"
        case "grid_charge": "Grid charging"
        case "solar_charge": "Solar charging"
        default: "Battery discharge"
        }
    }
}
