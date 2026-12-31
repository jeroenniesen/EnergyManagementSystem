import EMSControlCore
import SwiftUI

struct BatteryDaySheet: View {
    let theme: EMSTheme
    var planTime: Date? = nil
    var openActivity: (() -> Void)? = nil
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @Environment(\.locale) private var locale
    @Environment(\.scenePhase) private var phase
    @Environment(NotificationRouter.self) private var router
    // The energy plan uses today's data. Its presence must never drive the selection.
    private enum Page: Hashable { case yesterday, today, energyPlan }
    @State private var page: Page = .today
    init(theme: EMSTheme, planTime: Date? = nil, openActivity: (() -> Void)? = nil) {
        self.theme = theme
        self.planTime = planTime
        self.openActivity = openActivity
        _page = State(initialValue: planTime == nil ? .today : .energyPlan)
    }

    private var yesterday: Bool { page == .yesterday }
    @State private var loadedYesterday: Bool?
    @State private var expiredStamp: String?
    @State private var day: BatteryDay?
    @State private var failed = false
    @State private var revision = 0

    private var dateChoices: some View {
        HStack(spacing: 0) {
            dayButton(.yesterday, String(localized: "Yesterday"))
            dayButton(.today, String(localized: "Today"))
        }
        .background(.quaternary, in: Capsule())
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("batteryDay.pages")
    }

    private var planChoice: some View {
        dayButton(.energyPlan, goalText("Energieplan", "Energy plan"))
    }

    private func dayButton(_ value: Page, _ label: String) -> some View {
        Button { page = value } label: {
            Text(label).font(.subheadline.weight(.semibold))
                .padding(.horizontal, 12).frame(minHeight: 44)
                .background(page == value ? themeColor(theme.accent).opacity(0.18) : .clear, in: Capsule())
        }
        .accessibilityAddTraits(page == value ? .isSelected : [])
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 10) {
                ViewThatFits(in: .horizontal) {
                    HStack { dateChoices; planChoice }.fixedSize(horizontal: true, vertical: false)
                    VStack { dateChoices; planChoice }
                }.padding(.horizontal)
                if loadedYesterday == yesterday, let day {
                    if page == .energyPlan {
                        energyPlan(day.household)
                    } else {
                        BatteryDayContent(day: day, theme: theme, personal: openActivity != nil, yesterday: yesterday,
                                          openToday: { page = .today }, refresh: { revision += 1 })
                            .id(day.date)
                    }
                } else if loadedYesterday == yesterday && failed {
                    ContentUnavailableView {
                        Label("Day unavailable", systemImage: "calendar.badge.exclamationmark")
                    } description: {
                        Text("Check your connection and EMS version.")
                    } actions: {
                        Button("Try again") { revision += 1 }
                    }
                } else {
                    Spacer()
                    ProgressView()
                    Spacer()
                }
            }
            .background(themeColor(theme.background))
            .navigationTitle(openActivity == nil ? Text("Battery through the day") : Text("My day"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { GoalButton(subject: .home) }
                ToolbarItem(placement: .cancellationAction) {
                    if let openActivity {
                        Button(action: openActivity) {
                            Label("Activity", systemImage: "clock.arrow.circlepath")
                        }.accessibilityIdentifier("personal.activity")
                    } else {
                        Button("Close") { dismiss() }.accessibilityIdentifier("batteryDay.close")
                    }
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { revision += 1 } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                        .accessibilityIdentifier("batteryDay.refresh")
                }
            }
        }
        .tint(themeColor(theme.accent))
        .presentationDetents([.large])
        .task(id: day?.household?.asOf) {
            guard let stamp = day?.household?.asOf, let date = ISOTimestamp.parse(stamp) else { return }
            let remaining = date.addingTimeInterval(600).timeIntervalSinceNow
            guard remaining > 0, remaining <= 660 else { expiredStamp = stamp; return }
            do {
                try await Task.sleep(for: .seconds(remaining))
                try Task.checkCancellation()
                expiredStamp = stamp
            } catch { return }
        }
        .onChange(of: phase) { _, value in
            if value == .active && !store.demoSessionActive && !yesterday && (openActivity != nil || page == .energyPlan) {
                revision += 1
            }
        }
        .onChange(of: router.navigationRevision) { _, _ in
            if openActivity != nil && router.selectedTab == .day {
                page = .today
                revision += 1
            }
        }
        .task(id: "\(yesterday)-\(revision)-\(locale.identifier)-\(store.client?.baseURL.absoluteString ?? "")-\(store.demoSessionActive)") { [yesterday] in
            guard !Task.isCancelled else { return }
            loadedYesterday = yesterday
            day = nil
            failed = false
            let dutch = locale.language.languageCode?.identifier == "nl"
            if store.demoSessionActive {
                day = .demo(yesterday: yesterday, dutch: dutch)
            } else if let client = store.client {
                do {
                    let result = try await client.fetchBatteryDay(yesterday: yesterday, dutch: dutch)
                    guard !Task.isCancelled else { return }
                    guard result.duration > 0 && !result.points.isEmpty else { failed = true; return }
                    day = result
                    while !yesterday {
                        try await Task.sleep(for: .seconds(300))
                        let update = try await client.fetchBatteryDay(yesterday: false, dutch: dutch)
                        try Task.checkCancellation()
                        guard update.duration > 0 && !update.points.isEmpty else {
                            day = nil
                            failed = true
                            return
                        }
                        day = update
                    }
                } catch { if !Task.isCancelled { day = nil; failed = true } }
            } else { failed = true }
        }
    }

    @ViewBuilder private func energyPlan(_ plan: HouseholdPlan?) -> some View {
        if let plan, plan.usable, store.demoSessionActive || (plan.asOf != expiredStamp && plan.fresh(at: Date())) {
            HouseholdPlanView(trial: plan, theme: theme, instant: planTime?.ISO8601Format())
        } else {
            ContentUnavailableView {
                Label(goalText("Nog geen actueel energieplan", "No current energy plan"), systemImage: "calendar.badge.clock")
            } description: {
                Text(goalText("Bekijk je metingen bij Vandaag of probeer het plan opnieuw te laden.",
                              "See your readings in Today or try loading the plan again."))
            } actions: {
                Button("Try again") { revision += 1 }
            }
        }
    }
}

private func phase(_ key: String) -> LocalizedStringKey {
    switch key {
    case "actual": "Measured"
    case "planned": "Expected"
    case "decision": "Decision"
    case "goal": "Target"
    case "outcome": "Outcome"
    case "advice": "Advice"
    default: "No reading"
    }
}

private func percent(_ value: Double?) -> String {
    EnergyFlow.batteryPercent(value)
}

private struct RecentWeekView: View {
    let pattern: BatteryDay.Pattern?
    @Environment(DashboardStore.self) private var store
    @Environment(NotificationRouter.self) private var router
    @State private var expanded = false
    @State private var days: [FinanceDay] = []
    @State private var selected: String?
    @State private var loading = false

    private func money(_ n: Double?) -> String { n?.formatted(.currency(code: "EUR")) ?? "—" }
    private func energy(_ n: Double?) -> String {
        n.map { $0.formatted(.number.precision(.fractionLength(2))) + " kWh" } ?? "—"
    }
    private var priced: [FinanceDay] { days.filter { $0.hasData && $0.savedEur != nil } }
    private var picked: FinanceDay? { days.first { $0.day == selected } ?? days.last }

    var body: some View {
        DisclosureGroup(goalText("Laatste 7 dagen", "Last 7 days"), isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: 12) {
                if loading {
                    ProgressView()
                } else if let day = picked {
                    let total = priced.compactMap(\.savedEur).reduce(0, +)
                    WeekReviewButton()
                    LabeledContent(goalText("Geschat accuvoordeel", "Estimated battery benefit"), value: money(priced.isEmpty ? nil : total))
                        .font(.headline)
                    Text("\(priced.count)/\(days.count) " + goalText("dagen met bedragen", "days priced") +
                         (priced.contains { $0.provisional == true } ? goalText(" · voorlopig", " · provisional") : ""))
                    bars
                    details(day)
                    if let p = pattern, p.days > 0, p.higher * 2 > p.days {
                        Text(goalText("Op \(p.higher) van \(p.days) vergelijkbare dagen gebruikte je ’s avonds meer stroom. Kijk of je de was kunt verplaatsen.",
                                      "On \(p.higher) of \(p.days) similar days you used more energy in the evening. Try moving your laundry."))
                    }
                    Button(goalText("Vraag het de assistent", "Ask the assistant")) { router.openAssistant(day: day) }
                        .buttonStyle(.bordered)
                } else {
                    Text(goalText("Geen weekgegevens beschikbaar.", "No weekly data available."))
                }
            }.font(.subheadline).padding(.vertical, 10)
        }
        .onChange(of: router.returnWeekDay, initial: true) { _, date in
            if let date {
                selected = date
                expanded = true
            }
        }
        .task(id: expanded) {
            guard expanded else { return }
            loading = true
            let snapshot = store.demoSessionActive ? store.monthlyFinance : try? await store.client?.recentWeek()
            guard !Task.isCancelled else { return }
            days = Array((snapshot?.days ?? []).suffix(7))
            loading = false
        }
    }

    private var bars: some View {
        let maxValue = max(0.01, priced.compactMap { $0.savedEur.map(abs) }.max() ?? 0)
        return HStack(spacing: 2) {
            ForEach(days) { day in
                let v = day.savedEur ?? 0
                let height = CGFloat(abs(v) / maxValue * 42)
                Button { selected = day.day } label: {
                    VStack {
                        ZStack {
                            Rectangle().fill(.secondary.opacity(0.3)).frame(height: 1)
                            RoundedRectangle(cornerRadius: 3)
                                .fill(v < 0 ? Color.orange : Color.accentColor)
                                .frame(width: 14, height: height)
                                .offset(y: v < 0 ? height/2 : -height/2)
                        }.frame(height: 88)
                        Text(String(day.day.suffix(2))).font(.caption.monospacedDigit())
                    }.frame(maxWidth: .infinity).padding(.vertical, 6)
                     .background(.tint.opacity(picked?.day == day.day ? 0.14 : 0), in: Capsule())
                }.buttonStyle(.plain)
                 .accessibilityLabel(day.day + " · " + money(day.savedEur))
                 .accessibilityAddTraits(picked?.day == day.day ? .isSelected : [])
            }
        }
    }

    @ViewBuilder private func details(_ day: FinanceDay) -> some View {
        Text(day.day + " · " + money(day.savedEur)).bold()
        if day.hasData {
            LabeledContent(goalText("Teruggeleverd", "Exported"), value: energy(day.gridExportKwh))
            LabeledContent(goalText("Uit de batterij", "From battery"), value: energy(day.batteryDischargeKwh))
            if day.savedEur != nil {
                DisclosureGroup(goalText("Hoe is dit berekend?", "How is this calculated?")) {
                    LabeledContent(goalText("Zonder batterij", "Without battery"), value: money(day.baselineCostEur))
                    LabeledContent(goalText("Netkosten", "Grid cost"), value: money(day.gridCostEur))
                    LabeledContent(goalText("Slijtage", "Wear"), value: money(day.batteryCostEur))
                }
            }
        } else {
            Text(goalText("Geen metingen", "No readings"))
        }
    }
}

private struct YesterdayReview: View {
    let review: BatteryDay.Review
    let theme: EMSTheme
    @State private var expanded = false

    private func symbol(_ kind: String) -> String {
        switch kind {
        case "home": "house"
        case "solar": "sun.max"
        case "battery": "battery.75percent"
        case "car": "car"
        case "profile": "person.crop.circle"
        default: "chart.line.uptrend.xyaxis"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            Label(goalText("Terugblik", "Day review"), systemImage: "clock.arrow.circlepath")
                .font(.subheadline.bold()).foregroundStyle(themeColor(theme.accent))
            Text(review.summary).font(.title3.bold())
            Text(review.note).font(.subheadline).foregroundStyle(.secondary)
            Divider()
            DisclosureGroup(isExpanded: $expanded) {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(Array(review.details.enumerated()), id: \.offset) { _, item in
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: symbol(item.kind))
                                .frame(width: 22).foregroundStyle(themeColor(theme.accent))
                                .accessibilityHidden(true)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(item.title).font(.subheadline.bold())
                                if let value = item.value { Text(value).monospacedDigit().font(.subheadline) }
                                Text(item.text).font(.footnote).foregroundStyle(.secondary)
                            }
                        }.accessibilityElement(children: .combine)
                    }
                }.padding(.vertical, 8).frame(maxWidth: .infinity, alignment: .leading)
            } label: {
                VStack(alignment: .leading, spacing: 4) {
                    Text(goalText("Plan en metingen", "Plan and readings")).font(.headline)
                    Text(review.coverage).font(.footnote).foregroundStyle(.secondary)
                }.frame(minHeight: 44)
            }.accessibilityIdentifier("dayReview.details")
        }
        .fixedSize(horizontal: false, vertical: true)
        .dashboardCard(theme, tint: themeColor(theme.accent).opacity(0.06))
        .accessibilityElement(children: .contain)
    }
}

private struct BatteryDayContent: View {
    let day: BatteryDay
    let theme: EMSTheme
    let personal: Bool
    let yesterday: Bool
    let openToday: () -> Void
    let refresh: () -> Void
    @State private var showsControl = false
    @State private var kwh = 1.0
    @Environment(\.dynamicTypeSize) private var size
    @Environment(DashboardStore.self) private var store
    @State private var minute: Int?
    @State private var specific: Int?
    @State private var more = false

    private var selected: Int { minute ?? day.initial }
    private var index: Int? {
        if let specific, day.events.indices.contains(specific), day.events[specific].minute == selected { return specific }
        if minute == nil, day.now == nil,
           let i = day.events.firstIndex(where: { $0.kind == "outcome" }) { return i }
        return day.eventIndex(at: selected)
    }
    private var accent: Color { themeColor(theme.accent) }

    private func pick(_ m: Int, event: Int? = nil) {
        minute = m == day.now && event == nil ? nil : m
        specific = event
        more = false
    }

    private func choose(_ i: Int) {
        if day.events.indices.contains(i) { pick(day.events[i].minute, event: i) }
    }

    var body: some View {
        DuoViewport { layout in
            if let table = layout.table {
                table.arrange {
                    ScrollView { chartPanel.padding(14) }
                } lower: {
                    ScrollView { decisions.padding(14) }
                }
            } else if let columns = layout.columns {
                columns.arrange {
                    ScrollView { chartPanel.padding(14) }
                } trailing: {
                    ScrollView { decisions.padding(14) }
                }
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        chartPanel
                        decisions
                    }.padding(14)
                }
            }
        }
        .sheet(isPresented: $showsControl) {
            if let client = store.client {
                BatteryControlSheet(client: client, watchOnly: store.snapshot?.status.writingState != .live) {
                    Task { await store.refresh(); refresh() }
                }
            }
        }
        .foregroundStyle(themeColor(theme.text))
        .accessibilityIdentifier("batteryDay.content")
    }

    private var chartPanel: some View {
        VStack(alignment: .leading, spacing: 14) {
            if personal, !yesterday, !store.isStale,
               let progress = store.snapshot?.batteryPlan.graph.goalProgress {
                GoalSummary(progress: progress, theme: theme) {
                    if store.client != nil && !store.demoSessionActive { showsControl = true }
                }
            }
            if personal, yesterday, let review = day.review {
                YesterdayReview(review: review, theme: theme)
            }
            if let point = day.nearest(selected) {
                graph(point).frame(maxWidth: .infinity)
            }
            if personal, !yesterday, store.client != nil, !store.demoSessionActive {
                Button { showsControl = true } label: {
                    Label(goalText("Batterij bedienen", "Control battery"), systemImage: "battery.75percent")
                        .padding(.horizontal, 16).frame(minHeight: 44)
                        .emsControlSurface(theme, interactive: true)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("personal.control")
            }
            if personal && !yesterday {
                RecentWeekView(pattern: day.pattern)
            }
            if personal, let shift = day.shift {
                comparison(shift)
            }
        }
    }

    private var decisions: some View {
        VStack(alignment: .leading, spacing: 14) {
            timeline.frame(maxWidth: .infinity)
            if personal, !yesterday, !store.isStale,
               let solar = store.snapshot?.energyStory.recentReview?.matchedSolar {
                VStack(alignment: .leading, spacing: 8) {
                    Label("Solar · matching intervals", systemImage: "sun.max").font(.headline)
                    LabeledContent("Forecast", value: solar.forecastKwh.formatted() + " kWh")
                    LabeledContent("Measured", value: solar.actualKwh.formatted() + " kWh")
                }.font(.subheadline).dashboardCard(theme)
            }
            if personal, let pattern = day.pattern {
                VStack(alignment: .leading, spacing: 8) {
                    Label(goalText("Jouw avondverbruik", "Your evening use"), systemImage: "moon.stars")
                        .font(.headline)
                    Text(goalText("Op \(pattern.higher) van de \(pattern.days) vorige vergelijkbare dagen gebruikte je ’s avonds meer stroom dan ’s middags.",
                                  "On \(pattern.higher) of \(pattern.days) previous matching days you used more energy in the evening than at midday."))
                    Text(goalText("Gemiddeld op dezelfde weekdag, zonder auto", "Average for the same weekday, excluding the car"))
                        .font(.footnote).foregroundStyle(themeColor(theme.muted))
                    LabeledContent("12:00–15:00", value: pattern.middayKwh.formatted() + " kWh")
                    LabeledContent("17:00–20:00", value: pattern.eveningKwh.formatted() + " kWh")
                }.font(.subheadline).dashboardCard(theme)
            }
        }
    }

    private func comparison(_ shift: BatteryDay.Shift) -> some View {
        let first = shift.firstRate * kwh
        let later = shift.laterRate * kwh
        let saving = abs(first - later).formatted(.currency(code: "EUR"))
        return VStack(alignment: .leading, spacing: 10) {
            Label(goalText("Wat als je later begint?", "What if you start later?"), systemImage: "clock")
                .font(.headline)
            Text(goalText("Een uur stroom van het net, gelijkmatig verdeeld. Je planning blijft hetzelfde.",
                          "One hour of steady grid use. Your schedule stays the same."))
                .font(.footnote).foregroundStyle(themeColor(theme.muted))
            Picker(goalText("Verbruik", "Energy use"), selection: $kwh) {
                ForEach([0.5, 1.0, 2.0], id: \.self) { amount in
                    Text(amount.formatted() + " kWh").tag(amount)
                }
            }.pickerStyle(.segmented)
                .sensoryFeedback(.selection, trigger: kwh)
                .accessibilityIdentifier("personal.kwh")
            LabeledContent(shift.first, value: first.formatted(.currency(code: "EUR")))
            LabeledContent(shift.later, value: later.formatted(.currency(code: "EUR")))
            Text(abs(first - later) < 0.005 ? goalText("Vrijwel dezelfde prijs", "Almost the same price") :
                    saving + (first > later ? goalText(" goedkoper", " cheaper") : goalText(" duurder", " more expensive")))
                .font(.headline).foregroundStyle(first > later ? accent : themeColor(theme.text))
                .accessibilityIdentifier("personal.result")
        }.monospacedDigit().dashboardCard(theme)
    }

    private func graph(_ point: BatteryDay.Point) -> some View {
        let i = index ?? -1
        let previous = i >= 0 && day.events[i].minute < selected ? i : i - 1
        let tariff = point.price.map {
            $0.formatted(.currency(code: "EUR").precision(.fractionLength(2...3))) + "/kWh"
        } ?? "—"
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(point.time).monospacedDigit()
                Text(point.minute == day.now ? "Now" : phase(point.kind))
                Spacer()
                if selected != day.now {
                    Button("Now") {
                        if let now = day.now { pick(now) } else { openToday() }
                    }.buttonStyle(.bordered).buttonBorderShape(.capsule)
                }
            }.font(.subheadline.bold()).foregroundStyle(accent)
            let metrics = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading))
                : AnyLayout(HStackLayout())
            metrics {
                Text(percent(point.soc)).font(.title.bold().monospacedDigit())
                Text(tariff).font(.footnote).foregroundStyle(themeColor(theme.muted))
                HStack(spacing: 2) {
                    Button { choose(previous) } label: {
                        Image(systemName: "chevron.left").frame(width: 44, height: 44)
                    }.disabled(previous < 0).accessibilityLabel("Previous decision")
                    Button { choose(i+1) } label: {
                        Image(systemName: "chevron.right").frame(width: 44, height: 44)
                    }.disabled(i+1 >= day.events.count).accessibilityLabel("Next decision")
                }.emsControlSurface(theme, interactive: true)
            }
            if selected == day.now, let snapshot = store.snapshot, !store.demoSessionActive {
                let flow = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
                Text("Live · " + meterHeadline(store.isStale ? nil : flow.battery))
                    .font(.subheadline)
            }
            BatteryDayChart(day: day, selected: point, theme: theme) { pick($0) }
                .accessibilityValue(point.time + ", " + percent(point.soc) + ", " + tariff)
            let legend = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading))
                : AnyLayout(HStackLayout(spacing: 9))
            legend {
                Label("Measured", systemImage: "minus").foregroundStyle(accent)
                if day.now != nil {
                    HStack(spacing: 4) {
                        Path { path in
                            path.move(to: CGPoint(x: 0, y: 1))
                            path.addLine(to: CGPoint(x: 16, y: 1))
                        }.stroke(accent, style: StrokeStyle(lineWidth: 2, dash: [4, 2]))
                            .frame(width: 16, height: 2)
                        Text("Forecast")
                    }.foregroundStyle(accent)
                }
                Label("Price", systemImage: "chart.bar.fill").foregroundStyle(themeColor(theme.warningText))
            }.font(.caption)
            Divider()
            if let index {
                let event = day.events[index]
                HStack { Text(event.time); Text(phase(event.kind)) }.font(.caption).foregroundStyle(themeColor(theme.muted))
                Text(event.title).font(.headline)
                Text(event.why).font(.subheadline)
                if !event.detail.isEmpty {
                    let changes = ["sun", "change"].contains(event.icon)
                    let heading: LocalizedStringKey = changes ? "What changed?" : "More detail"
                    DisclosureGroup(heading, isExpanded: $more) {
                        Text(event.detail).frame(maxWidth: .infinity, alignment: .leading)
                    }.font(.subheadline)
                }
            } else {
                Text("No decisions recorded by this time.").font(.subheadline)
            }
            if let goal = day.goal {
                Divider()
                Label(percent(goal.target) + " · " +
                      (goal.nextDay ? String(localized: "Tomorrow") + " " : "") + goal.due,
                      systemImage: "flag.fill").font(.headline).foregroundStyle(accent)
                Text(goal.status).font(.subheadline)
            }
        }
        .dashboardCard(theme)
    }

    private func symbol(_ icon: String) -> String {
        switch icon {
        case "solar_charge", "sun": "sun.max"
        case "goal": "flag"
        case "grid_charge": "bolt"
        case "discharge": "house"
        case "change": "arrow.triangle.2.circlepath"
        case "warning": "exclamationmark.triangle"
        default: "battery.50percent"
        }
    }

    private var timeline: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("EMS decisions").font(.headline)
            if store.demoSessionActive { Text("Demo").font(.caption) }
            else { Text(day.date).font(.caption).foregroundStyle(themeColor(theme.muted)) }
            if day.events.isEmpty { Text("No decisions yet.") }
            ForEach(day.events.indices, id: \.self) { i in
                let event = day.events[i]
                let active = index == i
                Button { choose(i) } label: {
                    HStack(alignment: .top, spacing: 10) {
                        VStack(spacing: 2) {
                            Image(systemName: symbol(event.icon)).font(.subheadline)
                                .frame(width: 30, height: 30)
                                .foregroundStyle(active ? themeColor(theme.panel) : accent)
                                .background(active ? accent : themeColor(theme.background), in: Circle())
                            if i < day.events.count - 1 {
                                Rectangle().fill(accent.opacity(0.25)).frame(width: 1.5)
                            }
                        }
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(event.time).monospacedDigit()
                                Text(phase(event.kind))
                                if let measured = event.measured { Text(percent(measured)) }
                            }.font(.caption).foregroundStyle(themeColor(theme.muted))
                            Text(event.title).font(.subheadline.bold())
                                .foregroundStyle(active ? accent : themeColor(theme.text))
                            Text(event.why).font(.subheadline)
                            if active && !event.detail.isEmpty {
                                Text(event.detail).font(.footnote).foregroundStyle(themeColor(theme.muted))
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(9)
                    .background(accent.opacity(active ? 0.11 : 0), in: RoundedRectangle(cornerRadius: 15))
                    .contentShape(Rectangle())
                }
                .buttonStyle(EMSPressStyle())
                .accessibilityAddTraits(active ? .isSelected : [])
                .accessibilityIdentifier("batteryDay.event.\(i)")
            }
        }.dashboardCard(theme)
    }
}

/// Both plots share one elapsed-minute domain. No connection across missing quarters.
private struct BatteryDayChart: View {
    let day: BatteryDay
    let selected: BatteryDay.Point
    let theme: EMSTheme
    let pick: (Int) -> Void

    var body: some View {
        GeometryReader { geo in
            let width = max(1, geo.size.width - 44)
            Canvas { context, _ in
                draw(&context, width: width)
            }
            .contentShape(Rectangle())
            .simultaneousGesture(DragGesture(minimumDistance: 0).onChanged { gesture in
                guard abs(gesture.translation.height) <= abs(gesture.translation.width) else { return }
                let m = Int(((gesture.location.x - 36) / width * CGFloat(day.duration)).rounded())
                if let point = day.nearest(m) { pick(point.minute) }
            })
        }
        .frame(height: 228)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Battery level and electricity price")
        .accessibilityIdentifier("batteryDay.chart")
        .accessibilityAdjustableAction { direction in
            guard let i = day.points.firstIndex(where: { $0.minute == selected.minute }) else { return }
            let next = i + (direction == .increment ? 1 : -1)
            if day.points.indices.contains(next) { pick(day.points[next].minute) }
        }
    }

    private func draw(_ ctx: inout GraphicsContext, width: CGFloat) {
        let muted = themeColor(theme.muted), accent = themeColor(theme.accent)
        func x(_ m: Int) -> CGFloat { 36 + width * CGFloat(m) / CGFloat(day.duration) }
        func y(_ pct: Double) -> CGFloat { 134 - CGFloat(pct) * 1.14 }
        func line(_ a: CGPoint, _ b: CGPoint, _ color: Color, _ stroke: CGFloat, dash: [CGFloat] = []) {
            var path = Path()
            path.move(to: a)
            path.addLine(to: b)
            ctx.stroke(path, with: .color(color), style: StrokeStyle(lineWidth: stroke, dash: dash))
        }
        func label(_ text: String, _ left: CGFloat, _ top: CGFloat, anchor: UnitPoint = .leading) {
            ctx.draw(Text(text).font(.system(size: 11)).foregroundColor(muted),
                     at: CGPoint(x: left, y: top), anchor: anchor)
        }
        func dot(_ at: CGPoint, color: Color, r: CGFloat) {
            ctx.fill(Path(ellipseIn: CGRect(x: at.x-r,y: at.y-r,width: 2*r,height: 2*r)), with: .color(color))
        }
        for value in [0,50,100] {
            let h = y(Double(value))
            label("\(value)%", 0, h)
            line(CGPoint(x:36,y:h), CGPoint(x:x(day.duration),y:h), muted.opacity(0.25), 1)
        }
        let prices = day.points.compactMap(\.price)
        let low = min(prices.min() ?? 0, 0), high = max(prices.max() ?? 0, 0)
        func priceY(_ rate: Double) -> CGFloat { 201 - 47 * CGFloat((rate-low)/max(0.00001, high-low)) }
        let zero = priceY(0)
        label("€/kWh", 0, 175)
        line(CGPoint(x:36,y:zero),CGPoint(x:x(day.duration),y:zero),muted.opacity(0.35),1)
        var previous: CGPoint?
        var measured = Path()
        var forecast = Path()
        for point in day.points {
            let left = x(point.minute)
            if point.minute.isMultiple(of: 15) {
                if let price = point.price {
                    let bar = CGRect(x:left,y:min(priceY(price),zero),width:max(1,x(15)-37),
                                     height:abs(priceY(price)-zero))
                    ctx.fill(Path(bar), with: .color(themeColor(theme.amber).opacity(0.75)))
                }
                if ["00:00","06:00","12:00","18:00"].contains(point.time) {
                    label(point.time, left, 217, anchor: point.minute == 0 ? .leading : .center)
                }
                if point.soc == nil { previous = nil }
            }
            if let soc = point.soc {
                let here = CGPoint(x:left,y:y(soc))
                if point.kind == "actual" {
                    if previous == nil { measured.move(to: here) } else { measured.addLine(to: here) }
                    dot(here,color:accent,r:1.3)
                } else {
                    if let previous {
                        if forecast.currentPoint != previous { forecast.move(to: previous) }
                        forecast.addLine(to: here)
                    } else { forecast.move(to: here) }
                }
                previous = here
            }
        }
        ctx.stroke(measured, with: .color(accent), lineWidth: 2.4)
        ctx.stroke(forecast, with: .color(accent), style: StrokeStyle(lineWidth: 2.4, dash: [5,4]))
        label("24:00", x(day.duration), 217, anchor: .trailing)
        let markers = day.events.filter { $0.kind == "goal" || $0.kind == "outcome" }
        for event in markers {
            if let target = event.target {
                let p = CGPoint(x:x(event.minute),y:y(target))
                line(p,CGPoint(x:p.x,y:134),muted,1,dash:[2,3])
                dot(p,color:themeColor(theme.text),r:3)
                if markers.count == 1 {
                    label(percent(target) + " · " + event.time,
                          min(x(day.duration)-40, max(76,p.x)), p.y-10, anchor: .center)
                }
            }
        }
        let mark = x(selected.minute)
        line(CGPoint(x:mark,y:16),CGPoint(x:mark,y:201),themeColor(theme.text),1)
        if let soc = selected.soc {
            dot(CGPoint(x:mark,y:y(soc)),color:themeColor(theme.text),r:5)
            dot(CGPoint(x:mark,y:y(soc)),color:accent,r:3)
        }
    }
}
