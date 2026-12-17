import SwiftUI
import Charts
import EMSControlCore

func goalText(_ nl: String, _ en: String) -> String {
    Bundle.main.preferredLocalizations.first?.hasPrefix("nl") == true ? nl : en
}

func goalLabel(_ state: String) -> String {
    switch state {
    case "on_track": goalText("Op schema", "On track")
    case "met": goalText("Op doel", "At target")
    case "adjusted": goalText("Bijgestuurd", "Adjusted")
    case "risk": goalText("In gevaar", "At risk")
    case "paused": goalText("Gepauzeerd", "Paused")
    case "reached": goalText("Gehaald", "Reached")
    case "missed": goalText("Gemist", "Missed")
    case "unknown": goalText("Geen eindmeting", "No final reading")
    default: goalText("Nog geen inschatting", "No estimate yet")
    }
}

private func clockText(_ value: String?) -> String {
    value.flatMap(ISOTimestamp.parse)?.formatted(date: .omitted, time: .shortened) ?? "—"
}

private func percentage(_ value: Double?) -> String {
    guard let value, (0...100).contains(value) else { return "—" }
    return "\(Int(value))%"
}

extension GoalUpdate {
    var caption: String {
        if let readyAt { return goalText("Verwacht rond ", "Expected around ") + clockText(readyAt) }
        if state == "risk", let projectedPct {
            return goalText("Verwacht ", "Expected ") + percentage(projectedPct)
        }
        return goalLabel(state)
    }

    var explanation: String {
        if state == "unknown" {
            return goalText("Geen betrouwbare meting bij de eindtijd.", "No reliable reading at the deadline.")
        }
        if state == "reached" {
            return goalText("Je batterij had op tijd genoeg energie.", "Your battery had enough energy on time.")
        }
        switch reason {
        case "price": return goalText("Te weinig goedkope momenten binnen je prijsgrens.", "Too few periods are within your price limit.")
        case "budget": return goalText("De daglimiet voor laden of batterijgebruik is bereikt.", "The daily limit for charging or battery use was reached.")
        case "time": return goalText("Te weinig laadtijd. Kies een later tijdstip of een lager doel.", "Too little time. Try a later time or a lower target.")
        case "slow": return goalText("De batterij laadt langzamer. EMS rekent nu met meer laadtijd.", "Charging is slower. EMS is allowing more time.")
        case "behind": return goalText("De batterij loopt achter. EMS heeft de laadtijd opnieuw berekend.", "The battery fell behind. EMS recalculated the time it needs.")
        case "stalled": return goalText("Er was laden gepland, maar we meten geen laadvermogen.", "Charging was planned, but no charging power was measured.")
        case "recovered": return goalText("Je doel lijkt weer haalbaar.", "Your target looks achievable again.")
        case "watch": return goalText("Alleen advies. EMS stuurt de batterij niet aan.", "Advice only. EMS is not controlling the battery.")
        case "manual": return goalText("Je handmatige bediening gaat voor.", "Your manual setting takes priority.")
        case "data": return goalText("EMS mist meetgegevens of prijzen.", "EMS needs current readings and prices.")
        default:
            if state == "met" { return goalText("EMS blijft je doel tot de eindtijd bewaken.", "EMS will keep checking until the deadline.") }
            if state == "missed" { return goalText("De batterij bleef onder je doel.", "The battery fell short of your target.") }
            if let chargeStart {
                return goalText("EMS plant het laden vanaf ", "EMS plans to charge from ") + clockText(chargeStart)
                    + goalText(" binnen je prijsgrens.", " within your price limit.")
            }
            return goalText("EMS plant het laden binnen je prijsgrens.", "EMS schedules charging within your price limit.")
        }
    }
}

private extension GoalProgress {
    var title: String {
        goalText("Laaddoel ", "Charge target ") + percentage(targetSocPct) + " · " + clockText(deadline)
    }

    var headline: String {
        if let readyAt { return goalText("Verwacht rond ", "Expected around ") + clockText(readyAt) }
        if state == "risk", let projectedPct { return goalText("Verwacht ", "Expected ") + percentage(projectedPct) }
        return clockText(updated)
    }

    var context: String? {
        // Only state a cause that the planner recorded for this revision.
        guard let last = events.last, last.state == state else { return nil }
        if ["risk", "adjusted", "paused"].contains(state) || last.reason == "recovered" {
            return last.explanation
        }
        return nil
    }

    var margin: String? {
        guard ["on_track", "adjusted"].contains(state),
              let due = ISOTimestamp.parse(deadline), let eta = readyAt.flatMap(ISOTimestamp.parse) else { return nil }
        let minutes = Int(due.timeIntervalSince(eta) / 60)
        if minutes == 0 { return goalText("Rond je eindtijd", "Around your deadline") }
        return String(abs(minutes)) + (minutes > 0 ? goalText(" min speling", " min to spare")
                                                   : goalText(" min te laat", " min late"))
    }

    var example: GoalPriceExample? {
        state == "risk" && reason == "price" ? priceExample : nil
    }

    func color(_ theme: EMSTheme) -> Color {
        themeColor(["risk", "missed", "paused"].contains(state) ? theme.warningText : theme.accent)
    }
}

struct GoalSummary: View {
    let progress: GoalProgress
    let theme: EMSTheme
    let edit: () -> Void
    @State private var opened = false
    @State private var editAfterDismiss = false

    var body: some View {
        Button {
            opened = true
        } label: {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(progress.title).font(.subheadline.bold())
                    Text([goalLabel(progress.state), progress.headline, progress.margin]
                        .compactMap { $0 }.joined(separator: " · "))
                        .font(.footnote).foregroundStyle(progress.color(theme))
                    if let context = progress.context {
                        Text(context).font(.footnote).foregroundStyle(.secondary)
                    }
                    if progress.example != nil {
                        Text(goalText("Vergelijk een hogere prijsgrens", "Compare a higher price limit"))
                            .font(.footnote.bold()).foregroundStyle(themeColor(theme.accent))
                    }
                }
                Spacer()
                Image(systemName: "chevron.right").font(.footnote.bold())
            }
            .fixedSize(horizontal: false, vertical: true)
            .multilineTextAlignment(.leading)
            .padding(.horizontal, 14).padding(.vertical, 10)
            .goalSurface()
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("dashboard.chargeProgress")
        .sheet(isPresented: $opened, onDismiss: {
            if editAfterDismiss { editAfterDismiss = false; edit() }
        }) {
            NavigationStack {
                DuoViewport(supportsColumns: false, supportsTabletop: false) { _ in
                    ScrollView {
                        GoalDetails(progress: progress, theme: theme) {
                            editAfterDismiss = true
                            opened = false
                        }.padding()
                    }
                }
                .background(themeColor(theme.background))
                .navigationTitle(goalText("Laaddoel", "Charge target"))
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { Button("Done") { opened = false } }
            }
        }
    }
}

private extension View {
    @ViewBuilder func goalSurface() -> some View {
        if #available(iOS 26, *) {
            glassEffect(.regular.interactive(), in: .rect(cornerRadius: 18))
        } else {
            background(.thinMaterial, in: RoundedRectangle(cornerRadius: 18))
        }
    }
}

struct GoalDetails: View {
    let progress: GoalProgress
    let theme: EMSTheme
    let edit: () -> Void
    @State private var showDay = false
    @Environment(\.dynamicTypeSize) private var size

    private var accent: Color { progress.color(theme) }
    private var meter: some View {
        ZStack {
            Circle().stroke(accent.opacity(0.18), lineWidth: 6)
            Circle().trim(from: 0, to: min(1, max(0, (progress.socPct ?? 0) / 100)))
                .stroke(accent, style: StrokeStyle(lineWidth: 6, lineCap: .round))
                .rotationEffect(.degrees(-90))
            Text(percentage(progress.socPct)).bold().minimumScaleFactor(0.5)
        }.frame(width: 76, height: 76)
    }

    var body: some View {
        let stack = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout(spacing: 18))
        VStack(alignment: .leading, spacing: 16) {
            Text(progress.title).font(.headline)
            stack {
                meter
                VStack(alignment: .leading, spacing: 4) {
                    Text(goalLabel(progress.state)).bold().foregroundStyle(accent)
                    Text(progress.headline)
                    if let due = ISOTimestamp.parse(progress.deadline),
                       let ready = progress.readyAt.flatMap(ISOTimestamp.parse) {
                        let minutes = Int(due.timeIntervalSince(ready) / 60)
                        Text(minutes == 0 ? goalText("Rond je eindtijd", "Around your deadline") :
                            "\(abs(minutes)) min " + (minutes > 0
                                ? goalText("vóór je eindtijd", "before your deadline")
                                : goalText("na je eindtijd", "after your deadline")))
                    }
                    if let planned = progress.expectedPct {
                        Text(goalText("Volgens het eerste plan nu ", "Original estimate for now ") + percentage(planned)).foregroundStyle(.secondary)
                    }
                }.font(.subheadline)
            }
            if let context = progress.context { Text(context).font(.subheadline) }
            if let first = progress.events.first?.readyAt, let latest = progress.readyAt,
               clockText(first) != clockText(latest) {
                LabeledContent(goalText("Verwachte eindtijd", "Estimated finish"),
                               value: clockText(first) + " → " + clockText(latest))
                    .font(.subheadline)
            }
            if let example = progress.example {
                PriceExampleView(example: example, target: progress.targetSocPct, theme: theme)
            }
            if !legend.isEmpty {
                curves
                Text(legend).font(.caption).foregroundStyle(.secondary)
                    .accessibilityIdentifier("goal.curvesLegend")
            }
            Text(goalText("Wat doet EMS?", "What is EMS doing?")).font(.headline)
            ForEach(Array(progress.events.enumerated()), id: \.offset) { _, event in
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: "circle.fill").font(.caption2).foregroundStyle(accent).padding(.top, 4)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(clockText(event.ts) + " · " + goalLabel(event.state) + " · " + percentage(event.socPct)).bold()
                        if let watts = event.powerW, watts > 0 {
                            Text(goalText("Laden met ", "Charging at ") + watts.formatted(.number.precision(.fractionLength(0))) + " W")
                        }
                        Text(event.explanation).foregroundStyle(.secondary)
                        if event.readyAt != nil { Text(event.caption) }
                    }
                }.font(.subheadline)
            }
            stack {
                Button(goalText("Dagverloop", "Explore the day")) { showDay = true }
                Button(goalText("Doel instellen", "Set target"), action: edit)
            }.buttonStyle(.bordered)
        }
        .monospacedDigit()
        .fixedSize(horizontal: false, vertical: true)
        .foregroundStyle(themeColor(theme.text))
        .tint(themeColor(theme.accent))
        .sheet(isPresented: $showDay) { BatteryDaySheet(theme: theme) }
    }

    private var legend: String {
        var items: [String] = []
        if !progress.original.isEmpty { items.append(goalText("··· Eerste plan", "··· Original plan")) }
        if !progress.actual.isEmpty { items.append(goalText("━ Gemeten", "━ Actual")) }
        if !progress.forecast.isEmpty { items.append(goalText("– – Verwacht", "– – Forecast")) }
        if progress.example != nil { items.append(goalText("· · Voorbeeld", "· · Example")) }
        return items.joined(separator: "   ")
    }

    private var curves: some View {
        Chart {
            if let due = ISOTimestamp.parse(progress.deadline) {
                RuleMark(x: .value("Time", due)).foregroundStyle(.secondary)
                PointMark(x: .value("Time", due), y: .value("Target", progress.targetSocPct))
                    .foregroundStyle(accent)
            }
            curve(progress.original, "Original", .secondary, [2, 4])
            curve(progress.forecast, "Forecast", .blue, [7, 3])
            if let example = progress.example {
                curve(example.forecast, "Example", .orange, [3, 3])
            }
            curve(progress.actual, "Actual", themeColor(theme.accent), [])
        }
        .chartYScale(domain: 0...100)
        .frame(height: 154)
        .accessibilityLabel(goalText("Laadverloop", "Charge progress"))
    }

    @ChartContentBuilder private func curve(_ points: [BatteryPlanPoint], _ name: String,
                                           _ color: Color, _ dash: [CGFloat]) -> some ChartContent {
        ForEach(points) { point in
            if let time = ISOTimestamp.parse(point.ts), let soc = point.socPct {
                LineMark(x: .value("Time", time), y: .value("Charge", soc), series: .value("Plan", name))
                    .lineStyle(StrokeStyle(lineWidth: 2, dash: dash)).foregroundStyle(color)
                if point.ts == points.last?.ts {
                    PointMark(x: .value("Time", time), y: .value("Charge", soc)).foregroundStyle(color)
                }
            }
        }
    }
}


private struct PriceExampleView: View {
    let example: GoalPriceExample
    let target: Double
    let theme: EMSTheme

    private func money(_ value: Double) -> String {
        value.formatted(.currency(code: "EUR"))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Label(goalText("Voorbeeld met hogere prijsgrens", "Higher price limit example"), systemImage: "chart.xyaxis.line")
                .font(.subheadline.bold()).foregroundStyle(themeColor(theme.warningText))
            Text(money(example.currentLimit) + " → " + money(example.exampleLimit) + "/kWh")
            LabeledContent(goalText("Verwacht", "Forecast"),
                           value: percentage(target) + " · " + clockText(example.readyAt))
            LabeledContent(goalText("Verschil in inkoop", "Import change"),
                           value: example.importDeltaKwh.formatted(.number.precision(.fractionLength(2))) + " kWh")
            LabeledContent(goalText("Verschil in kosten", "Cost change"), value: money(example.costDeltaEur))
            if let moment = example.moment, let date = ISOTimestamp.parse(moment.ts) {
                DisclosureGroup(goalText("Bekijk voorbeeld in huis", "Preview in the house")) {
                    HStack {
                        TimelineHouse(date: date, sky: nil, power: EnergyFlow(example: moment), theme: theme)
                        VStack(alignment: .leading) {
                            Text(date.formatted(.dateTime.weekday().hour().minute())).bold()
                            Text(goalText("Uit het net ", "From grid ") + flowPower(moment.gridW))
                            Text(goalText("Laden ", "Charging ") + flowPower(moment.batteryW))
                        }
                    }
                }
                .accessibilityIdentifier("goal.exampleHouse")
            }
            Text(goalText("De oranje lijn is een schatting tot je eindtijd. Je instellingen blijven gelijk.",
                          "The orange line is an estimate up to your deadline. Your settings stay the same."))
                .foregroundStyle(themeColor(theme.text))
        }
        .font(.footnote)
        .padding(12)
        .background(.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 14))
    }
}
