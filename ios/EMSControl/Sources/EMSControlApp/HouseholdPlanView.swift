import EMSControlCore
import SwiftUI

struct HouseholdPlanView: View {
    let trial: HouseholdPlan
    let theme: EMSTheme
    @State private var mode = "economic"
    @State var instant: String? = nil
    @State private var detail: EnergyFlow.Channel?
    @State private var compare = false
    @State private var expanded = false
    @AppStorage("energy.motion") private var motion = true
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var size
    private var accent: Color { themeColor(theme.accent) }
    private var plan: HouseholdPlan.Option { trial.plans.first { $0.mode == mode } ?? trial.plans[0] }

    private func clock(_ current: HouseholdPlan.Moment) -> String? {
        guard let instant, let date = ISOTimestamp.parse(instant),
              let zone = trial.zone.flatMap({ TimeZone(identifier: $0) }),
              plan.matching(instant)?.id == current.id,
              date != ISOTimestamp.parse(current.at) else { return nil }
        return date.formatted(Date.FormatStyle(timeZone: zone).hour().minute())
    }

    private func pick(_ moment: HouseholdPlan.Moment) {
        instant = moment.at
        detail = nil
    }

    var body: some View {
        DuoViewport { layout in
            if let current = plan.selection(instant) {
                if let table = layout.table {
                    table.arrange {
                        ScrollView {
                            VStack(spacing: 4) {
                                Text((clock(current) ?? current.time) + " · " + current.title).font(.subheadline.bold())
                                house(current).frame(maxWidth: max(260, (table.top - 44) * 400 / 252))
                            }.frame(maxWidth: .infinity).padding(.vertical, 6)
                        }
                    } lower: {
                        ScrollView {
                            VStack(spacing: 12) {
                                scene(current, separateHouse: true)
                                timeline(current)
                            }.padding(12)
                        }
                    }
                } else if let columns = layout.columns {
                    columns.arrange {
                        GeometryReader { pane in
                            ScrollView {
                                scene(current, shortPane: pane.size.height < 440).padding(12)
                            }
                        }
                    } trailing: {
                        ScrollView { timeline(current).padding(12) }
                    }
                } else {
                    GeometryReader { proxy in
                        ScrollView {
                            if proxy.size.width >= 680 && !size.isAccessibilitySize {
                                HStack(alignment: .top, spacing: 12) {
                                    scene(current, shortPane: proxy.size.height < 440)
                                    timeline(current)
                                }.padding(12)
                            } else {
                                VStack(spacing: 0) {
                                    scene(current)
                                    timeline(current, inlinePreview: true)
                                }.padding(12)
                            }
                        }
                    }
                }
            }
        }
        .sheet(isPresented: $compare) { comparison }
        .accessibilityIdentifier("household.plan")
    }

    private func house(_ current: HouseholdPlan.Moment) -> some View {
        HomeScene(power: EnergyFlow(trial: current), date: ISOTimestamp.parse(clock(current) == nil ? current.at : (instant ?? current.at)) ?? Date(),
                  sky: nil, theme: theme, motion: motion, live: false,
                  detail: $detail, playing: .constant(false), includeCar: trial.target != nil)
    }

    private func scene(_ current: HouseholdPlan.Moment, separateHouse: Bool = false, shortPane: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if instant != nil && plan.matching(instant) == nil {
                Text(goalText("Dit tijdstip valt buiten het plan. Je ziet het eerste moment.",
                              "This time is outside the plan. Showing its first moment.")).font(.footnote)
            }
            if shortPane {
                house(current).frame(maxWidth: 288).frame(maxWidth: .infinity)
            }
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(trial.tibber == true
                         ? goalText("Tibber regelt het laden · EMS rekent mee", "Tibber controls charging · EMS simulates")
                         : goalText("Proefplan · Dit verandert de aansturing niet", "Preview · This does not change live control"))
                        .foregroundStyle(.secondary).font(.caption)
                    Text(plan.title).font(.headline)
                }
                Spacer()
                if trial.plans.count > 1 {
                    Button(goalText("Vergelijk", "Compare")) { compare = true }
                        .frame(minHeight: 44).accessibilityIdentifier("household.compare")
                }
            }
            if plan.days.count > 1 {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: size.isAccessibilitySize ? 100 : 55), spacing: 4)], spacing: 4) {
                    ForEach(plan.days) { day in
                        Button { pick(day) } label: {
                            VStack(spacing: 2) {
                                Text(day.day).font(.footnote.weight(.medium))
                                if let energy = plan.outlook?.days[day.date] {
                                    Text(energy.total.formatted(.number.precision(.fractionLength(0...2))) + " kWh")
                                        .font(.caption).monospacedDigit()
                                }
                            }
                                .frame(maxWidth: .infinity, minHeight: 44)
                                .background(day.date == current.date ? accent.opacity(0.16) : themeColor(theme.secondaryPanel),
                                            in: RoundedRectangle(cornerRadius: 13))
                        }
                        .accessibilityAddTraits(day.date == current.date ? .isSelected : [])
                    }
                }
            }
            if let message = plan.message {
                Label(message, systemImage: "bell").font(.subheadline)
            }
            if trial.provisional {
                Text(trial.caution ?? goalText("Voorlopig advies. Niet alle gegevens zijn bekend.",
                              "Provisional advice. Some data is missing.")).font(.footnote).foregroundStyle(.secondary)
            }
            HStack {
                Text(current.day + " · " + (clock(current) ?? current.time)).monospacedDigit().foregroundStyle(accent)
                Spacer()
                if current.id != plan.events.first?.id {
                    Button(goalText("Naar nu", "Back to now")) { pick(plan.events[0]) }
                        .frame(minHeight: 44)
                }
            }.font(.subheadline).frame(minHeight: 44)
            Text(current.title).font(.title3.bold())
            Text(current.why).font(.subheadline).foregroundStyle(.secondary)
                .frame(minHeight: 48, alignment: .topLeading).fixedSize(horizontal: false, vertical: true)
            if !separateHouse && !shortPane {
                house(current).frame(maxWidth: 450).frame(maxWidth: .infinity)
            }
            if let detail {
                EnergyDetail(channel: detail, power: EnergyFlow(trial: current), theme: theme)
            }
            let point = current.levels(at: instant)
            if clock(current) != nil {
                Text(goalText("Gemiddeld vermogen", "Average power") + " · " + current.time + " – " + current.end)
                    .font(.footnote)
                if point == nil {
                    Text(goalText("Accustanden bij begin blok", "Battery levels at start of interval")).font(.footnote)
                }
            }
            let row = size.isAccessibilitySize ? AnyLayout(VStackLayout()) : AnyLayout(HStackLayout(spacing: 18))
            row {
                level(goalText("Thuis", "Home"), point == nil ? current.homePct : point?.home, trial.homeTarget, accent)
                if let target = trial.target {
                    level(goalText("Auto", "Car"), point == nil ? current.carPct : point?.car, target, themeColor(HexColor("#ce7498")))
                }
            }
        }
        .frame(maxWidth: .infinity)
        .dashboardCard(theme, tint: accent.opacity(0.05))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("household.scene")
    }

    private func pct(_ value: Double?) -> String {
        EnergyFlow.batteryPercent(value)
    }

    private func level(_ name: String, _ value: Double?, _ target: Double?, _ color: Color) -> some View {
        VStack {
            HStack { Text(name); Spacer(); Text(pct(value)).bold() }.font(.subheadline)
            if let value {
                ProgressView(value: value, total: 100).tint(color)
                    .overlay {
                        if let target {
                            GeometryReader { proxy in
                                Rectangle().frame(width: 2, height: 10)
                                    .position(x: proxy.size.width * target / 100, y: proxy.size.height / 2)
                            }
                        }
                    }.accessibilityHidden(true)
            }
        }.accessibilityElement(children: .combine)
    }

    private func timeline(_ current: HouseholdPlan.Moment, inlinePreview: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            DisclosureGroup(isExpanded: $expanded) {
                reasons(current)
            } label: {
                HStack {
                    Text(goalText("Je planning", "Your timeline")).font(.headline)
                    Spacer()
                    Text(goalText("Waarom?", "Why?")).font(.subheadline).foregroundStyle(accent)
                }.frame(minHeight: 44)
            }
            if let outlook = plan.outlook {
                DepartureEnergy(outlook: outlook, day: current.date)
            }
            ForEach(plan.periods(on: current.date)) { period in
                let grouped = period.moments.count > 1
                if grouped {
                    Text(period.first.title).font(.subheadline.bold()).padding(.top, 6)
                        .accessibilityAddTraits(.isHeader)
                }
                VStack(spacing: 0) {
                    ForEach(period.moments) { event in
                        momentRow(event, current.id == event.id, inlinePreview, grouped: grouped)
                    }
                }
            }
            VStack(alignment: .leading, spacing: 4) {
                if let target = trial.target {
                    Label(goalText("Auto", "Car") + " · " + pct(target) + " · " + (trial.due ?? ""),
                          systemImage: "flag").font(.subheadline.bold())
                } else if let home = trial.homeTarget {
                    Label(goalText("Thuis", "Home") + " · " + pct(home) + " · " + (trial.batteryDue ?? ""),
                          systemImage: "flag").font(.subheadline.bold())
                }
                Text(plan.detail).font(.footnote).foregroundStyle(.secondary)
            }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
                .background(accent.opacity(0.08), in: RoundedRectangle(cornerRadius: 16))
            if let replay = trial.replay {
                DisclosureGroup(replay.title) {
                    ForEach(replay.lines, id: \.self) { line in
                        Text(line).font(.footnote).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }.accessibilityIdentifier("household.parallel")
            }
            if let index = plan.events.firstIndex(where: { $0.id == current.id }), index+1 < plan.events.count {
                Button(goalText("Volgend moment", "Next event")) { pick(plan.events[index+1]) }
                    .frame(minHeight: 44).accessibilityIdentifier("household.next")
            }
        }
        .frame(maxWidth: .infinity)
        .dashboardCard(theme)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("household.timeline")
    }

    private func reasons(_ moment: HouseholdPlan.Moment) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(moment.why)
            if trial.target != nil {
                Text(goalText("De auto wacht als de thuisbatterij ontlaadt of het huisplan nog onbekend is. Daardoor kunnen de tijden afwijken van het advies bij Auto.",
                              "Charging waits while the home battery discharges or the home forecast is missing. Times can differ from Car advice."))
            }
            if let info = plan.outlook {
                Text(info.note).bold()
                Text(info.source)
                Text(info.assumptions)
            }
            if let charge = moment.charge {
                ChargeBreakdown(charge: charge)
            } else if let price = moment.price { Text(price.formatted(.currency(code: "EUR")) + "/kWh") }
            if let value = plan.solarKwh {
                Text(goalText("Zon voor de hele rit · ", "Solar for the whole trip · ") + value.formatted() + " kWh")
            }
            if let cost = plan.lowCost {
                Text(goalText("Opnieuw gepland met minder zon · ", "Replanned with less sun · ")
                     + cost.formatted(.currency(code: "EUR")))
            }
            if plan.outlook == nil && plan.lowRisk { Text(goalText("Bij minder zon komt het vertrekdoel in gevaar.",
                                           "Less solar puts departure at risk.")) }
        }.font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
    }

    private func momentRow(_ e: HouseholdPlan.Moment, _ selected: Bool, _ inlinePreview: Bool, grouped: Bool) -> some View {
        let start = e.carW > 0 ? e.carPct : e.homePct
        let end = e.carW > 0 ? e.carEnd : e.homeEnd
        let power = grouped ? (e.carW > 0 ? e.carW : e.batteryW) : nil
        let subtitle = start != nil && end != nil && pct(start) != pct(end)
            ? pct(start) + " → " + pct(end) : goalText("Tot ", "Until ") + e.end
        let row = size.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout())
        return Button { pick(e) } label: {
            row {
                Text(e.time).monospacedDigit().font(.footnote)
                if inlinePreview && !size.isAccessibilitySize {
                    TimelineHouse(date: ISOTimestamp.parse(e.at) ?? Date(), sky: nil,
                                  power: EnergyFlow(trial: e), theme: theme, includeCar: trial.target != nil)
                } else {
                    Image(systemName: e.carW > 0 ? "car" : e.action == "export" ? "sun.max" : "battery.50percent")
                        .foregroundStyle(accent)
                }
                VStack(alignment: .leading, spacing: 3) {
                    if !grouped { Text(e.title).font(.subheadline.weight(.semibold)) }
                    Text(subtitle).font(.footnote).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                if let watts = power {
                    Text(flowPower(watts)).font(.footnote.weight(.medium)).monospacedDigit()
                }
            }.padding(.horizontal, 10).padding(.vertical, 6)
                .frame(maxWidth: .infinity, minHeight: grouped ? 44 : 60, alignment: .leading)
                .contentShape(Rectangle())
                .background {
                    RoundedRectangle(cornerRadius: 15)
                        .fill(accent.opacity(selected ? 0.15 : 0))
                        .animation(EMSMotion.feedback(reduceMotion || !motion), value: selected)
                }
        }.buttonStyle(EMSPressStyle()).accessibilityAddTraits(selected ? .isSelected : [])
            .accessibilityLabel([e.time, e.title, subtitle, power.map { flowPower($0) }]
                .compactMap { $0 }.joined(separator: ", "))
            .accessibilityIdentifier("household.event." + e.at)
    }

    private var comparison: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(trial.plans) { choice in
                        Button {
                            mode = choice.mode
                            detail = nil
                            compare = false
                        } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                HStack {
                                    Text(choice.title).bold()
                                    Spacer()
                                    if plan.id == choice.id { Image(systemName: "checkmark") }
                                }
                                Text(choice.detail).font(.subheadline)
                                Text(choice.cost?.formatted(.currency(code: "EUR")) ?? goalText("Onbekend", "Unknown"))
                            }
                        }
                    }
                } header: {
                    Text(goalText("Laadkosten inclusief gemiste teruglevering",
                                  "Charging cost including forgone exports"))
                } footer: {
                    Text(goalText("Een keuze verandert alleen deze proef.", "Your selection only changes this preview."))
                }
            }
            .navigationTitle(goalText("Vergelijk", "Compare"))
            .toolbar { Button(goalText("Sluiten", "Close")) { compare = false } }
        }
        .presentationDetents([.medium, .large])
    }
}

private struct ChargeBreakdown: View {
    let charge: HouseholdPlan.Charge

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(goalText("Auto in dit tijdvak", "Car in this interval")).bold()
            Text(goalText("Uit het net", "From grid") + " · " + energy(charge.gridKwh) + " · " +
                 charge.gridEur.formatted(.currency(code: "EUR")))
            Text(goalText("Eigen zon", "Solar") + " · " + energy(charge.solarKwh))
            Text(goalText("Waarde gemiste teruglevering", "Forgone export value") + " · " +
                 charge.exportEur.formatted(.currency(code: "EUR")))
        }.monospacedDigit().fixedSize(horizontal: false, vertical: true)
    }

    private func energy(_ kwh: Double) -> String {
        kwh.formatted(.number.precision(.fractionLength(0...3))) + " kWh"
    }
}


private struct DepartureEnergy: View {
    let outlook: HouseholdPlan.Outlook
    let day: String

    private func kwh(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...2))) + " kWh"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let amount = outlook.days[day], amount.total > 0 {
                Text(goalText("Auto deze dag", "Car this day") + " · " +
                     amount.cost.formatted(.currency(code: "EUR")) +
                     goalText(" incl. terugleverwaarde", " incl. export value")).bold()
                GeometryReader { proxy in
                    Capsule().fill(.blue).overlay(alignment: .leading) {
                        Rectangle().fill(.orange).frame(width: proxy.size.width * amount.solar / amount.total)
                    }.clipShape(Capsule())
                }.frame(height: 6).accessibilityHidden(true)
                Text(goalText("Zon ", "Solar ") + kwh(amount.solar) + goalText(" · Net ", " · Grid ") + kwh(amount.grid))
                    .monospacedDigit()
            }
            Text(outlook.title).foregroundStyle(.secondary)
        }.font(.footnote).fixedSize(horizontal: false, vertical: true)
    }
}
