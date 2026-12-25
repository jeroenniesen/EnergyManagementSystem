import SwiftUI
import EMSControlCore

private struct GuideSettings: Identifiable { let id: InstallationPage }

/// Read-only tour of the current installation. Recovery stays in the normal
/// settings flow so local, remote and read-only permissions are unchanged.
struct HomeGuide: View {
    enum Page: String, CaseIterable {
        case start, roles, today, help, week

        var title: String {
            switch self {
            case .start: goalText("Start", "Start")
            case .roles: goalText("Wie doet wat?", "Who does what?")
            case .today: goalText("Vandaag", "Today")
            case .help: goalText("Hulp", "Help")
            case .week: goalText("Je week", "Your week")
            }
        }
    }

    @Environment(DashboardStore.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var page: Page = .start
    @State private var started = false
    @State private var settings: GuideSettings?
    let manual: Bool
    let openCar: () -> Void

    var body: some View {
        NavigationStack {
            if let snapshot = store.snapshot {
                GuideContent(snapshot: snapshot, page: $page, manual: manual,
                             settings: $settings, openCar: openCar)
                    .onAppear {
                        guard !started else { return }
                        started = true
                        if let day = snapshot.firstWeekDay {
                            page = day == 7 ? .week : day >= 3 ? .today : .start
                        }
                    }
                    .navigationTitle(goalText("Wegwijs in EMS", "Getting to know EMS"))
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button(goalText("Sluiten", "Close")) { dismiss() }
                        }
                    }
                    .sheet(item: $settings, onDismiss: {
                        if !store.demoSessionActive { Task { await store.refresh() } }
                    }) { selected in
                        SettingsView(showsSignOut: false, initialPage: selected.id)
                    }
            } else {
                Button(goalText("Sluiten", "Close")) { dismiss() }
            }
        }
    }
}

private struct GuideContent: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.dynamicTypeSize) private var textSize
    let snapshot: MobileDashboardSnapshot
    @Binding var page: HomeGuide.Page
    let manual: Bool
    @Binding var settings: GuideSettings?
    let openCar: () -> Void
    private var car: CarPlanSnapshot { snapshot.carPlan }
    private var now: Date { store.demoSessionActive ? snapshot.generatedAt : Date() }
    private var calendar: Calendar { HomeWeek.calendar(car) }
    private var hour: Int { calendar.component(.hour, from: now) }
    private var evening: Bool { hour >= 18 || hour < 5 }
    private var morning: Bool { (5..<12).contains(hour) }
    private var flows: EnergyFlow { EnergyFlow(status: snapshot.status, freshness: snapshot.freshness) }
    private var missing: Bool { store.isStale || flows.grid == nil || flows.battery == nil }
    private var waiting: Bool { car.departureState == .waiting }
    private var fix: Bool {
        car.enabled && ["expired","unlinked","authorization","changed","revoked"].contains(car.tibberVehicle?.status ?? "")
    }
    private var tibber: Bool { car.enabled && car.parallel?.declared == true }

    private func time(_ date: Date) -> String {
        date.formatted(Date.FormatStyle(timeZone: calendar.timeZone).weekday(.abbreviated).hour().minute())
    }

    private var headline: String {
        if store.isStale && page != .week { return goalText("Wachten op actuele metingen", "Waiting for fresh readings") }
        switch page {
        case .start:
            return missing ? goalText("We missen een meting", "A reading is missing") :
                goalText("Je netmeter en thuisaccu geven metingen door", "Your grid meter and battery are reporting")
        case .roles:
            return tibber ? goalText("Tibber ingesteld voor slim laden", "Tibber selected for smart charging") :
                goalText("Zo werkt je huis", "How your home works")
        case .today:
            if evening { return goalText("Klaar voor de nacht?", "Ready for tonight?") }
            if morning { return goalText("Hoe begon je dag?", "How was your morning?") }
            return goalText("Je stroom op dit moment", "Your power right now")
        case .help:
            return fix ? goalText("Controleer je Tibber-koppeling", "Check your Tibber connection") :
                goalText("Metingen controleren", "Check readings")
        case .week:
            return goalText("De afgelopen zeven dagen", "The last seven days")
        }
    }

    var body: some View {
        DuoViewport { layout in
            if let columns = layout.columns {
                columns.arrange { ScrollView { scene } } trailing: { ScrollView { content } }
            } else if let table = layout.table {
                table.arrange { ScrollView { scene } } lower: { ScrollView { content } }
            } else {
                GeometryReader { proxy in
                    let wide = proxy.size.width >= 660 && proxy.size.height < 500 && !textSize.isAccessibilitySize
                    let stack = wide ? AnyLayout(HStackLayout(alignment: .top, spacing: 0)) :
                        AnyLayout(VStackLayout(spacing: 0))
                    ScrollView {
                        stack {
                            scene.frame(width: wide ? proxy.size.width * 0.43 : nil)
                            content
                        }
                    }
                }
            }
        }
    }

    private var scene: some View {
        VStack(alignment: .leading, spacing: 10) {
            Picker(goalText("Onderwerp", "Topic"), selection: $page) {
                ForEach(HomeGuide.Page.allCases, id: \.self) { item in
                    Text(item.title).tag(item)
                }
            }
            .pickerStyle(.menu).frame(minHeight: 44)
            .accessibilityIdentifier("guide.topic")
            Text(headline).font(.title2.bold()).fixedSize(horizontal: false, vertical: true)
            if let art = EnergyHomeView.illustration(at: now, sky: nil) {
                ArtImage(image: art, date: now).frame(maxWidth: .infinity, maxHeight: 160)
                    .accessibilityHidden(true)
            }
        }
        .padding().frame(maxWidth: .infinity, alignment: .leading)
        .background(.tint.opacity(0.09), in: RoundedRectangle(cornerRadius: 20)).padding()
    }

    @ViewBuilder private var content: some View {
        VStack(alignment: .leading, spacing: 14) {
            if store.isStale && page != .week {
                Text(goalText("Controleer je verbinding met EMS.", "Check your connection to EMS."))
                next(.week)
            } else {
                switch page {
                case .start:
                    meter
                    battery
                    trip
                    next(missing || waiting || fix ? .help : .roles)
                case .roles:
                    roles
                    next(.today)
                case .today:
                    today
                    next(.week)
                case .help:
                    help
                    next(.today)
                case .week:
                    GuideWeek(car: car).id(store.connectionRevision)
                    WeekReviewButton()
                }
            }
        }
        .padding().frame(maxWidth: .infinity, alignment: .leading)
    }

    private func next(_ target: HomeGuide.Page) -> some View {
        Button { page = target } label: {
            Label(target.title, systemImage: "chevron.right").frame(minHeight: 44)
        }.accessibilityIdentifier("guide.next." + target.rawValue)
    }

    private var meter: some View {
        let detail = flows.grid.map {
            ($0 > 0 ? goalText("Teruglevering", "Export") : goalText("Afname", "Import")) + " · " + flowPower($0)
        } ?? goalText("Geen actuele meting", "No recent reading")
        return GuideRow("powerplug", goalText("Netmeter", "Grid meter"), detail)
    }

    private var battery: some View {
        let detail = flows.battery.map { watts in
            let action = watts > 50 ? goalText("Laadt", "Charging") :
                watts < -50 ? goalText("Levert stroom", "Supplying power") : goalText("In rust", "Idle")
            return EnergyFlow.batteryPercent(snapshot.status.socPct) + " · " + action + " · " + flowPower(watts)
        } ?? goalText("Geen actuele meting", "No recent reading")
        return GuideRow("battery.75percent", goalText("Thuisaccu", "Home battery"), detail)
    }

    @ViewBuilder private var trip: some View {
        if let plan = car.journey?.recommended, let title = car.departureHeadline {
            GuideRow("car", title, goalText("Doel", "Target") + " · " + EnergyFlow.batteryPercent(plan.targetPct)
                     + " · " + (ISOTimestamp.parse(plan.readyBy).map(time) ?? "—"))
        } else if waiting {
            GuideRow("car", goalText("Geen actuele accustand", "No recent battery reading"),
                     goalText("Bekijk de bron bij Auto.", "Check the source in Car."))
        } else if car.enabled, car.needsSchedule == true, car.pausedForAway != true, car.skipToday?.active != true {
            GuideRow("car", goalText("Nog geen vertrektijd", "No departure time yet"),
                     goalText("Kies bij Auto wanneer je wilt vertrekken.", "Choose a departure time in Car."))
        }
    }

    @ViewBuilder private var roles: some View {
        GuideRow("powerplug", goalText("Netmeter", "Grid meter"),
                 goalText("Meet wat je koopt en teruglevert.", "Measures what you buy and export."))
        let mode = snapshot.status.writingState != .live ? goalText("EMS kijkt alleen mee.", "EMS is observing only.") :
            manual ? goalText("Je eigen instelling heeft voorrang.", "Your override takes priority.") :
            goalText("EMS plant wanneer de accu laadt en stroom levert.", "EMS plans when to charge and supply power.")
        GuideRow("battery.75percent", goalText("Thuisaccu", "Home battery"), mode)
        if car.enabled {
            let schedule = tibber ? goalText("Je beheert de laadtijden bij Tibber. ", "Manage charging times in Tibber. ") : ""
            GuideRow("car", goalText("Auto", "Car"), schedule +
                     goalText("EMS geeft advies en bedient de laadpaal niet.", "EMS advises without controlling the charger."))
            if car.parallel?.balancing == true {
                Text(goalText("Volgens je instellingen bewaakt de laadpaal de stroomgrens.",
                              "Your settings indicate the charger manages the current limit.")).font(.subheadline)
            }
        }
    }

    private var busiest: ReportSeriesBucket? {
        guard !store.isStale, snapshot.report.period == "day" else { return nil }
        return snapshot.report.series.filter { item in
            guard item.samples > 0, item.houseKwh > 0,
                  let start = ISOTimestamp.parse(item.start) else { return false }
            return start.addingTimeInterval(900) <= now && calendar.isDate(start, inSameDayAs: now)
        }.max { $0.houseKwh < $1.houseKwh }
    }

    @ViewBuilder private var today: some View {
        if let peak = busiest, let start = ISOTimestamp.parse(peak.start) {
            GuideRow("clock", goalText("Drukste gemeten kwartier","Busiest measured quarter hour") + " · " + time(start),
                     peak.houseKwh.formatted(.number.precision(.fractionLength(0...3))) +
                     goalText(" kWh in huis, zonder auto. Alleen gemeten kwartieren van vandaag tellen mee.",
                              " kWh at home, excluding the car. Only measured intervals today count."))
        }
        if morning, car.enabled, let last = HomeWeek.departures(car, dates: [HomeWeek.dateKey(now, calendar: calendar)], now: now).first {
            let detail = last.confirmed.map { stamp in
                (last.onTime ? goalText("Op tijd bevestigd", "Confirmed on time") :
                    goalText("Pas later bevestigd", "First confirmed later")) + " · " + time(stamp)
            } ?? goalText("Niet bevestigd", "Unconfirmed")
            GuideRow("car", EnergyFlow.batteryPercent(last.target) + " · " + time(last.time), detail)
        }
        if evening { trip }
        if let solar = flows.solar { GuideRow("sun.max", goalText("Zonnepanelen", "Solar panels"), flowPower(solar)) }
        battery
        meter
        if !evening { trip }
        if car.enabled {
            Button(goalText("Bekijk Auto", "Open Car"), action: openCar).frame(minHeight: 44)
        }
    }

    @ViewBuilder private var help: some View {
        if waiting || fix {
            GuideRow("car", goalText("Accustand auto", "Car battery"),
                     fix ? goalText("Controleer de toestemming voor de gekozen auto. Je vertrektijd blijft bewaard.",
                                    "Check access for the selected car. Your departure time is kept.") :
                        goalText("Wacht op een nieuwe meting. Controleer bij vertrek de stand in de auto.",
                                 "Wait for a new reading. Check the car before you leave."))
        }
        if missing {
            Text(goalText("Controleer de voeding en netwerkverbinding van de apparatuur.",
                          "Check device power and network connections."))
        } else if !waiting && !fix {
            meter
            battery
            trip
        }
        let vehicle = (waiting || fix) && car.tibberVehicle != nil
        Button(vehicle ? goalText("Open de Tibber-koppeling", "Open Tibber settings") :
            goalText("Bekijk de installatie", "View installation")) {
            settings = GuideSettings(id: vehicle ? .car : .overview)
        }.frame(minHeight: 44)
    }
}

private struct GuideRow: View {
    let icon, title, detail: String
    init(_ icon: String, _ title: String, _ detail: String) {
        self.icon = icon
        self.title = title
        self.detail = detail
    }
    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.headline)
                Text(detail).font(.subheadline).foregroundStyle(.secondary)
            }
        } icon: { Image(systemName: icon).foregroundStyle(.tint) }
        .fixedSize(horizontal: false, vertical: true)
        Divider()
    }
}

private struct GuideWeek: View {
    @Environment(DashboardStore.self) private var store
    let car: CarPlanSnapshot
    @State private var week: HomeWeek?
    @State private var loading = true
    @State private var attempt = 0

    var body: some View {
        Group {
            if let week {
                rows(week)
            } else if loading {
                ProgressView()
            } else {
                Text(goalText("Week niet beschikbaar.", "Week unavailable."))
                Button(goalText("Opnieuw proberen", "Retry")) { attempt += 1 }.frame(minHeight: 44)
            }
        }
        .task(id: attempt) {
            loading = true
            let data = store.demoSessionActive ? store.snapshot?.finance : try? await store.client?.recentWeek()
            guard !Task.isCancelled else { return }
            if let data { week = HomeWeek(data.days) }
            loading = false
        }
    }

    @ViewBuilder private func rows(_ week: HomeWeek) -> some View {
        let amount = week.grid?.formatted(.currency(code: "EUR"))
        let gap = week.count < 7 ? goalText(". Ontbrekende dagen tellen niet mee.", ". Missing days are excluded.") : ""
        let pending = week.provisional ? goalText(" · voorlopig", " · provisional") : ""
        let partial = week.partial ? goalText(". Alleen perioden met metingen én prijzen tellen mee.",
                                              ". Only periods with readings and prices count.") : ""
        GuideRow("powerplug", amount.map { goalText("Stroom van het net na teruglevering", "Grid cost after exports") + " · " + $0 } ??
                 goalText("Nog geen kosten bekend", "No costs yet"),
                 "\(week.count)/7 " + goalText("dagen met bedragen", "days with amounts") + pending + partial + gap)
        if let saved = week.saved {
            let value = abs(saved).formatted(.currency(code: "EUR"))
            GuideRow("eurosign.circle", goalText("Schatting", "Estimate") + " · " + value +
                     (saved < 0 ? goalText(" extra kosten", " extra cost") : goalText(" bespaard", " saved")),
                     goalText("Vergeleken met hetzelfde huis zonder thuisaccu. Teruglevering en slijtage tellen mee.",
                              "Compared with the same home without a battery. Includes exports and wear."))
        }
        let trips = HomeWeek.departures(car, dates: week.dates, now: store.demoSessionActive ? store.snapshot?.generatedAt ?? Date() : Date())
        if car.enabled && !trips.isEmpty {
            let count = trips.filter(\.onTime).count
            GuideRow("car", goalText("Op tijd bevestigd", "Confirmed on time") + " · \(count)/\(trips.count)",
                     goalText("Zichtbare ritten · uitkomst onbekend", "Visible trips · outcome unknown") + " · \(trips.count - count)")
        }
    }
}
