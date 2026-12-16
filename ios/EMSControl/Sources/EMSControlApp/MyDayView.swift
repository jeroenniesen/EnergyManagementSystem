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
    @Environment(DashboardStore.self) private var store
    @Environment(\.dynamicTypeSize) private var size
    @AppStorage("ems.dashboard.myDay.v1") private var stored = ""
    @State private var editing = false
    @State private var period = 1

    private var layout: DayLayout { DayLayout(stored) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("My day").font(.headline).accessibilityAddTraits(.isHeader)
                Spacer()
                Button {
                    editing.toggle()
                } label: {
                    Text(editing ? "Done" : "Customize")
                        .font(.subheadline.weight(.semibold))
                        .padding(.horizontal, 14).frame(minHeight: 44)
                        .emsControlSurface(theme, interactive: true)
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("myDay.customize")
            }
            if editing { editor }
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
        stored = next.stored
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
            Button("Restore defaults") { stored = "" }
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
            amounts {
                value("Saved so far", store.isStale ? nil : snapshot.finance.totals.savedEur, color: .primary)
                value("Expected today", store.isStale || paused || manual ? nil : snapshot.savings.todayEur,
                      color: themeColor(theme.accent))
            }
            if store.isStale {
                Text("Waiting for fresh data.").font(.footnote)
            } else if evening, let solar = snapshot.energyStory.recentReview?.matchedSolar {
                LabeledContent("Recent solar", value: kWh(solar.actualKwh)).font(.footnote)
            } else if !manual, !paused, let goal = plan.targetSocPct,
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

    private func action(_ raw: String) -> String {
        NSLocalizedString(DecisionReasonFormatting.actionLabel(raw), comment: "Battery action")
    }

    private var decisions: some View {
        VStack(alignment: .leading, spacing: 10) {
            Picker("Decisions", selection: $period) {
                Text("Earlier").tag(0)
                Text("Now").tag(1)
                Text("Next").tag(2)
            }
            .pickerStyle(.segmented)
            .accessibilityIdentifier("myDay.period")
            if period == 0 {
                if let solar = snapshot.energyStory.recentReview?.matchedSolar {
                    HStack { Text("Solar · matching intervals"); Text("(\(solar.samples))") }.font(.subheadline.bold())
                    LabeledContent("Forecast", value: kWh(solar.forecastKwh))
                    LabeledContent("Measured", value: kWh(solar.actualKwh))
                }
                BatteryHistoryView()
            } else if store.isStale {
                Text("Waiting for fresh data.")
            } else if period == 1 {
                current
            } else {
                future
            }
        }
        .font(.subheadline)
        .dashboardCard(theme)
    }

    @ViewBuilder private var current: some View {
        let plan = snapshot.batteryPlan
        if manual {
            Label("Manual control takes priority.", systemImage: "hand.raised")
        } else if plan.currentAction.isEmpty || plan.status == "unavailable" {
            Text("Waiting for a battery plan.")
        } else {
            DisclosureGroup {
                VStack(alignment: .leading, spacing: 8) {
                    Text(NSLocalizedString(plan.currentReason, comment: "Battery plan reason"))
                    if !paused, let other = plan.reason?.rejectedAlternative?.reason, !other.isEmpty {
                        Text("Why this choice?").bold()
                        Text(NSLocalizedString(other, comment: "Alternative considered by the battery plan"))
                    }
                    if !paused, let amount = plan.reason?.expectedBenefit?.eur {
                        LabeledContent("Estimated plan benefit", value: amount.formatted(.currency(code: "EUR")))
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            } label: {
                HStack {
                    if paused {
                        Text("Plan paused")
                    } else {
                        if snapshot.status.writingState != .live { Text("Advice").foregroundStyle(.secondary) }
                        Text(action(plan.currentAction))
                    }
                }.fontWeight(.semibold).frame(minHeight: 44)
            }.accessibilityIdentifier("myDay.now")
        }
    }

    @ViewBuilder private var future: some View {
        let blocks = manual ? [] : snapshot.batteryPlan.nextActions(after: snapshot.generatedAt)
        if blocks.isEmpty { Text("No upcoming step available.") }
        ForEach(blocks) { block in
            if let start = ISOTimestamp.parse(block.start), let end = ISOTimestamp.parse(block.end) {
                DisclosureGroup {
                    LabeledContent("Planned until", value: clock(end))
                    if let price = snapshot.energyStory.slots.first(where: {
                        $0.action == block.action && ISOTimestamp.parse($0.start) == start
                    })?.eurPerKwh {
                        LabeledContent("Starting rate", value: price.formatted(.currency(code: "EUR")) + "/kWh")
                    }
                } label: {
                    Text(clock(start) + " · " + action(block.action)).frame(minHeight: 44)
                }
            }
        }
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
