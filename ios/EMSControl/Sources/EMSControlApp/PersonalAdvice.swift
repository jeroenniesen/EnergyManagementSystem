import SwiftUI
import EMSControlCore

private enum Routine: String, CaseIterable {
    case standard, free, comfort, late, skip

    var title: String {
        switch self {
        case .standard: goalText("Standaard · inclusief zon","Default · includes solar")
        case .free: goalText("Goedkoopste netstroom · 07–22 uur","Lowest grid price · 07–22")
        case .comfort: goalText("Overdag · 09–17 uur","Daytime · 09–17")
        case .late: goalText("Na het werk · 18–22 uur","After work · 18–22")
        case .skip: goalText("Geen wastip","No laundry tip")
        }
    }
}

struct AdvicePreferences: DynamicProperty {
    @AppStorage("ems.routine.weekday") private var weekday = "standard"
    @AppStorage("ems.routine.weekend") private var weekend = "standard"
    @AppStorage("ems.routine.once") private var once = ""

    fileprivate func usual(_ day: DailyAdvice.Day) -> Routine {
        Routine(rawValue:day.weekend ? weekend : weekday) ?? .standard
    }
    fileprivate func choice(_ day: DailyAdvice.Day) -> Routine {
        if once.hasPrefix(day.day + "/"), let value = Routine(rawValue:String(once.dropFirst(day.day.count + 1))) {
            return value
        }
        return usual(day)
    }
    fileprivate func select(_ value: Routine, day: DailyAdvice.Day, remember: Bool = false) {
        if remember {
            if day.weekend { weekend = value.rawValue } else { weekday = value.rawValue }
            once = ""
        } else { once = day.day + "/" + value.rawValue }
    }
    func custom(_ data: DailyAdvice?, at now: Date) -> Bool {
        guard let data, let day = data.target(at:now) else { return false }
        return data.away || day.away || choice(day) != .standard
    }
}

struct ExtraCostReason: View {
    let totals: FinanceTotals
    var body: some View {
        if let grid = totals.gridCostEur, let baseline = totals.baselineCostEur, let wear = totals.batteryCostEur {
            VStack(alignment:.leading,spacing:6) {
                Text(goalText("Netkosten ","Grid cost ") + grid.formatted(.currency(code:"EUR")))
                Text(goalText("Slijtage ","Wear ") + wear.formatted(.currency(code:"EUR")))
                Text(goalText("Zonder accu ","Without battery ") + baseline.formatted(.currency(code:"EUR")))
                Text(grid > baseline ? goalText("De netkosten liggen al boven de schatting zonder accu.","Grid costs already exceed the estimate without a battery.") :
                     goalText("Het voordeel op je netkosten dekt de geschatte slijtage nog niet.","The grid savings do not yet cover estimated wear."))
            }
        }
    }
}

struct UsageNote: View {
    let data: DailyAdvice?
    var body: some View {
        TimelineView(.periodic(from: .now, by: 30)) { tick in
            if let data, let u = data.usage, u.unusual, data.target(at:tick.date) != nil {
                DisclosureGroup(u.actual > u.typical ? goalText("Meer verbruikt dan gewoonlijk","Higher use than usual") :
                                    goalText("Minder verbruikt dan gewoonlijk","Lower use than usual")) {
                    VStack(alignment:.leading,spacing:6) {
                        Text(data.time(u.start) + " – " + data.time(u.end))
                        Text(kwh(u.actual) + goalText(" in huis, zonder auto. Gewoonlijk "," at home, excluding the car. Usually ") + kwh(u.typical))
                        Text(goalText("Mediaan van hetzelfde uur op ","Median for the same hour on ") + String(u.samples)
                             + goalText(" vergelijkbare dagen. We weten niet welk apparaat het verschil maakte."," similar days. We cannot identify the appliance behind this difference."))
                    }.font(.subheadline)
                }.accessibilityIdentifier("day.usageNote")
            }
        }
    }
    private func kwh(_ x: Double) -> String { x.formatted(.number.precision(.fractionLength(0...2))) + " kWh" }
}

private struct WindowEstimate: View {
    let data: DailyAdvice
    let day: DailyAdvice.Day
    let choice: Routine
    let now: Date
    private func money(_ x: Double) -> String { x.formatted(.currency(code:"EUR")) }
    var body: some View {
        if let w = day.windows[choice.rawValue], let start = ISOTimestamp.parse(w.start),
           let end = ISOTimestamp.parse(w.end), start >= now, end > start {
            DisclosureGroup {
                VStack(alignment:.leading,spacing:6) {
                    Text(goalText("Gemiddeld over alle resterende startmomenten ","Average over remaining starts ") + money(w.baseline))
                    Text(abs(w.saving) < 0.005 ? goalText("Nauwelijks verschil","Little difference") :
                         money(abs(w.saving)) + (w.saving>0 ? goalText(" goedkoper"," less") : goalText(" duurder"," more")))
                    Text(goalText("Raming voor één was van 1 kWh in twee uur op netstroom, zonder eigen zon of accu. Je start zelf.",
                                  "Estimate for one 1 kWh wash over two hours on grid power, excluding solar and storage. You start it yourself."))
                }.font(.subheadline)
            } label: {
                Text(data.time(w.start) + " – " + data.time(w.end) + " · ≈ " + money(w.cost))
                    .font(.headline).monospacedDigit().frame(minHeight:44)
            }
        } else {
            Text(goalText("Geen volledig geprijsd wasmoment binnen deze uren.","No fully priced laundry slot in these hours.")).font(.subheadline)
        }
    }
}

struct PersonalAdvice<Original: View>: View {
    let data: DailyAdvice?
    let theme: EMSTheme
    @ViewBuilder let original: () -> Original
    private var preferences = AdvicePreferences()
    @State private var expanded = false

    var body: some View {
        TimelineView(.periodic(from: .now, by: 30)) { tick in
            if let data, let day = data.target(at:tick.date) {
                advice(data, day, tick.date)
            } else { original() }
        }
    }
    @ViewBuilder private func advice(_ data: DailyAdvice, _ day: DailyAdvice.Day, _ now: Date) -> some View {
        let custom = preferences.custom(data,at:now)
        let when = day.day == data.day ? goalText("Vandaag","Today") : goalText("Morgen","Tomorrow")
        let current = preferences.choice(day)
        VStack(alignment:.leading,spacing:8) {
            if !custom { original() }
            VStack(alignment:.leading,spacing:6) {
                if day.away {
                    Text(when + goalText(" · Vakantiestand. Het wasadvies is gepauzeerd."," · Away mode. Laundry advice is paused."))
                } else {
                    if custom {
                        Text(when + " · " + current.title).font(.subheadline.bold())
                        if current != .skip { WindowEstimate(data:data,day:day,choice:current,now:now) }
                    }
                    DisclosureGroup(isExpanded:$expanded) {
                        controls(day,current)
                    } label: {
                        Text(goalText("Pas wasadvies aan","Adjust laundry advice") + " · " + when)
                            .frame(minHeight:44)
                    }.accessibilityIdentifier("day.routine")
                    if custom && !data.away && current != .skip {
                        DisclosureGroup(goalText("Algemeen advies met eigen zon","General advice with solar")) { original() }
                    }
                }
            }.dashboardGroup(theme)
        }
    }
    private func controls(_ day: DailyAdvice.Day, _ current: Routine) -> some View {
        let period = day.weekend ? goalText("weekenddagen","weekends") : goalText("werkdagen","weekdays")
        return VStack(alignment:.leading,spacing:8) {
            Picker(goalText("Wanneer past het?","What suits you?"),selection:Binding(
                get:{ current },set:{ preferences.select($0,day:day) })) {
                    ForEach(Routine.allCases,id:\.self) { Text($0.title).tag($0) }
                }.pickerStyle(.menu).frame(minHeight:44)
            Text(goalText("Alleen dit advies op dit apparaat verandert. Meldingen en apparaten blijven gelijk.",
                          "Only this advice on this device changes. Notifications and devices stay the same.")).font(.footnote)
            if current != preferences.usual(day) {
                Button(goalText("Onthoud voor ","Remember for ") + period) {
                    preferences.select(current,day:day,remember:true)
                }.frame(minHeight:44)
                Button(goalText("Herstel routine","Restore routine")) {
                    preferences.select(preferences.usual(day),day:day)
                }.frame(minHeight:44)
            } else {
                Text(goalText("Jouw routine voor ","Your routine for ") + period).font(.footnote)
            }
        }.buttonStyle(.borderless).sensoryFeedback(.selection,trigger:current)
    }
}
