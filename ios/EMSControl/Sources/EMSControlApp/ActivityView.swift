import SwiftUI
import EMSControlCore

struct ActivityView: View {
    let store: ActivityStore
    let recoveryItems: [NotificationItem]
    @Environment(\.colorScheme) private var colorScheme

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    var body: some View {
        NavigationStack {
            ZStack {
                background

                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        header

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
                            ForEach(days) { day in
                                VStack(alignment: .leading, spacing: 10) {
                                    if let date = day.date {
                                        Text(date.formatted(date: .abbreviated, time: .omitted))
                                            .font(.headline).accessibilityAddTraits(.isHeader)
                                    }
                                    ForEach(day.entries) { entry in
                                        ActivityRow(entry: entry, theme: theme)
                                            .accessibilityIdentifier(entry.id == store.entries.first?.id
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
        let calendar = Calendar.current
        func day(_ stamp: String) -> Date? {
            ISOTimestamp.parse(stamp).map { calendar.startOfDay(for: $0) }
        }
        let entries = Dictionary(grouping: store.entries, by: { day($0.ts) })
        let recovery = Dictionary(grouping: recoveryItems, by: { day($0.ts) })
        return Set(entries.keys).union(recovery.keys).sorted {
            ($0 ?? .distantPast) > ($1 ?? .distantPast)
        }.map { Day(date: $0, entries: entries[$0] ?? [], recoveries: recovery[$0] ?? []) }
    }

    private var header: some View {
        Text("What the EMS has done recently.")
            .font(.subheadline)
            .foregroundStyle(themeColor(theme.muted))
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(themeColor(theme.panel))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(theme.line), lineWidth: 1)
            }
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
    let theme: EMSTheme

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
                Text(entry.summary)
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.text))
                    .fixedSize(horizontal: false, vertical: true)

                HStack(spacing: 8) {
                    Text(categoryLabel)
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
        return date.formatted(date: .abbreviated, time: .shortened)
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
