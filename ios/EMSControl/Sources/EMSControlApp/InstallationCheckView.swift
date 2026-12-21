import SwiftUI
import EMSControlCore

private extension InstallationCheck.Copy {
    var localized: String { goalText(nl, en) }
}

struct InstallationCheckView: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.colorScheme) private var scheme
    @State private var selected: String?
    private var theme: EMSTheme { scheme == .dark ? .dark : .light }

    var body: some View {
        NavigationStack {
            TimelineView(.periodic(from: .now, by: 1)) { _ in
                if let data = store.snapshot?.carPlan.installationCheck, !store.isStale,
                   store.demoSessionActive || data.isCurrent(at: Date()) {
                    InstallationContent(data: data, theme: theme, selected: $selected)
                } else {
                    ContentUnavailableView(goalText("Geen actuele gegevens", "No current readings"),
                                           systemImage: "clock",
                                           description: Text(goalText("Vernieuw de controle.", "Refresh the check.")))
                }
            }
            .background(themeColor(theme.background).ignoresSafeArea())
            .navigationTitle(goalText("Installatiecheck", "Installation check"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button { dismiss() } label: {
                        Label(goalText("Sluiten", "Close"), systemImage: "xmark")
                    }.accessibilityIdentifier("installation.close")
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { Task { await store.refresh() } } label: {
                        Label(goalText("Vernieuwen", "Refresh"), systemImage: "arrow.clockwise")
                    }.disabled(store.isLoading || store.demoSessionActive)
                }
            }
            .emsDemoBanner()
        }
        .tint(themeColor(theme.accent))
        .task {
            if !store.demoSessionActive && !store.isLoading { await store.refresh() }
        }
    }
}

private struct InstallationContent: View {
    let data: InstallationCheck
    let theme: EMSTheme
    @Binding var selected: String?

    private var overview: some View {
        InstallationOverview(data: data, theme: theme, selected: $selected)
    }

    private var checks: some View {
        VStack(spacing: 12) {
            InstallationList(data: data, theme: theme, selected: $selected)
                .padding(16).residentPanel(theme)
            if let date = ISOTimestamp.parse(data.checkedAt) {
                Text(goalText("Controle om ", "Checked at ") + date.formatted(date: .omitted, time: .standard)
                     + goalText(" · EMS leest alleen mee", " · EMS monitors only"))
                    .font(.caption).foregroundStyle(themeColor(theme.muted))
            }
        }
    }

    var body: some View {
        DuoViewport { layout in
            if let columns = layout.columns {
                columns.arrange {
                    ScrollView { overview.padding(12) }
                } trailing: {
                    ScrollView { checks.padding(12) }.id(selected)
                }
            } else if let table = layout.table {
                table.arrange {
                    ScrollView { overview.padding(12) }
                } lower: {
                    ScrollView { checks.padding(12) }.id(selected)
                }
            } else {
                ScrollView {
                    VStack(spacing: 12) {
                        if selected == nil { overview }
                        checks
                    }.padding(12)
                }.id(selected)
            }
        }
    }
}

private struct InstallationOverview: View {
    let data: InstallationCheck
    let theme: EMSTheme
    @Binding var selected: String?
    @Environment(\.dynamicTypeSize) private var typeSize

    private var metrics: some View {
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) :
            AnyLayout(HStackLayout(alignment: .bottom, spacing: 8))
        return layout {
            ForEach(Array(data.metrics.enumerated()), id: \.offset) { index, fact in
                VStack(alignment: .leading, spacing: 4) {
                    Text(fact.label.localized).font(.caption).foregroundStyle(themeColor(theme.muted))
                    Text(fact.value.localized).font(.headline.monospacedDigit())
                        .foregroundStyle(themeColor(index == 1 ? theme.accent : theme.text))
                        .fixedSize(horizontal: false, vertical: true)
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text(data.vehicle.localized).font(.title3.bold())
                if let first = data.items.first {
                    Text(first.summary.localized).font(.subheadline)
                }
                RideScene(night: data.night, connected: ["connected", "charging"].contains(data.connection),
                          running: data.connection == "charging")
                metrics
                if let departure = data.departure {
                    Text(goalText("Vertrek · ", "Departure · ") + departure.localized)
                        .font(.caption).foregroundStyle(themeColor(theme.muted))
                }
            }.padding(16).residentPanel(theme, prominent: true)
            VStack(alignment: .leading, spacing: 10) {
                Label(data.declared ? goalText("Opgegeven laadregelaar · Tibber", "Selected charging service · Tibber") :
                        goalText("EMS leest alleen mee", "EMS monitors only"), systemImage: "info.circle")
                    .font(.caption.bold()).foregroundStyle(themeColor(theme.accent))
                Text(data.heading.localized).font(.headline)
                Text(data.hint.localized).font(.subheadline).foregroundStyle(themeColor(theme.muted))
                if let target = data.target == "session" ? data.session : data.items.first(where: { $0.id == data.target }) {
                    Button { selected = target.id } label: {
                        Text(goalText("Bekijk · ", "View · ") + target.title.localized)
                            .frame(maxWidth: .infinity, minHeight: 34)
                    }.buttonStyle(.bordered).accessibilityIdentifier("installation.action")
                }
            }.frame(maxWidth: .infinity, alignment: .leading).padding(16).residentPanel(theme)
        }
    }
}

private struct InstallationList: View {
    let data: InstallationCheck
    let theme: EMSTheme
    @Binding var selected: String?
    private let icons = ["charger": "ev.charger", "battery": "battery.75", "meter": "gauge.with.dots.needle.50percent",
                         "balance": "shield", "joulo": "eurosign.circle", "trial": "chart.bar"]
    private var confirmed: Int { data.items.filter { $0.status == "ok" }.count }

    private func mark(_ item: InstallationCheck.Item) -> some View {
        let ok = item.status == "ok"
        let warn = item.status == "warn"
        return Image(systemName: ok ? "checkmark.circle.fill" : warn ? "exclamationmark.triangle" : "clock")
            .foregroundStyle(themeColor(ok ? theme.accent : warn ? theme.warningText : theme.informationText))
            .accessibilityLabel(ok ? goalText("Bevestigd", "Confirmed") : warn ?
                goalText("Aandacht nodig", "Needs attention") : goalText("In afwachting", "Pending"))
    }

    private func row(_ item: InstallationCheck.Item) -> some View {
        Button { selected = item.id } label: {
            HStack(spacing: 10) {
                Image(systemName: icons[item.id] ?? "car")
                    .foregroundStyle(themeColor(theme.accent))
                    .frame(width: 34, height: 34)
                    .background(themeColor(theme.accent).opacity(0.10), in: RoundedRectangle(cornerRadius: 10))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 4) {
                    Text(item.title.localized).font(.subheadline.bold())
                    Text(item.summary.localized).font(.footnote).foregroundStyle(themeColor(theme.muted))
                }.frame(maxWidth: .infinity, alignment: .leading)
                mark(item)
                Image(systemName: "chevron.right").font(.caption).accessibilityHidden(true)
            }.frame(minHeight: 48).contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityIdentifier("installation." + item.id)
    }

    private func detail(_ item: InstallationCheck.Item, index: Int) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Button { selected = nil } label: {
                Label(goalText("Alle controles", "All checks"), systemImage: "chevron.left").frame(minHeight: 44)
            }.accessibilityIdentifier("installation.back")
            HStack { mark(item); Text(item.title.localized).font(.title3.bold()) }
            Text(item.summary.localized).font(.headline)
            Text(item.guide.localized).foregroundStyle(themeColor(theme.muted))
            ForEach(Array(item.facts.enumerated()), id: \.offset) { _, fact in
                Divider()
                LabeledContent(fact.label.localized, value: fact.value.localized)
            }
            if let session = data.session, item.id != session.id {
                Button(session.title.localized) { selected = session.id }
                    .frame(minHeight: 44)
                    .accessibilityIdentifier("installation.session")
            }
            if index + 1 < data.items.count {
                let next = data.items[index + 1]
                Button { selected = next.id } label: {
                    HStack { Text(next.title.localized); Spacer(); Image(systemName: "chevron.right") }
                        .frame(minHeight: 44)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let session = data.session, selected == session.id {
                detail(session, index: data.items.count)
            } else if let index = data.items.firstIndex(where: { $0.id == selected }) {
                detail(data.items[index], index: index)
            } else {
                Text(goalText("Jouw installatie", "Your setup")).font(.headline)
                Text(goalText("\(confirmed) van \(data.items.count) bevestigd", "\(confirmed) of \(data.items.count) confirmed"))
                    .font(.caption).foregroundStyle(themeColor(theme.muted))
                ForEach(data.items) { item in
                    Divider()
                    row(item)
                }
            }
        }
    }
}
