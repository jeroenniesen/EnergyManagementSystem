import EMSControlCore
import SwiftUI

enum DaySection { case all, overview, remaining }

struct MyDayView<Advice: View, Savings: View, Schedule: View, Timeline: View>: View, DayPresentation {
    let snapshot: MobileDashboardSnapshot
    let manual: Bool
    let theme: EMSTheme
    let paired: Bool
    var section: DaySection = .all
    @Binding var editing: Bool
    let showGuide: () -> Void
    @ViewBuilder let timeline: () -> Timeline
    @ViewBuilder let advice: () -> Advice
    @ViewBuilder let savings: () -> Savings
    @ViewBuilder let schedule: () -> Schedule
    @Environment(NotificationRouter.self) private var router
    @Environment(DashboardStore.self) var store
    @Environment(\.dynamicTypeSize) private var size
    @AppStorage("ems.dashboard.myDay.v1") private var stored = ""
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var preferences = AdvicePreferences()
    private var layout: DayLayout { DayLayout(stored) }
    private var summaryInOverview: Bool {
        layout.order.first(where: { $0 != .decisions && !layout.hidden.contains($0) }) == .summary
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if section != .remaining {
                heading
                if editing { editor.transition(.opacity) }
            }
            if section == .overview {
                if summaryInOverview { summary }
            } else {
                remainingCards
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var heading: some View {
        ViewThatFits(in: .horizontal) {
            HStack { headingLinks }.fixedSize(horizontal: true, vertical: false)
            VStack(alignment: .leading) { headingLinks }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private var headingLinks: some View {
        Button { router.openDay() } label: {
            HStack(spacing: 5) { Text("My day"); Image(systemName: "chevron.right").font(.caption) }
                .font(.headline).frame(minHeight: 44)
        }.accessibilityIdentifier("personal.openDay")
        Button(snapshot.firstWeekDay.map { goalText("Eerste week · dag ", "First week · day ") + String($0) + "/7" } ?? goalText("Wegwijs", "Guide"), action: showGuide)
            .font(.subheadline.weight(.semibold))
            .frame(minWidth: 44, minHeight: 44)
            .accessibilityIdentifier("myDay.guide")
        Button {
            withAnimation(EMSMotion.disclosure(reduceMotion)) { editing.toggle() }
        } label: {
            Text(editing ? "Done" : "Customize")
                .font(.subheadline.weight(.semibold))
                .padding(.horizontal, 14).frame(minHeight: 44)
                .emsControlSurface(theme, interactive: true)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("myDay.customize")
    }

    private var remainingCards: some View {
        ForEach(layout.order, id: \.self) { card in
            if !layout.hidden.contains(card) {
                switch card {
                case .summary:
                    if section == .all || !summaryInOverview {
                        summary.dashboardCard(theme, tint: themeColor(theme.accent).opacity(0.09))
                    }
                case .decisions:
                    if !layout.decisionsAtHome { timeline() }
                case .advice:
                    if paired { pairedAdvice } else { advice() }
                case .savings: savings()
                }
            } else if card == .advice {
                // Hiding advice never hides the battery and car controls.
                schedule()
            }
        }
    }

    private var pairedAdvice: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .top, spacing: 16) {
                advice().frame(minWidth: 272, maxWidth: .infinity)
                schedule().frame(minWidth: 272, maxWidth: .infinity)
            }
            VStack(spacing: 14) {
                advice()
                schedule()
            }
        }
    }

    private func title(_ card: DayLayout.Card) -> LocalizedStringKey {
        switch card {
        case .summary: "Day summary"
        case .decisions: "Decisions"
        case .advice: "Advice"
        case .savings: "Savings"
        }
    }

    private func change(_ update: (inout DayLayout) -> Void) {
        var next = layout
        update(&next)
        withAnimation(EMSMotion.disclosure(reduceMotion)) { stored = next.stored }
    }

    private var editor: some View {
        VStack(alignment: .leading, spacing: 6) {
            DayHouseSettings()
            ForEach(layout.order, id: \.self) { card in
                let row = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout())
                row {
                    Toggle(title(card), isOn: Binding(
                        get: { !layout.hidden.contains(card) },
                        set: { value in change { $0.setVisible(card, visible: value) } }
                    ))
                    .accessibilityIdentifier("myDay.toggle." + card.rawValue)
                    HStack(spacing: 0) {
                        ForEach([-1, 1], id: \.self) { step in
                            Button {
                                change { $0.move(card, by: step) }
                            } label: {
                                Image(systemName: step < 0 ? "arrow.up" : "arrow.down")
                                    .frame(width: 44, height: 44)
                            }
                            .accessibilityLabel(step < 0 ? Text("Move up") : Text("Move down"))
                            .accessibilityValue(Text(title(card)))
                            .disabled(card == (step < 0 ? layout.order.first : layout.order.last))
                        }
                    }
                }
                Divider()
            }
            Button("Restore defaults") { withAnimation(EMSMotion.disclosure(reduceMotion)) { stored = "" } }
                .frame(minHeight: 44)
                .accessibilityIdentifier("myDay.restore")
        }.dashboardCard(theme)
    }

    private func value(_ label: String, _ amount: Double?, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.subheadline).foregroundStyle(.secondary)
            Text(amount?.formatted(.currency(code: "EUR")) ?? "—")
                .font(.title3.bold().monospacedDigit()).foregroundStyle(color)
                .minimumScaleFactor(0.8)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private var showSurplus: Bool {
        guard !store.isStale, !manual, !paused, goal == nil, !layout.hidden.contains(.advice),
              snapshot.carPlan.focus == nil, snapshot.carPlan.departureState != .waiting,
              snapshot.carPlan.departureState != .check, !preferences.custom(store.priceOverview?.personalDay, at: Date())
        else { return false }
        let flow = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
        return flow.exportingSolar
    }

    private var summary: some View {
        let hour = HomeWeek.calendar(snapshot.carPlan).component(.hour, from: store.demoSessionActive ? snapshot.generatedAt : Date())
        let evening = hour >= 18 || hour < 5
        let greeting: LocalizedStringKey = evening ? "Good evening" : hour < 12 ? "Good morning" : "Good afternoon"
        let plan = snapshot.batteryPlan
        return VStack(alignment: .leading, spacing: 10) {
            Text(greeting).font(.headline)
            if showSurplus {
                Text(goalText("Je levert nu zonnestroom terug. Een goed moment om een apparaat aan te zetten.",
                              "You’re exporting solar power. Now is a good time to run an appliance."))
                    .font(.subheadline)
            } else if snapshot.carPlan.focus == nil, !store.isStale, !store.demoSessionActive, (5..<12).contains(hour),
               !layout.hidden.contains(.advice),
               !preferences.custom(store.priceOverview?.personalDay,at:Date()),
               case let .wait(start, _, saving)? = store.washAdvice(at: Date()).advice {
                Button {
                    router.openNotification(key: "appliance_tip")
                } label: {
                    Label(goalText("Wasmoment", "Laundry") + " · " +
                          start.formatted(.dateTime.weekday().hour().minute()) + " · ≈ " +
                          saving.formatted(.currency(code: "EUR")), systemImage: "washer")
                        .font(.subheadline.bold()).frame(minHeight: 44)
                }.buttonStyle(.borderless)
            }
            if !store.isStale, let p = plan.graph.goalProgress {
                GoalReceipt(progress: p)
            }
            if evening {
                Button(goalText("Bekijk mijn dag en week", "Review my day and week")) { router.openDay() }
                    .buttonStyle(.borderless).font(.subheadline.bold()).frame(minHeight: 44)
            }
            if !store.isStale {
                let watts = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness).battery
                if !layout.decisionsAtHome {
                    Text(meterHeadline(watts)).font(.title3.bold())
                }
                if (!layout.decisionsAtHome || size.isAccessibilitySize), let progress = plan.graph.goalProgress, progress.state == "risk" {
                    Text(goalText("Je laaddoel is in gevaar. Bekijk je opties.", "Your charge target is at risk. Review your options."))
                        .font(.subheadline.bold()).foregroundStyle(themeColor(theme.warningText))
                } else if watts != nil && !layout.decisionsAtHome {
                    Text(explanation(watts)).font(.subheadline)
                }
                if let goal, !layout.decisionsAtHome || size.isAccessibilitySize {
                    Button { router.openDay() } label: {
                        HStack {
                            Text(goal.titleText).multilineTextAlignment(.leading)
                            Image(systemName: "chevron.right").font(.caption)
                        }.font(.subheadline.bold()).frame(minHeight: 44)
                    }
                } else if section == .all && !layout.decisionsAtHome, !manual, !paused, let block = upcoming.first,
                          let start = ISOTimestamp.parse(block.start) {
                    Text(clock(start) + " · " + timelineCopy(block.action).0).font(.subheadline.bold())
                }
            }
            if !store.isStale { UsageNote(data:store.priceOverview?.personalDay) }
            let saved = store.isStale ? nil : snapshot.finance.totals.savedEur
            let extra = (saved ?? 0) < 0
            let estimate = store.isStale || paused || manual || snapshot.status.pricesKind == "fixed_backup"
                ? nil : snapshot.savings.todayEur
            if let saved {
                value(extra ? goalText("Extra kosten tot nu toe", "Extra cost so far")
                            : goalText("Bespaard tot nu toe", "Saved so far"), abs(saved), color: .primary)
                Text(goalText("Berekend uit metingen en een schatting zonder thuisaccu", "Based on readings and an estimate without a home battery"))
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if saved != nil || estimate != nil {
                DisclosureGroup(extra ? goalText("Waarom extra kosten?", "Why the extra cost?") : goalText("Berekening en prijsvoordeel", "Calculation and price benefit")) {
                    if extra { ExtraCostReason(totals:snapshot.finance.totals) }
                    if let estimate {
                        value(goalText("Geschat prijsvoordeel", "Estimated price benefit"), estimate, color: .primary)
                    }
                    Text(goalText("We vergelijken je kosten vandaag met hetzelfde huis zonder batterij. We tellen batterijslijtage mee. Laden kost nu geld. Het voordeel kan later komen.",
                                  "We compare today’s costs, including battery wear, with the same home without a battery. Charging costs money now and can pay off later."))
                    Text(goalText("Het prijsvoordeel is een aparte schatting voor goedkoop laden en later gebruiken. Tel de bedragen niet bij elkaar op.",
                                  "The price benefit estimates what charging at low prices and using the energy later could save. The two amounts do not add up to a total."))
                }.font(.footnote).fixedSize(horizontal: false, vertical: true)
            }
            if store.isStale {
                Text("Waiting for fresh data.").font(.footnote)
            } else if evening, let solar = snapshot.energyStory.recentReview?.matchedSolar {
                Text("Solar · matching intervals").font(.footnote.bold())
                LabeledContent("Forecast", value: kWh(solar.forecastKwh)).font(.footnote)
                LabeledContent("Measured", value: kWh(solar.actualKwh)).font(.footnote)
            } else if goal == nil, !manual, !paused, let goal = plan.targetSocPct,
                      let deadline = plan.targetDeadline.flatMap(ISOTimestamp.parse), deadline > snapshot.generatedAt {
                LabeledContent("Battery target", value: "\(Int(goal.rounded()))% · \(clock(deadline))").font(.footnote)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("myDay.summary")
    }
}

@MainActor private protocol DayPresentation {
    var snapshot: MobileDashboardSnapshot { get }
    var manual: Bool { get }
    var store: DashboardStore { get }
}

private extension DayPresentation {
    var upcoming: [BatteryPlanActionBlock] {
        store.demoSessionActive ? DemoDataStore.houseActions(snapshot.energyStory)
            : snapshot.batteryPlan.nextActions(after: snapshot.generatedAt)
    }

    var paused: Bool {
        let plan = snapshot.batteryPlan
        return plan.currentAction == "paused" || ["data_stale", "paused_safely"].contains(plan.status)
    }

    func clock(_ date: Date) -> String {
        date.formatted(.dateTime.weekday(.abbreviated).hour().minute())
    }

    func kWh(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...2))) + " kWh"
    }

    var goal: ChargeGoal? { snapshot.batteryPlan.graph.chargeGoal }

    func percent(_ value: Double?) -> String {
        EnergyFlow.batteryPercent(value)
    }

    func explanation(_ watts: Double?) -> String {
        let plan = snapshot.batteryPlan
        if paused { return String(localized: "EMS is waiting until it can safely take control.") }
        if manual && (goal == nil || goal?.state == "paused") { return String(localized: "Manual control takes priority.") }
        if snapshot.status.writingState != .live {
            return String(localized: "Advice only. EMS is not controlling the battery.")
        }
        if let goal {
            if let start = goal.begins, start > snapshot.generatedAt {
                return String(localized: "EMS is waiting for the planned charging period.")
            }
            if goal.state == "planned" { return String(localized: "EMS is planning around your charge target.") }
            if goal.state == "met" { return String(localized: "No top-up is needed for your target right now.") }
            return goal.statusText
        }
        let reserve = abs(watts ?? .infinity) <= 50 && (plan.currentSocPct ?? 101) <= plan.reserveSocPct
        if plan.currentReason.localizedCaseInsensitiveContains("spread below break-even") {
            if reserve {
                return String(localized: "The battery is at its reserve. Buying power for later would not pay off right now.")
            }
            return String(localized: "The price difference is too small to cover the cost of charging and discharging.")
        }
        if plan.currentAction == "hold" { return String(localized: "EMS is saving the stored energy for later.") }
        if reserve {
            return String(localized: "The battery is at its reserve. The grid covers what solar cannot supply.")
        }
        return timelineCopy(plan.currentAction).1
    }

}

/// Reused inside the house, across the fold, or in a resident's custom card order.
struct BatteryTimeline: View, DayPresentation {
    let snapshot: MobileDashboardSnapshot
    let manual: Bool
    let theme: EMSTheme
    let frames: [EnergyFlow.Frame]
    let selected: EnergyFlow.Frame?
    var wide = false
    var embedded = true
    let sky: SkyTimes?
    let showHouse: (() -> Void)?
    let pick: (EnergyFlow.Frame?) -> Void
    @Environment(DashboardStore.self) var store
    @Environment(\.dynamicTypeSize) private var size
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var expanded = false
    @State private var history = false
    @State private var showDay = false
    @State private var previewAboveViewport = false

    private func stepTime(_ time: Date) -> String {
        if Calendar.current.isDate(time, inSameDayAs: snapshot.generatedAt) {
            return time.formatted(date: .omitted, time: .shortened)
        }
        return clock(time)
    }

    private struct Entry: Identifiable {
        let time, title, why: String
        let step: EnergyFlow.Step?
        let detail: String?
        let id, symbol: String

        init(_ time: String, _ title: String, _ why: String, step: EnergyFlow.Step? = nil,
             detail: String? = nil, id: String, symbol: String) {
            self.time = time
            self.title = title
            self.why = why
            self.step = step
            self.detail = detail
            self.id = id
            self.symbol = symbol
        }

        func isActive(_ selected: EnergyFlow.Frame?) -> Bool {
            guard let step else { return selected == nil }
            return selected.map(step.contains) ?? false
        }
    }

    private func target(for entry: Entry) -> EnergyFlow.Frame? {
        entry.step.flatMap { candidate -> EnergyFlow.Frame? in
            if case .target = candidate, goal?.state != "planned" && goal?.state != "shortfall" { return nil }
            if case .recorded = candidate { return frames.first(where: candidate.matches) }
            guard !paused else { return nil }
            return frames.first(where: candidate.matches)
        }
    }

    @ViewBuilder private func explanation(for entry: Entry) -> some View {
        Text(entry.why).foregroundStyle(.secondary)
        if let detail = entry.detail { Text(detail).font(.footnote).foregroundStyle(.secondary) }
    }

    private func level(for entry: Entry, live: EnergyFlow) -> Double? {
        if entry.step == nil {
            return live.battery == nil ? nil : snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct
        }
        // Never substitute the requested percentage for a missing forecast.
        return target(for: entry)?.batteryLevel(goal: goal)
    }

    private func compactTimes(_ entries: [Entry], live: EnergyFlow) -> some View {
        HStack(alignment: .top, spacing: 3) {
            ForEach(entries) { entry in
                let active = entry.isActive(selected)
                let level = level(for: entry, live: live)
                Button { pick(target(for: entry)) } label: {
                    VStack(spacing: 3) {
                        Text(entry.time).font(.caption).foregroundStyle(active ? themeColor(theme.accent) : .secondary)
                        Text(percent(level))
                            .font(.subheadline.bold())
                            .lineLimit(1).minimumScaleFactor(0.85)
                    }
                    .monospacedDigit()
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 6)
                    .frame(maxWidth: .infinity, minHeight: 48)
                    .background(themeColor(theme.accent).opacity(active ? 0.13 : 0),
                                in: RoundedRectangle(cornerRadius: 12))
                    .overlay {
                        if active {
                            RoundedRectangle(cornerRadius: 12)
                                .stroke(themeColor(theme.accent).opacity(0.55), lineWidth: 1)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(entry.time + " · " + entry.title)
                .accessibilityValue(percent(level))
                .accessibilityHint(Text("Show this time in the house"))
                .accessibilityAddTraits(active ? .isSelected : [])
                .accessibilityIdentifier(entry.id)
            }
        }
        .animation(EMSMotion.feedback(reduceMotion), value: selected?.time)
    }

    @ViewBuilder private func row(_ entry: Entry, live: EnergyFlow) -> some View {
        let target = target(for: entry)
        let enabled = entry.step == nil || target != nil
        let active = entry.isActive(selected)
        let tint = themeColor(active ? theme.accent : theme.muted)
        let layout = size.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 5))
            : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 8))
        let content = layout {
            Text(entry.time).font(.caption.weight(.semibold)).foregroundStyle(tint).monospacedDigit()
                .frame(width: wide ? 55 : nil, alignment: .leading)
                .frame(minWidth: 42, alignment: .leading)
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                if wide {
                    Circle().fill(active ? tint : themeColor(theme.panel))
                        .frame(width: 8, height: 8)
                        .overlay { Circle().stroke(tint, lineWidth: 1) }
                        .background { if active { Circle().fill(tint.opacity(0.22)).padding(-4) } }
                        .alignmentGuide(.firstTextBaseline) { $0.height + 1 }
                        .accessibilityHidden(true)
                } else {
                    Image(systemName: entry.symbol).frame(width: 18).foregroundStyle(tint).accessibilityHidden(true)
                }
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline, spacing: 5) {
                        Text(entry.title).font(.subheadline.weight(.semibold))
                            .foregroundStyle(active ? tint : themeColor(theme.text))
                        if wide, !size.isAccessibilitySize, let value = level(for: entry, live: live),
                           entry.id != "myDay.ready", entry.id != "myDay.deadline" {
                            Spacer(minLength: 0)
                            Text(percent(value)).font(.caption.bold()).monospacedDigit().foregroundStyle(tint)
                        }
                        if enabled {
                            Image(systemName: active ? "checkmark.circle.fill" : "chevron.right")
                                .font(.caption).frame(width: 14).foregroundStyle(tint).accessibilityHidden(true)
                        }
                    }
                    if !enabled || expanded { explanation(for: entry) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .multilineTextAlignment(.leading)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
        .background(alignment: .leading) {
            if wide {
                Rectangle().fill(themeColor(theme.line)).frame(width: 1).offset(x: 66.5)
            }
        }
        .padding(.horizontal, 7)
        .background(tint.opacity(active ? 0.11 : 0), in: RoundedRectangle(cornerRadius: 13))
        .animation(EMSMotion.feedback(reduceMotion), value: active)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        if enabled {
            Button { pick(target) } label: { content }
                .buttonStyle(.plain)
                .accessibilityAddTraits(active ? .isSelected : [])
                .accessibilityHint(Text("Show this time in the house"))
                .accessibilityIdentifier(entry.id)
        } else {
            content
        }
    }

    private func sources(_ flow: EnergyFlow) -> String? {
        guard let battery = flow.battery, abs(battery) <= 50, let grid = flow.grid, grid < 0, let solar = flow.solar, solar < 0 else { return nil }
        return String(localized: "Solar \(Int(-solar.rounded())) W · From grid \(Int(-grid.rounded())) W")
    }

    var body: some View {
        let plan = snapshot.batteryPlan
        let flow = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
        return VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("Battery").font(.headline).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 4)
                if !store.isStale {
                    Button {
                        withAnimation(EMSMotion.disclosure(reduceMotion)) { expanded.toggle() }
                    } label: {
                        Text(expanded ? String(localized: "Show less") : goalText("Waarom?", "Why?"))
                            .font(.subheadline.weight(.semibold)).frame(minHeight: 44)
                    }
                    .accessibilityIdentifier("myDay.more")
                }
            }
            if store.isStale {
                Text("Waiting for fresh data.")
            } else {
                if !manual, !paused, goal == nil, let night = plan.graph.nightly {
                    NightlyCaption(night: night).frame(maxWidth: .infinity, alignment: .leading).padding(.bottom, 8)
                }
                let entries = entries(for: flow)
                if let showHouse, entries.contains(where: { target(for: $0) != nil }) {
                    housePreview(live: flow, action: showHouse)
                        .onGeometryChange(for: Bool.self) { proxy in
                            proxy.frame(in: .scrollView).maxY < 44
                        } action: { previewAboveViewport = $0 }
                }
                // Keep all non-interactive explanations and large text in the full list.
                let compact = !expanded && size <= .xLarge && entries.count > 1
                    && entries.allSatisfy { $0.step == nil || target(for: $0) != nil }
                if compact {
                    compactTimes(entries, live: flow)
                } else {
                    ForEach(entries) { entry in row(entry, live: flow) }
                }
                // Put changing text below the controls to keep tap targets in place.
                if !expanded {
                    let active = entries.first { $0.isActive(selected) }
                    let next = entries.drop(while: { $0.step != nil }).dropFirst().first
                    if let showHouse, selected != nil, previewAboveViewport {
                        Button(action: showHouse) {
                            Label(String(localized: "View house"), systemImage: "house")
                                .font(.subheadline.bold()).frame(minHeight: 44)
                        }
                        .accessibilityIdentifier("myDay.revealHouse")
                    }
                    if compact, let entry = selected == nil ? next : active {
                        Text(entry.time + " · " + entry.title)
                            .font(.subheadline).foregroundStyle(.secondary)
                            .padding(.vertical, 8)
                            .accessibilityIdentifier("myDay.reason")
                    }
                } else if !manual, !paused, let amount = plan.reason?.expectedBenefit?.eur {
                    DisclosureGroup("What could this plan save?") {
                        Text(amount.formatted(.currency(code: "EUR"))).frame(maxWidth: .infinity, alignment: .leading)
                    }.padding(.bottom, 6)
                }
            }
            if expanded, embedded, !store.isStale, selected == nil, !frames.isEmpty {
                HouseComparison(snapshot: snapshot, frames: frames, selected: nil, theme: theme)
            }
            Divider().padding(.vertical, 8)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 14) { links }.fixedSize(horizontal: true, vertical: false)
                VStack(alignment: .leading, spacing: 4) { links }
            }
            .sheet(isPresented: $showDay) { BatteryDaySheet(theme: theme, planTime: selected.flatMap { $0.measured ? nil : $0.time }) }
            if history {
                if let solar = snapshot.energyStory.recentReview?.matchedSolar {
                    Text("Solar · matching intervals").bold().padding(.top, 10)
                    LabeledContent("Forecast", value: kWh(solar.forecastKwh))
                    LabeledContent("Measured", value: kWh(solar.actualKwh))
                }
                BatteryHistoryView().padding(.top, 10)
            }
        }
        .font(.subheadline)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("myDay.timeline")
    }

    @ViewBuilder private var links: some View {
        Button { showDay = true } label: {
            Label(selected?.measured == false ? goalText("Bekijk energieplan", "View energy plan")
                  : String(localized: "Explore the day"), systemImage: "chart.xyaxis.line")
                .font(.subheadline.weight(.semibold)).frame(minHeight: 44)
        }
        .accessibilityIdentifier("myDay.explore")
        Button { withAnimation(EMSMotion.disclosure(reduceMotion)) { history.toggle() } } label: {
            Label(history ? "Close history" : "Earlier decisions", systemImage: "clock.arrow.circlepath")
                .frame(minHeight: 44)
        }
        .accessibilityIdentifier("myDay.history")
    }

    private func entries(for flow: EnergyFlow) -> [Entry] {
        var result: [Entry] = []
        if let previous = snapshot.energyStory.recent.last(where: {
            guard let time = ISOTimestamp.parse($0.start) else { return false }
            return time < snapshot.generatedAt
        }), let start = ISOTimestamp.parse(previous.start) {
            let title = recordedHeadline(-previous.batteryW)
            result.append(Entry(stepTime(start), title, String(localized: "Measured") + " · " + percent(previous.socPct),
                step: .recorded(start), id: "myDay.measured", symbol: "clock"))
        }
        result.append(Entry(String(localized: "Now"), meterHeadline(flow.battery), explanation(flow.battery),
            detail: sources(flow), id: "myDay.now", symbol: "waveform.path.ecg"))
        if let goal, let due = goal.due {
            if let start = goal.begins, start > snapshot.generatedAt, goal.state == "planned" {
                result.append(Entry(stepTime(start), String(localized: "Planned charging"),
                    String(localized: "EMS chose this time to reach your target within your price limit."),
                    step: .charging(start), id: "myDay.charge", symbol: "bolt"))
            }
            if let ready = goal.expected, ready > snapshot.generatedAt, ready != goal.begins, ready < due {
                result.append(Entry(stepTime(ready), String(localized: "Forecast") + " · " + percent(goal.targetSocPct),
                    goal.statusText, step: .target(ready), id: "myDay.ready", symbol: "battery.100percent"))
            }
            result.append(Entry(stepTime(due), String(localized: "Your charge target") + " · " + percent(goal.targetSocPct),
                goal.statusText, step: .target(due), id: "myDay.deadline", symbol: "flag"))
        } else if !manual && !paused {
            for block in upcoming {
                if let start = ISOTimestamp.parse(block.start), let end = ISOTimestamp.parse(block.end), start < end {
                    let copy = timelineCopy(block.action)
                    let step = EnergyFlow.Step.planned(start..<end, action: block.action)
                    let price = frames.first(where: step.matches)?.price
                    let tariff = price.map { " · " + $0.formatted(.currency(code: "EUR")) + "/kWh" } ?? ""
                    let prefix = snapshot.status.writingState == .live ? String(localized: "Planned") : String(localized: "Advice")
                    let why = plannedReason(action: block.action, price: price, now: snapshot.energyStory.currentPriceEurPerKwh)
                    result.append(Entry(stepTime(start), prefix + " · " + copy.0, why,
                        step: step,
                        detail: String(localized: "Planned until") + " " + clock(end) + tariff,
                        id: "myDay.plan." + block.start, symbol: block.action == "solar_charge" ? "sun.max" : "bolt"))
                }
            }
        }
        return result
    }

    private func housePreview(live: EnergyFlow, action: @escaping () -> Void) -> some View {
        let flow = selected?.flow ?? live
        let level = selected == nil ? snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct
                                    : selected?.batteryLevel(goal: goal)
        let date = selected?.time ?? (store.demoSessionActive ? snapshot.generatedAt : Date())
        let stamp = selected.map {
            ($0.measured ? String(localized: "Recorded") : String(localized: "Forecast")) + " · " + stepTime($0.time)
        } ?? String(localized: "Now")
        let layout = size.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(spacing: 8))
        return VStack(alignment: .leading, spacing: 6) {
            Button(action: action) {
                layout {
                    TimelineHouse(date: date, sky: sky, power: flow, theme: theme)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(stamp).font(.caption.weight(.medium)).monospacedDigit()
                            .lineLimit(size.isAccessibilitySize ? nil : 1).minimumScaleFactor(0.8)
                        HStack(spacing: 4) {
                            Image(systemName: "battery.75percent")
                                .accessibilityLabel("Battery")
                            let current = live.battery == nil ? nil : snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct
                            let comparison = selected == nil ? "" : percent(current) + " → "
                            Text(comparison + percent(selected == nil ? current : level))
                                .lineLimit(size.isAccessibilitySize ? nil : 1).minimumScaleFactor(0.78)
                        }
                        .font(.subheadline.bold()).monospacedDigit()
                        Text(String(localized: "View house") + " · " + flowPower(flow.battery))
                            .font(.footnote.bold()).foregroundStyle(themeColor(theme.accent))
                            .lineLimit(size.isAccessibilitySize ? nil : 1).minimumScaleFactor(0.75)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    if !size.isAccessibilitySize {
                        Image(systemName: "arrow.up").foregroundStyle(themeColor(theme.accent))
                    }
                }
                .multilineTextAlignment(.leading)
                .padding(8)
                .background(themeColor(theme.accent).opacity(0.08), in: RoundedRectangle(cornerRadius: 14))
                .contentShape(Rectangle())
            }
            .buttonStyle(EMSPressStyle())
            .accessibilityIdentifier("myDay.house")
        }
        .padding(.bottom, 6)
    }
}

func recordedHeadline(_ flow: Double) -> String {
    if flow > 50 { return String(localized: "The battery was charging.") }
    if flow < -50 { return String(localized: "The battery supplied power.") }
    return String(localized: "The battery was idle.")
}

func plannedReason(action: String, price: Double?, now: Double?) -> String {
    let fallback = timelineCopy(action).1
    guard let price, let now else { return fallback }
    if action == "grid_charge", price < now - 0.005 {
        return String(localized: "Power costs less here than it does now. EMS plans to store it for later.")
    }
    if action == "discharge", price > now + 0.005 {
        return String(localized: "Power costs more here than it does now. Stored energy reduces what you buy.")
    }
    return fallback
}

func meterHeadline(_ flow: Double?) -> String {
    guard let flow else { return String(localized: "Waiting for a reading") }
    if flow > 50 { return String(localized: "The battery is charging") }
    if flow < -50 { return String(localized: "The battery is supplying power") }
    return String(localized: "The battery is idle")
}

private func timelineCopy(_ action: String) -> (String, String) {
    switch action {
    case "idle": (String(localized: "The battery is idle"), String(localized: "No charging or discharging is planned."))
    case "solar_charge": (String(localized: "Charge from solar"), String(localized: "Extra solar power goes into the battery for later."))
    case "grid_charge": (String(localized: "Charge from the grid"), String(localized: "This stores electricity for later."))
    case "hold": (String(localized: "Save stored energy"), String(localized: "Your home can use the stored energy later."))
    case "full_speed_discharge": (String(localized: "Export electricity"), String(localized: "The grid receives what your home does not use."))
    case "discharge": (String(localized: "Use stored energy"), String(localized: "Your home needs to buy less electricity."))
    default: (String(localized: "Use home power first"), String(localized: "Your home uses its own power first."))
    }
}

private struct BatteryHistoryView: View {
    @Environment(DashboardStore.self) private var store
    @State private var entries: [AuditEntry]?
    @State private var failed = false

    private func mode(_ value: String?) -> String? {
        switch value {
        case "auto": String(localized: "Automatic")
        case "idle": String(localized: "Hold")
        case "charge": String(localized: "Charge")
        case "discharge": String(localized: "Discharge")
        default: nil
        }
    }

    private func outcome(_ state: String?) -> LocalizedStringKey {
        switch state {
        case "applied": "Applied"
        case "not_applied": "Not applied"
        case "attention": "Needs attention"
        default: "Recorded"
        }
    }

    var body: some View {
        Group {
            if failed {
                Text("History unavailable.")
            } else if let entries {
                if entries.isEmpty { Text("No decisions yet.") }
                ForEach(entries) { entry in
                    if let date = ISOTimestamp.parse(entry.ts) {
                        DisclosureGroup {
                            if entry.state == "applied", let why = entry.explanation, !why.isEmpty,
                               let before = mode(entry.detail?["from_mode"]?.string),
                               let after = mode(entry.detail?["desired_mode"]?.string) {
                                Text(before + " → " + after).bold()
                                Text(why)
                            } else {
                                Text(entry.summary)
                                if let why = entry.explanation, !why.isEmpty, !entry.summary.contains(why) { Text(why) }
                            }
                            if let amount = entry.detail?["decision_reason"]?.object?["expected_benefit"]?.object?["eur"]?.number {
                                LabeledContent("Plan benefit estimated then", value: amount.formatted(.currency(code: "EUR")))
                            }
                        } label: {
                            VStack(alignment: .leading) {
                                Text(date.formatted(date: .abbreviated, time: .shortened))
                                Text(outcome(entry.state)).foregroundStyle(.secondary)
                            }.frame(minHeight: 44)
                        }
                    }
                }
            } else {
                ProgressView()
            }
        }.task(id: store.client?.baseURL) {
            entries = nil
            failed = false
            if store.demoSessionActive {
                entries = AuditEntry.demoEntries.filter { $0.category == "battery_decision" }
            } else if let client = store.client {
                do {
                    let result = try await client.recentBatteryDecisions()
                    if !Task.isCancelled { entries = result }
                } catch {
                    if !Task.isCancelled { failed = true }
                }
            } else { failed = true }
        }
    }
}


private struct DayHouseSettings: View {
    @State private var open = false
    var body: some View {
        Button { open = true } label: {
            Label(goalText("Uiterlijk van mijn huis","Home appearance"), systemImage:"paintpalette")
                .frame(minHeight:44)
        }
        .fullScreenCover(isPresented:$open) { SettingsView(openHouse:true) }
    }
}
