import SwiftUI
import EMSControlCore

struct ActivityView: View {
    @Environment(\.dismiss) private var dismiss
    let store: ActivityStore
    let recoveryItems: [NotificationItem]
    @State private var search = ""
    @State private var filter = "all"
    // Retain every expanded phone row. The last visible choice drives the detail pane.
    @State private var expandedIDs: [AuditEntry.ID] = []
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var typeSize
    private var filtered: [AuditEntry] {
        store.entries.filter { entry in
            guard filter == "all" || entry.state == filter || entry.category == filter
                    || (filter == "manual" && entry.category == "manual_override") else { return false }
            guard !search.isEmpty else { return true }
            let summary = store.isDemo ? NSLocalizedString(entry.summary, comment: "") : entry.summary
            return [summary, entry.summary, entry.category, entry.explanation ?? "", entry.result ?? ""]
                .joined(separator: " ").localizedCaseInsensitiveContains(search)
        }
    }
    @Environment(\.colorScheme) private var colorScheme

    private var theme: EMSTheme {
        return colorScheme == .dark ? .dark : .light
    }

    var body: some View {
        let entries = filtered
        let recoveries = filter == "all" ? recoveryItems.filter {
            search.isEmpty || ($0.title + " " + $0.body).localizedCaseInsensitiveContains(search)
        } : []
        let zone = store.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current
        let days = ActivityDay.timeline(entries: entries, recoveries: recoveries, zone: zone)
        let first = days.lazy.flatMap(\.events).compactMap { event -> AuditEntry.ID? in
            if case let .change(entry) = event { return entry.id }
            return nil
        }.first
        let visible = Set(entries.map(\.id))
        let active = expandedIDs.last(where: visible.contains) ?? first
        NavigationStack {
            ZStack {
                background

                DuoViewport { layout in
                    if let table = layout.table {
                        table.arrange {
                            eventDetail(entries, selected: active)
                        } lower: {
                            history(days, first: first, split: true, selected: active)
                        }
                    } else if let columns = layout.columns {
                        columns.arrange {
                            history(days, first: first, split: true, selected: active)
                        } trailing: {
                            eventDetail(entries, selected: active)
                        }
                    } else {
                        history(days, first: first, split: false, selected: nil)
                    }
                }
            }
            .environment(\.timeZone, zone)
            .onChange(of: store.entries.map(\.id)) { _, ids in
                let current = Set(ids)
                expandedIDs.removeAll { !current.contains($0) }
            }
            .emsDemoBanner()
            .navigationTitle("Activity")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }.accessibilityIdentifier("activity.close")
                }
            }
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $search, placement: .navigationBarDrawer(displayMode: .always),
                        prompt: typeSize.isAccessibilitySize ? Text("Search") : Text("Search activity"))
            .refreshable { await store.refresh() }
        }
    }

    private func eventDetail(_ entries: [AuditEntry], selected: AuditEntry.ID?) -> some View {
        ScrollView {
            if let entry = entries.first(where: { $0.id == selected }) {
                ActivityRow(entry: entry, theme: theme, isDemo: store.isDemo,
                            expandedIDs: $expandedIDs, presentation: .detail)
                    .padding()
                    .accessibilityIdentifier("activity.detail")
            } else if !entries.isEmpty {
                Label("Select an event to see its details.", systemImage: "list.bullet")
                    .foregroundStyle(themeColor(theme.text))
                    .padding()
            } else {
                Text("No results").padding()
            }
        }
        .id(selected)
        .transition(.opacity)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.18), value: selected)
    }

    private func history(_ groups: [ActivityDay], first: AuditEntry.ID?, split: Bool, selected: AuditEntry.ID?) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Group {
                    if !store.upcoming.isEmpty && search.isEmpty && filter == "all" {
                        PlannedRows(rows: store.upcoming, zone: store.timeZone, theme: theme)
                    }
                    ResidentPicker(title: String(localized: "Filter activity"), selection: $filter,
                                   options: ["all", "battery_decision", "manual", "attention", "car_departure"],
                                   theme: theme, useMenu: true) { option in
                        switch option {
                        case "battery_decision": String(localized: "Battery decisions")
                        case "manual": String(localized: "Manual changes")
                        case "attention": String(localized: "Needs attention")
                        case "car_departure": String(localized: "Departure time")
                        default: String(localized: "All changes")
                        }
                    }
                    .accessibilityIdentifier("activity.filter")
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
                    if groups.isEmpty { Text("No results") }
                    ForEach(groups) { day in
                        VStack(alignment: .leading, spacing: 10) {
                            if let date = day.date {
                                Text(date, style: .date)
                                    .font(.headline).accessibilityAddTraits(.isHeader)
                            }
                            ForEach(day.events) { event in
                                switch event {
                                case let .change(entry):
                                    ActivityRow(entry: entry, theme: theme, isDemo: store.isDemo,
                                                expandedIDs: $expandedIDs,
                                                presentation: split ? .selection(selected == entry.id) : .inline)
                                        .accessibilityIdentifier(entry.id == first
                                            ? "activity.entry.first" : "activity.entry.\(entry.id)")
                                case let .recovery(item):
                                    DisclosureGroup {
                                        Text(item.body).padding(.top, 6)
                                    } label: {
                                        VStack(alignment: .leading) {
                                            Label(item.title, systemImage: "checkmark.circle")
                                            if let date = ISOTimestamp.parse(item.ts) {
                                                Text(date, style: .time).font(.footnote)
                                            }
                                        }
                                    }
                                    .padding(12)
                                    .residentPanel(theme)
                                }
                            }
                        }
                    }
                }
            }
            .padding()
        }
        .scrollDismissesKeyboard(.interactively)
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
    @Environment(\.dynamicTypeSize) private var typeSize
    let entry: AuditEntry
    @Environment(\.timeZone) private var zone
    let theme: EMSTheme
    let isDemo: Bool

    enum Presentation { case inline, selection(Bool), detail }
    @Binding var expandedIDs: [AuditEntry.ID]
    let presentation: Presentation

    private func expand(_ show: Bool) {
        expandedIDs.removeAll { $0 == entry.id }
        if show { expandedIDs.append(entry.id) }
    }

    var body: some View {
        VStack(alignment: .leading) {
            switch presentation {
            case .inline:
                DisclosureGroup(isExpanded: Binding(
                    get: { expandedIDs.contains(entry.id) },
                    set: { expand($0) }
                )) { details } label: { summary }
            case let .selection(selected):
                Button { expand(true) } label: {
                    HStack {
                        summary
                        Image(systemName: selected ? "checkmark.circle.fill" : "chevron.right")
                    }
                    .contentShape(Rectangle())
                }
                .accessibilityAddTraits(selected ? .isSelected : [])
            case .detail:
                summary
                details
            }
        }
        .multilineTextAlignment(.leading)
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .residentPanel(theme, prominent: highlighted)
        .accessibilityElement(children: .contain)
    }

    private var highlighted: Bool {
        switch presentation {
        case .detail: true
        case let .selection(selected): selected
        case .inline: expandedIDs.contains(entry.id)
        }
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider()
            LabeledContent("Event type", value: categoryLabel)
                .accessibilityIdentifier("activity.eventType")
            if let why = entry.explanation, !why.isEmpty, why != entry.summary {
                Text(why).foregroundStyle(themeColor(theme.muted))
            }
            if let actor = entry.detail?["actor"]?.string ?? entry.detail?["user"]?.string {
                LabeledContent("Changed by", value: actor)
            } else if entry.category == "battery_decision" {
                LabeledContent("Changed by", value: "EMS")
            }
            DisclosureGroup {
                VStack(alignment: .leading, spacing: 8) {
                    LabeledContent("Timestamp", value: entry.ts)
                    LabeledContent("Event type", value: entry.category)
                    if let result = entry.result, !result.isEmpty {
                        LabeledContent("Result", value: result)
                    }
                    if let detail = entry.detail, !detail.isEmpty,
                       let data = try? encodedDetail(detail, encoder: JSONEncoder()),
                       let raw = String(data: data, encoding: .utf8) {
                        Text(raw).font(.caption.monospaced())
                    }
                }
                .textSelection(.enabled)
                .padding(.top, 8)
            } label: {
                Text("Technical details").frame(minHeight: 44)
            }
            .accessibilityIdentifier("activity.technical")
        }
        .font(.subheadline)
        .padding(.top, 8)
    }

    private func encodedDetail(_ detail: [String: JSONValue], encoder: JSONEncoder) throws -> Data {
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return try encoder.encode(detail)
    }

    private var summary: some View {
        HStack(alignment: .top, spacing: 12) {
            if !typeSize.isAccessibilitySize {
                Image(systemName: icon)
                    .foregroundStyle(themeColor(accent))
                    .frame(minWidth: 24)
                    .accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 6) {
                Text(timestampLabel)
                    .font(.subheadline.weight(.semibold))
                    .monospacedDigit()
                    .foregroundStyle(themeColor(accent))
                if let state = entry.state, provenOutcome == nil || state == "attention" {
                    Text(stateLabel(state)).font(.footnote.bold())
                        .foregroundStyle(themeColor(state == "attention" ? theme.warningText : theme.accent))
                }
                (isDemo ? Text(LocalizedStringKey(entry.summary)) : Text(verbatim: entry.summary))
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.text))
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)

                if !highlighted {
                    Text(categoryLabel).font(.footnote).foregroundStyle(themeColor(theme.muted))
                }
                if let outcome = provenOutcome {
                    Text(outcome).font(.footnote.weight(.medium))
                }
            }
        }
    }

    private var icon: String {
        if entry.state == "attention" { return "exclamationmark.triangle" }
        switch entry.category {
        case "battery_decision": return "battery.75percent"
        case "manual_override": return "hand.tap"
        case "ai_validation": return "checkmark.circle"
        case "config_change": return "gearshape"
        case "car_departure": return "car.fill"
        default: return "clock"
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
        case "car_departure":
            String(localized: "Departure time")
        case "car_soc_anchor":
            String(localized: "Car charge level")
        case "auth":
            String(localized: "Access")
        default:
            entry.category.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private var timestampLabel: String {
        guard let date = ISOTimestamp.parse(entry.ts) else { return String(localized: "Time unknown") }
        return date.formatted(Date.FormatStyle(timeZone: zone).hour().minute())
    }

    private var accent: HexColor {
        switch entry.category {
        case "battery_decision":
            theme.accent
        case "manual_override":
            theme.warningText
        case "ai_validation":
            theme.informationText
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
