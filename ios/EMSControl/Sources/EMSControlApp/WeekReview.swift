import SwiftUI
import EMSControlCore

// Keep the selection with the presenter. On rotation iOS can reconstruct the cover.
private struct WeekSelection {
    var day: String?
    var departure: String?
    var interval: Int?
}

struct WeekReviewButton: View {
    @Environment(DashboardStore.self) private var store
    var departure: String? = nil
    @State private var showing = false
    @State private var selection = WeekSelection()

    var body: some View {
        Button {
            selection = WeekSelection(departure: departure)
            showing = true
        } label: {
            Label(departure == nil ? goalText("Laatste 7 dagen", "Last 7 days") :
                    goalText("Bekijk in de week", "View in week"), systemImage: "chart.bar")
                .frame(minHeight: 44)
        }
        .accessibilityIdentifier("week.review")
        .fullScreenCover(isPresented: $showing) {
            WeekReview(departure: departure, selection: $selection).id(store.connectionRevision)
        }
        .onChange(of: store.connectionRevision) { _, _ in
            selection = WeekSelection(departure: departure)
        }
    }
}

private struct WeekReview: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    let departure: String?
    @Binding var selection: WeekSelection
    @State private var days: [FinanceDay]?
    @State private var check: WeekCheck?
    @State private var car: CarPlanSnapshot?
    @State private var loading = true
    @State private var attempt = 0

    var body: some View {
        NavigationStack {
            Group {
                if loading {
                    ProgressView()
                } else if let days {
                    if days.isEmpty {
                        Text(goalText("Nog geen weekgegevens.", "No weekly data yet."))
                    } else {
                        ReviewPages(days: days, car: car, check: check, now: store.demoSessionActive ?
                                    store.snapshot?.generatedAt ?? Date() : Date(), selection: $selection)
                    }
                } else {
                    Button(goalText("Week niet beschikbaar. Opnieuw proberen", "Week unavailable. Retry")) { attempt += 1 }
                }
            }
            .navigationTitle(departure == nil ? goalText("Laatste 7 dagen", "Last 7 days") : goalText("Week tot vertrek", "Week ending at departure"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                Button(goalText("Sluiten", "Close")) { dismiss() }.accessibilityIdentifier("week.done")
            }
        }
        .task(id: attempt) {
            loading = true
            check = nil
            if store.demoSessionActive {
                if departure == nil { check = .demo }
                car = store.snapshot?.carPlan
                days = store.snapshot.map { snapshot in
                    let calendar = HomeWeek.calendar(snapshot.carPlan)
                    let end = departure.flatMap(ISOTimestamp.parse) ?? snapshot.generatedAt
                    let last = HomeWeek.dateKey(end, calendar: calendar)
                    let start = calendar.date(byAdding: .day, value: -6, to: end) ?? end
                    let first = HomeWeek.dateKey(start, calendar: calendar)
                    return Array(snapshot.finance.days.filter { first <= $0.day && $0.day <= last }.suffix(7))
                }
            } else if let client = store.client {
                let plan = try? await client.fetchCarPlan(review: true)
                guard !Task.isCancelled else { return }
                let calendar = plan.map(HomeWeek.calendar) ?? .current
                let anchor = plan == nil ? nil : departure.flatMap(ISOTimestamp.parse)
                let data = try? await client.recentWeek(ending: anchor, calendar: calendar)
                guard !Task.isCancelled else { return }
                car = plan
                check = data?.weekCheck
                days = data.map { Array($0.days.suffix(7)) }
            }
            loading = false
        }
    }
}

private func money(_ n: Double?, digits: Int = 2) -> String {
    n?.formatted(.currency(code: "EUR").precision(.fractionLength(digits))) ?? "—"
}

private func effect(_ n: Double?) -> String {
    guard let n else { return goalText("Onbekend", "Unknown") }
    if n == 0 { return goalText("Geen verschil", "No difference") }
    return money(abs(n)) + (n < 0 ? goalText(" extra kosten", " extra cost") : goalText(" voordeel", " saved"))
}

private func dayLabel(_ key: String) -> String {
    guard let date = ISOTimestamp.parse(key + "T12:00:00Z") else { return key }
    var style = Date.FormatStyle().weekday(.abbreviated).day().month(.abbreviated)
    style.timeZone = TimeZone(secondsFromGMT: 0) ?? .current
    return date.formatted(style)
}

private struct ReviewPages: View {
    @Environment(\.dynamicTypeSize) private var textSize
    let days: [FinanceDay]
    let week: HomeWeek
    let check: WeekCheck?
    let car: CarPlanSnapshot?
    let now: Date
    let trips: [HomeWeek.Departure]
    @Binding var selection: WeekSelection
    private var day: String? { selection.day }
    private var chosen: String? { selection.departure }
    private var interval: Binding<Int> {
        Binding(get: { selection.interval ?? Self.firstInterval(trip?.session) },
                set: { selection.interval = $0 })
    }

    private static func firstInterval(_ row: CarComparison.Session?) -> Int {
        row?.quarters?.firstIndex { $0.measuredKwh > 0 || $0.plannedKwh > 0 } ?? 0
    }

    init(days: [FinanceDay], car: CarPlanSnapshot?, check: WeekCheck?, now: Date, selection: Binding<WeekSelection>) {
        self.check = check
        self.days = days
        self.car = car
        self.now = now
        let week = HomeWeek(days)
        self.week = week
        trips = car.flatMap { $0.enabled ? HomeWeek.departures($0, dates: week.dates, now: now) : nil } ?? []
        _selection = selection
    }

    private var calendar: Calendar { car.map(HomeWeek.calendar) ?? .current }
    private var trip: HomeWeek.Departure? { trips.first { $0.session.departure == chosen } }
    private var selected: String? { trip.map { HomeWeek.dateKey($0.time, calendar: calendar) } ?? day }
    private func time(_ stamp: String) -> String {
        guard let date = ISOTimestamp.parse(stamp) else { return "—" }
        var style = Date.FormatStyle().day().month(.abbreviated).hour().minute().timeZone(.specificName(.short))
        style.timeZone = calendar.timeZone
        return date.formatted(style)
    }

    var body: some View {
        DuoViewport { layout in
            if let columns = layout.columns {
                columns.arrange { ScrollView { overview } } trailing: { ScrollView { detail } }
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("week.columns")
            } else if let table = layout.table {
                table.arrange { ScrollView { overview } } lower: { ScrollView { detail } }
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("week.tabletop")
            } else {
                GeometryReader { proxy in
                    let wide = proxy.size.width >= 660 && proxy.size.height < 500 && !textSize.isAccessibilitySize
                    let stack = wide ? AnyLayout(HStackLayout(alignment: .top, spacing: 0)) :
                        AnyLayout(VStackLayout(spacing: 0))
                    ScrollView {
                        stack {
                            overview.frame(width: wide ? proxy.size.width * 0.46 : nil)
                            detail
                        }
                    }
                }
            }
        }
    }

    private var overview: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(goalText("Je thuisaccu", "Home battery")).font(.headline)
                    Text(effect(week.saved)).font(.title2.bold())
                    Text(goalText("Schatting", "Estimate") + " · \(week.count)/7 " + goalText("dagen", "days"))
                        .font(.subheadline)
                }
                if !textSize.isAccessibilitySize, let image = EnergyHomeView.illustration(at: now, sky: nil) {
                    ArtImage(image: image, date: now).frame(maxWidth: 134).accessibilityHidden(true)
                }
            }
            Text(goalText("Voordeel per dag in euro", "Daily benefit in euros")).font(.subheadline.bold())
            DayBars(days: days, selected: selected) { key in selection = WeekSelection(day: key) }
            Button(goalText("Weekberekening", "Week calculation")) { selection = WeekSelection() }
                .buttonStyle(.bordered).frame(minHeight: 44)
            if !trips.isEmpty {
                Text(goalText("Tibber regelt het laden", "Tibber controls charging")).font(.headline)
                Text("\(trips.filter(\.onTime).count)/\(trips.count) " + goalText("zichtbare vertrekken op tijd bevestigd", "visible departures confirmed on time"))
                Text("\(trips.filter { $0.session.comparable }.count)/\(trips.count) " + goalText("vergelijkbaar", "comparable"))
                Text(goalText("De meting toont wanneer de auto laadde. Het schema van Tibber kennen we niet.",
                              "Measurements show when the car charged. Tibber’s schedule is unknown.")).font(.footnote)
            } else if car == nil {
                Text(goalText("Autogegevens niet beschikbaar.", "Car data unavailable."))
            }
            if let check { WeeklyAccuracy(check: check) }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding()
        .background(.tint.opacity(0.08), in: RoundedRectangle(cornerRadius: 22)).padding(12)
    }

    private var detail: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let trip, let selected {
                Button("‹ " + dayLabel(selected)) { selection = WeekSelection(day: selected) }.frame(minHeight: 44)
                ReviewTrip(trip: trip, time: time, interval: interval)
            } else {
                if chosen != nil, car != nil { Text(goalText("Dit vertrek is niet meer beschikbaar.", "Departure no longer available.")) }
                Text(day.map(dayLabel) ?? [days.first, days.last].compactMap { $0.map { dayLabel($0.day) } }.joined(separator: " – "))
                    .font(.title3.bold())
                WeekBill(week: day == nil ? week : HomeWeek(days.filter { $0.day == day }))
                ForEach(trips, id: \.session.departure) { item in
                    if day == nil || day == HomeWeek.dateKey(item.time, calendar: calendar) {
                        Button {
                            selection = WeekSelection(departure: item.session.departure)
                        } label: {
                            Text(goalText("Laadsessie", "Charging session") + " · " + time(item.session.departure) + " ›")
                                .frame(minHeight: 44)
                        }.buttonStyle(.bordered)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding()
        .id(chosen ?? day ?? "week")
    }
}

private struct WeeklyAccuracy: View {
    let check: WeekCheck

    private var tip: String {
        switch check.tip {
        case "solar": goalText("Zet de vaatwasser aan als je zonnestroom teruglevert.",
                               "Run the dishwasher when you’re exporting solar power.")
        case "usage": goalText("Je huis gebruikte meer dan verwacht. Bekijk de piekuren in Mijn dag.",
                               "Your home used more than expected. Review peak hours in My day.")
        case "clouds": goalText("Je wekte minder op dan verwacht. Bekijk ook de planning bij minder zon.",
                                "You generated less than expected. Check the plan for less sunshine too.")
        case "coverage": goalText("Er ontbreken metingen of verwachtingen. Bekijk de installatiestatus als dit zo blijft.",
                                  "Some readings or forecasts are missing. Check installation status if this continues.")
        case "early": goalText("De vergelijking groeit met elk gemeten kwartier.",
                               "Each measured quarter adds to the comparison.")
        default: goalText("Bekijk voor het volgende wasmoment de tip op Vandaag.", "See Today for your next laundry window.")
        }
    }

    private func n(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...1)))
    }

    var body: some View {
        Divider()
        if let share = check.share {
            Text(String(share) + goalText("% van je zonnestroom zelf gebruikt", "% of your solar used at home")).bold()
        }
        Text(tip).font(.subheadline)
        DisclosureGroup(goalText("Verwacht en gemeten", "Forecast and actuals")) {
            VStack(alignment: .leading, spacing: 9) {
                Text("\(check.matched)/\(check.slots) " + goalText("kwartieren met een verwachting én een meting", "completed quarters with both readings and forecasts"))
                if let pv = check.solar, let load = check.home, let forecast = check.expectedSolar, let expected = check.expectedHome {
                    Text(goalText("Verwacht → gemeten", "Forecast → measured")).bold()
                    Text(goalText("Zon", "Solar") + " · \(n(forecast)) → \(n(pv)) kWh")
                    Text(goalText("Huis zonder auto", "Home excluding car") + " · \(n(expected)) → \(n(load)) kWh")
                }
                if let solar = check.solarError, let home = check.homeError {
                    Text(goalText("Gemiddelde absolute afwijking per kwartier", "Mean absolute error per quarter")).bold()
                    Text(goalText("Zon", "Solar") + " \(n(solar)) W · " + goalText("Huis", "Home") + " \(n(home)) W")
                    if let s = check.priorSolarError, let h = check.priorHomeError {
                        Text(goalText("Een week eerder", "One week earlier") + " · \(n(s)) W / \(n(h)) W")
                    }
                }
                if let error = check.batteryError {
                    Text(goalText("Thuisaccu", "Home battery") + " · \(n(error)) " +
                         goalText("procentpunt", "percentage points") + " (\(check.batterySamples)×)")
                }
            }
            .font(.footnote).monospacedDigit().frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8)
        }.fixedSize(horizontal: false, vertical: true)
        .accessibilityIdentifier("week.accuracy")
    }
}

private struct DayBars: View {
    @Environment(\.dynamicTypeSize) private var textSize
    let days: [FinanceDay]
    let selected: String?
    let choose: (String) -> Void

    var body: some View {
        let peak = max(0.01, days.compactMap { HomeWeek([$0]).saved.map(abs) }.max() ?? 0)
        let layout = textSize.isAccessibilitySize ? AnyLayout(VStackLayout()) : AnyLayout(HStackLayout(spacing: 1))
        layout {
            ForEach(days) { d in
                let n = HomeWeek([d]).saved
                Button { choose(d.day) } label: {
                    if textSize.isAccessibilitySize {
                        Text(dayLabel(d.day) + " · " + effect(n)).frame(minHeight: 44)
                    } else {
                        VStack(spacing: 5) {
                            Text(n?.formatted(.number.precision(.fractionLength(2))) ?? "—")
                                .lineLimit(1).minimumScaleFactor(0.68)
                            ZStack {
                                Divider()
                                if let n {
                                    RoundedRectangle(cornerRadius: 3)
                                        .fill(n < 0 ? Color.orange : Color.accentColor)
                                        .frame(width: 16, height: 36 * abs(n) / peak)
                                        .offset(y: -18 * n / peak)
                                }
                            }.frame(height: 74)
                            Text(String(d.day.suffix(2)))
                        }.font(.caption.monospacedDigit()).frame(maxWidth: .infinity).padding(.vertical, 6)
                    }
                }
                .buttonStyle(.plain)
                .background(.tint.opacity(selected == d.day ? 0.16 : 0), in: RoundedRectangle(cornerRadius: 10))
                .accessibilityLabel(dayLabel(d.day) + " · " + effect(n))
                .accessibilityAddTraits(selected == d.day ? .isSelected : [])
                .accessibilityIdentifier("week.day." + d.day)
            }
        }
    }
}

private struct WeekBill: View {
    let week: HomeWeek
    var body: some View {
        if let saved = week.saved {
            Text(goalText("Vergeleken met hetzelfde huis zonder thuisaccu, bij hetzelfde verbruik en dezelfde zon.",
                          "Compared with the same home without a battery, using the same consumption and sunlight."))
            LabeledContent(goalText("Zonder thuisaccu · schatting", "Without battery · estimate"), value: money(week.baseline))
            LabeledContent(goalText("Netkosten met accu", "Grid cost with battery"), value: money(week.grid))
                .accessibilityIdentifier("week.grid")
            LabeledContent(goalText("Slijtage · schatting", "Wear · estimate"), value: money(week.wear))
            if let baseline = week.baseline, let grid = week.grid, let wear = week.wear {
                let remainder = (100 * (saved - baseline + grid + wear)).rounded() / 100
                if remainder != 0 {
                    LabeledContent(goalText("Afrondingsverschil", "Rounding difference"), value: money(remainder))
                }
            }
            Text(goalText("Schatting", "Estimate") + " · " + effect(saved)).font(.headline)
            if week.provisional { Text(goalText("Voorlopige bedragen", "Provisional amounts")) }
            if week.partial {
                Text(goalText("Alleen perioden met metingen én prijzen tellen mee.", "Only intervals with readings and prices count."))
            }
            DisclosureGroup(goalText("Hoe is dit berekend?", "How is this calculated?")) {
                VStack(alignment: .leading, spacing: 10) {
                    if let buy = week.buy, let credit = week.credit {
                        LabeledContent(goalText("Stroom gekocht", "Electricity imported"), value: money(buy))
                        LabeledContent(goalText("Waarde teruglevering", "Export credit"), value: money(credit))
                        if week.refund != 0 {
                            LabeledContent(goalText("Teruggave energiebelasting · schatting", "Energy tax refund · estimate"),
                                           value: money(week.refund))
                        }
                        if let grid = week.grid {
                            let split = (100 * (grid - buy + credit + week.refund)).rounded() / 100
                            if split != 0 {
                                LabeledContent(goalText("Afrondingsverschil", "Rounding difference"), value: money(split))
                            }
                        }
                        if week.refund != 0 {
                            Text(goalText("Inkoop min teruglevering en teruggave geeft de netkosten. De teruggave geldt alleen voor netstroom die je accu heeft teruggeleverd. Bedragen zijn per dag afgerond.",
                                          "Grid cost is imports minus export credit and refund. The refund only covers grid power your battery fed back. Amounts are rounded daily."))
                        } else {
                            Text(goalText("Inkoop min teruglevering geeft de netkosten. Bedragen zijn per dag afgerond.",
                                          "Grid cost is imports minus export credit. Amounts are rounded daily."))
                        }
                    } else {
                        Text(goalText("De uitsplitsing van inkoop en teruglevering ontbreekt voor deze periode.",
                                      "No import and export split for this period."))
                    }
                    Text(goalText("We trekken de netkosten en de geschatte slijtage per geleverde kWh af van de kosten zonder accu. Laadverlies zit al in de netmeting. Vaste kosten vallen weg.",
                                  "We subtract grid cost and estimated wear per discharged kWh from the no-battery cost. The meter includes charging losses. Fixed costs cancel out."))
                }.font(.subheadline).padding(.vertical, 8)
            }
        } else {
            Text(goalText("Geen bedrag bekend. We missen metingen of prijzen. Deze dagen tellen niet mee.",
                          "No amount available. Readings or prices are missing. These days are excluded."))
        }
    }
}

private func kwh(_ n: Double?) -> String {
    n.map { $0.formatted(.number.precision(.fractionLength(0...3))) + " kWh" } ?? "—"
}

func firstConfirmationLabel(late: Bool) -> String {
    late ? goalText("Pas na vertrek bevestigd", "First confirmed after departure")
         : goalText("Eerst bevestigd", "First confirmed")
}

func departureLabel(_ status: String) -> String {
    switch status {
    case "confirmed": goalText("Doel op tijd bevestigd", "Target confirmed in time")
    case "below": goalText("Laatste meting onder doel", "Last reading below target")
    default: goalText("Stand bij vertrek onbekend", "Level at departure unknown")
    }
}

private struct ReviewTrip: View {
    let trip: HomeWeek.Departure
    let time: (String) -> String
    @Binding var interval: Int
    private var row: CarComparison.Session { trip.session }

    var body: some View {
        Text(departureLabel(row.departureStatus ?? (trip.onTime ? "confirmed" : "unknown"))).font(.headline)
        LabeledContent(goalText("Doel", "Target"), value: row.target.formatted() + "% · " + time(row.departure))
        if let at = row.levelAt, let pct = row.levelPct {
            LabeledContent(goalText("Laatste meting", "Last reading"), value: pct.formatted() + "% · " + time(at))
        }
        if let first = trip.confirmed, let stamp = row.reached {
            LabeledContent(firstConfirmationLabel(late: first > trip.time), value: time(stamp))
        }
        if let start = row.start { LabeledContent(goalText("Plan vastgelegd", "Plan saved"), value: time(start)) }
        if row.comparable, let a = row.measuredEur, let b = row.plannedEur {
            comparison(a, b)
            if let estimate = row.chargeEstimate, let actual = row.chargeActual {
                DisclosureGroup(goalText("Laadkosten van de auto", "Car charging costs")) {
                    LabeledContent(goalText("Verwacht in het proefplan", "Trial forecast"), value: money(estimate))
                    LabeledContent(goalText("Op basis van metingen", "Based on readings"), value: money(actual))
                    Text(goalText("Bij de eigen laadvolumes, inclusief gemiste teruglevering. Al verwerkt in de netkosten.",
                                  "At each plan’s own volume, including lost exports. Already included in grid costs."))
                        .font(.footnote)
                }
            }
            DisclosureGroup(goalText("Vergelijk de laaduren", "Compare charging times")) {
                QuarterList(row: row, time: time, index: $interval)
            }
        } else {
            Text(goalText("Geen kostenvergelijking. ", "No cost comparison. ") + comparisonReason(row.reason ?? "gap"))
        }
        DisclosureGroup(goalText("Meetgegevens en Joulo", "Readings and Joulo")) {
            VStack(alignment: .leading, spacing: 10) {
                LabeledContent(goalText("Laadpaal", "Charger"), value: kwh(row.chargerKwh))
                LabeledContent(goalText("Autometer", "EV meter"), value: kwh(row.measuredKwh))
                LabeledContent(goalText("Gepland", "Planned"), value: kwh(row.plannedKwh))
                Text(goalText("De netmeter telt de auto al mee. De laadpaal dient als controle.",
                              "The grid meter includes the car. The charger is a cross-check."))
                if let fee = row.receipt?.fee {
                    LabeledContent(goalText("Joulo · schatting", "Joulo · estimate"), value: money(Double(fee) / 100))
                } else {
                    Text(goalText("Geen bevestigde vergoeding beschikbaar.", "No confirmed reward available."))
                }
                Text(goalText("Een vergoeding staat los van de besparing van je thuisaccu.",
                              "Rewards are separate from battery savings."))
            }.font(.subheadline).padding(.vertical, 8)
        }
    }

    @ViewBuilder private func comparison(_ a: Double, _ b: Double) -> some View {
        let diff = ((a - b) * 100).rounded() / 100
        Text(goalText("Netkosten huis en auto", "Home and car grid costs")).font(.headline)
        LabeledContent(goalText("Gemeten laadpatroon", "Measured schedule"), value: money(a))
        LabeledContent(goalText("EMS-plan · simulatie", "EMS plan · simulation"), value: money(b))
        Text(diff == 0 ? goalText("Gelijke kosten", "Same cost") : diff > 0 ?
             goalText("EMS zou \(money(diff)) goedkoper zijn.", "EMS would cost \(money(diff)) less.") :
             goalText("Gemeten was \(money(-diff)) lager.", "Actual cost was \(money(-diff)) lower.")).font(.headline)
        Text(goalText("Voor de kosten rekenen we beide laadpatronen om naar de kleinste van de twee hoeveelheden. Het huisverbruik blijft gelijk. Het verschil telt niet mee als besparing.",
                      "We price both schedules at the smaller charge volume, keeping home demand fixed. The difference is excluded from savings."))
        LabeledContent(goalText("Zon · gemeten / simulatie", "Solar · measured / simulated"),
                       value: kwh(row.measuredSolar) + " / " + kwh(row.plannedSolar))
    }
}

private struct QuarterList: View {
    let row: CarComparison.Session
    let time: (String) -> String
    @Binding var index: Int
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let slots = row.quarters, slots.indices.contains(index) {
                let q = slots[index]
                Text(goalText("Boven gemeten · onder EMS-plan", "Top measured · bottom EMS plan"))
                IntervalStrip(slots: slots, time: time, index: $index)
                Picker(goalText("Tijdvak", "Interval"), selection: $index) {
                    ForEach(slots.indices, id: \.self) { i in
                        Text(time(slots[i].start)).tag(i)
                    }
                }
                Text(time(q.start) + " – " + time(q.end))
                LabeledContent(goalText("Auto gemeten", "Car measured"), value: kwh(q.measuredKwh))
                LabeledContent(goalText("Auto gepland", "Car planned"), value: kwh(q.plannedKwh))
                LabeledContent(goalText("In kosten · meting / plan", "Priced · actual / plan"),
                               value: kwh(q.measuredPricedKwh) + " / " + kwh(q.plannedPricedKwh))
                LabeledContent(goalText("Netafname zonder auto", "Net import excluding car"), value: kwh(q.homeNetKwh))
                LabeledContent(goalText("Inkoop per kWh", "Import per kWh"), value: money(q.buy, digits: 4))
                LabeledContent(goalText("Teruglevering per kWh", "Export per kWh"), value: money(q.sell, digits: 4))
                LabeledContent(goalText("Huis en auto · meting", "Home and car · actual"), value: money(q.measuredEur, digits: 4))
                LabeledContent(goalText("Huis en auto · simulatie", "Home and car · simulation"), value: money(q.plannedEur, digits: 4))
            } else {
                Text(goalText("Geen kwartierdetails opgeslagen.", "No quarter-hour breakdown saved."))
                windows(row.measuredWindows, goalText("Gemeten", "Measured"))
                windows(row.plannedWindows, goalText("Gepland", "Planned"))
            }
        }.font(.subheadline).padding(.vertical, 8)
    }

    @ViewBuilder private func windows(_ spans: [CarComparison.Span]?, _ label: String) -> some View {
        if let spans, !spans.isEmpty {
            Text(label).bold()
            ForEach(spans, id: \.start) { span in Text(time(span.start) + " – " + time(span.end)) }
        }
    }
}

private struct IntervalStrip: View {
    let slots: [CarComparison.Quarter]
    let time: (String) -> String
    @Binding var index: Int

    var body: some View {
        let peak = max(0.001, slots.map { max($0.measuredKwh, $0.plannedKwh) }.max() ?? 0)
        ScrollViewReader { reader in
            ScrollView(.horizontal) {
                LazyHStack {
                    ForEach(slots.indices, id: \.self) { i in
                        let q = slots[i]
                        Button {
                            index = i
                        } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(time(q.start)).font(.caption)
                                Capsule().fill(Color.accentColor).frame(width: 92 * q.measuredKwh / peak, height: 6)
                                Capsule().fill(.blue).frame(width: 92 * q.plannedKwh / peak, height: 6)
                            }
                            .frame(width: 96, alignment: .leading).padding(8)
                            .background(.tint.opacity(i == index ? 0.18 : 0.04), in: RoundedRectangle(cornerRadius: 12))
                        }
                        .buttonStyle(.plain)
                        .accessibilityValue(kwh(q.measuredKwh) + " / " + kwh(q.plannedKwh))
                        .accessibilityAddTraits(i == index ? .isSelected : [])
                        .id(i)
                    }
                }
            }
            .onAppear { reader.scrollTo(index, anchor: .center) }
            .onChange(of: index) { _, i in reader.scrollTo(i, anchor: .center) }
        }
    }
}
