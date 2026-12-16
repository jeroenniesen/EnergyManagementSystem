import EMSControlCore
import SwiftUI

struct MyDayView<Advice: View, Savings: View, Schedule: View>: View {
    let snapshot: MobileDashboardSnapshot
    let manual: Bool
    let theme: EMSTheme
    let paired: Bool
    @ViewBuilder let advice: () -> Advice
    @ViewBuilder let savings: () -> Savings
    @ViewBuilder let schedule: () -> Schedule
    @Environment(NotificationRouter.self) private var router
    @Environment(DashboardStore.self) private var store
    @Environment(\.dynamicTypeSize) private var size
    @AppStorage("ems.dashboard.myDay.v1") private var stored = ""
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var editing = false
    @State private var history = false
    @State private var showDay = false

    private var layout: DayLayout { DayLayout(stored) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Button { router.openDay() } label: {
                    HStack { Text("My day"); Image(systemName: "chevron.right").font(.caption) }
                        .font(.headline).frame(minHeight: 44)
                }.accessibilityIdentifier("personal.openDay")
                Spacer()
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
            if editing { editor.transition(.opacity) }
            ForEach(layout.order, id: \.self) { card in
                if !layout.hidden.contains(card) {
                    switch card {
                    case .summary: summary
                    case .decisions: decisions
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
        .frame(maxWidth: .infinity, alignment: .leading)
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

    private func value(_ label: LocalizedStringKey, _ amount: Double?, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.subheadline).foregroundStyle(.secondary)
            Text(amount?.formatted(.currency(code: "EUR")) ?? "—")
                .font(.title3.bold().monospacedDigit()).foregroundStyle(color)
                .minimumScaleFactor(0.8)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private var summary: some View {
        let hour = Calendar.current.component(.hour, from: store.demoSessionActive ? snapshot.generatedAt : Date())
        let evening = hour >= 18 || hour < 5
        let greeting: LocalizedStringKey = evening ? "Good evening" : hour < 12 ? "Good morning" : "Good afternoon"
        let amounts = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12)) :
            AnyLayout(HStackLayout(alignment: .top, spacing: 10))
        let plan = snapshot.batteryPlan
        return VStack(alignment: .leading, spacing: 10) {
            Text(greeting).font(.headline)
            if !store.isStale {
                let watts = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness).battery
                Text(meterHeadline(watts)).font(.title3.bold())
                if let progress = plan.graph.goalProgress, progress.state == "risk" {
                    Text(goalText("Je laaddoel is in gevaar. Bekijk je opties.", "Your charge target is at risk. Review your options."))
                        .font(.subheadline.bold()).foregroundStyle(themeColor(theme.warningText))
                } else if watts != nil {
                    Text(explanation(watts)).font(.subheadline)
                }
                if let goal {
                    Button { router.openDay() } label: {
                        HStack {
                            Text(goal.titleText).multilineTextAlignment(.leading)
                            Image(systemName: "chevron.right").font(.caption)
                        }.font(.subheadline.bold()).frame(minHeight: 44)
                    }
                } else if !manual, !paused, let block = plan.nextActions(after: snapshot.generatedAt).first,
                          let start = ISOTimestamp.parse(block.start) {
                    Text(clock(start) + " · " + timelineCopy(block.action).0).font(.subheadline.bold())
                }
            }
            amounts {
                value("Saved so far", store.isStale ? nil : snapshot.finance.totals.savedEur, color: .primary)
                value("Expected today", store.isStale || paused || manual ? nil : snapshot.savings.todayEur,
                      color: themeColor(theme.accent))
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
        .dashboardCard(theme, tint: themeColor(theme.accent).opacity(0.09))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("myDay.summary")
    }

    private var paused: Bool {
        let plan = snapshot.batteryPlan
        return plan.currentAction == "paused" || ["data_stale", "paused_safely"].contains(plan.status)
    }

    private func clock(_ date: Date) -> String {
        date.formatted(.dateTime.weekday(.abbreviated).hour().minute())
    }

    private func kWh(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...2))) + " kWh"
    }

    private var goal: ChargeGoal? { snapshot.batteryPlan.graph.chargeGoal }

    private func percent(_ value: Double?) -> String {
        guard let value else { return "—" }
        return value.formatted(.number.precision(.fractionLength(0...1))) + "%"
    }

    private func explanation(_ watts: Double?) -> String {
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

    private func row(_ time: String, _ title: String, _ why: String, live: Bool = false,
                     detail: String? = nil) -> some View {
        let color = themeColor(live ? theme.accent : theme.muted)
        return HStack(alignment: .top, spacing: 10) {
            VStack(spacing: 4) {
                Circle().fill(live ? color : .clear).stroke(color, lineWidth: 1.5)
                    .frame(width: 9, height: 9)
                    .background { if live { Circle().fill(color.opacity(0.16)).padding(-5) } }
                Rectangle().fill(themeColor(theme.muted).opacity(0.32)).frame(width: 1.5)
            }.padding(.top, 5)
            VStack(alignment: .leading, spacing: 4) {
                Text(time).font(.caption.weight(.semibold)).foregroundStyle(color).monospacedDigit()
                Text(title).font(.subheadline.bold()).foregroundStyle(live ? color : themeColor(theme.text))
                Text(why).foregroundStyle(.secondary)
                if let detail { Text(detail).font(.footnote).foregroundStyle(.secondary) }
            }.padding(.bottom, 15).frame(maxWidth: .infinity, alignment: .leading)
        }
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityElement(children: .combine)
    }

    private func sources(_ flow: EnergyFlow) -> String? {
        guard let battery = flow.battery, abs(battery) <= 50, let grid = flow.grid, grid < 0, let solar = flow.solar, solar < 0 else { return nil }
        return String(localized: "Solar \(Int(-solar.rounded())) W · From grid \(Int(-grid.rounded())) W")
    }

    private var decisions: some View {
        let plan = snapshot.batteryPlan
        let flow = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
        return VStack(alignment: .leading, spacing: 0) {
            Text("Your battery today").font(.headline).accessibilityAddTraits(.isHeader).padding(.bottom, 14)
            if store.isStale {
                Text("Waiting for fresh data.")
            } else {
                if let previous = snapshot.energyStory.recent.last, let start = ISOTimestamp.parse(previous.start) {
                    let title = previous.batteryW < -50 ? String(localized: "The battery was charging.")
                        : previous.batteryW > 50 ? String(localized: "The battery supplied power.")
                        : String(localized: "The battery was idle.")
                    row(clock(start), title, String(localized: "Measured") + " · " + percent(previous.socPct))
                }
                row(String(localized: "Now"), meterHeadline(flow.battery), explanation(flow.battery), live: true, detail: sources(flow))
                    .accessibilityIdentifier("myDay.now")
                if let goal, let due = goal.due {
                    if let start = goal.begins, start > snapshot.generatedAt, goal.state == "planned" {
                        row(clock(start), String(localized: "Planned charging"),
                            String(localized: "EMS chose this time to reach your target within your price limit."))
                    }
                    row(clock(due), String(localized: "Your charge target") + " · " + percent(goal.targetSocPct),
                        goal.statusText)
                } else if !manual && !paused {
                    future
                }
                if !manual, !paused, let amount = plan.reason?.expectedBenefit?.eur {
                    DisclosureGroup("What could this plan save?") {
                        Text(amount.formatted(.currency(code: "EUR"))).frame(maxWidth: .infinity, alignment: .leading)
                    }.padding(.bottom, 6)
                }
            }
            Button { showDay = true } label: {
                Label("Explore the day", systemImage: "chart.xyaxis.line")
                    .font(.subheadline.weight(.semibold))
                    .padding(.horizontal, 14).frame(minHeight: 44)
                    .emsControlSurface(theme, interactive: true)
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("myDay.explore")
            .sheet(isPresented: $showDay) { BatteryDaySheet(theme: theme) }
            .padding(.bottom, 8)
            Button { withAnimation(EMSMotion.disclosure(reduceMotion)) { history.toggle() } } label: {
                Label(history ? "Close history" : "Earlier decisions", systemImage: "clock.arrow.circlepath")
                    .frame(minHeight: 34)
            }
            .buttonStyle(.bordered).buttonBorderShape(.capsule)
            .accessibilityIdentifier("myDay.history")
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
        .dashboardCard(theme)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("myDay.timeline")
    }

    private func plannedReason(action: String, price: Double?, fallback: String) -> String {
        guard let price, let now = snapshot.energyStory.currentPriceEurPerKwh else { return fallback }
        if action == "grid_charge", price < now - 0.005 {
            return String(localized: "Power costs less here than it does now. EMS plans to store it for later.")
        }
        if action == "discharge", price > now + 0.005 {
            return String(localized: "Power costs more here than it does now. Stored energy reduces what you buy.")
        }
        return fallback
    }

    @ViewBuilder private var future: some View {
        let blocks = snapshot.batteryPlan.nextActions(after: snapshot.generatedAt)
        ForEach(blocks) { block in
            if let start = ISOTimestamp.parse(block.start), let end = ISOTimestamp.parse(block.end) {
                let copy = timelineCopy(block.action)
                let price = snapshot.energyStory.slots.first {
                    $0.action == block.action && ISOTimestamp.parse($0.start) == start
                }?.eurPerKwh
                let tariff = price.map { " · " + $0.formatted(.currency(code: "EUR")) + "/kWh" } ?? ""
                let prefix = snapshot.status.writingState == .live ? String(localized: "Planned") : String(localized: "Advice")
                let why = plannedReason(action: block.action, price: price, fallback: copy.1)
                row(clock(start), prefix + " · " + copy.0, why,
                    detail: String(localized: "Planned until") + " " + clock(end) + tariff)
            }
        }
    }
}

func meterHeadline(_ flow: Double?) -> String {
    guard let flow else { return String(localized: "Waiting for a reading") }
    if flow > 50 { return String(localized: "The battery is charging") }
    if flow < -50 { return String(localized: "The battery is supplying power") }
    return String(localized: "The battery is idle")
}

private func timelineCopy(_ action: String) -> (String, String) {
    switch action {
    case "solar_charge": (String(localized: "Charge from solar"), String(localized: "Extra solar power goes into the battery for later."))
    case "grid_charge": (String(localized: "Charge from the grid"), String(localized: "This stores electricity for later."))
    case "hold": (String(localized: "Save stored energy"), String(localized: "Your home can use the stored energy later."))
    case "full_speed_discharge": (String(localized: "Export electricity"), String(localized: "The grid receives what your home does not use."))
    case "discharge": (String(localized: "Use stored energy"), String(localized: "Your home needs to buy less electricity."))
    default: (String(localized: "Use home power first"), String(localized: "Your home uses available power first. The grid covers the rest."))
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
