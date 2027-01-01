import SwiftUI
import EMSControlCore

enum CarDashboardDestination: Hashable {
    case plan, battery, schedule
}

// The Car tab (iOS parity iteration 1): a first-class home for everything about the car, mirroring
// the web's Car view (ems/web/frontend/src/Car.tsx). In order:
//   (a) the advisory charge-timing card,
//       read from the dashboard snapshot's carPlan — a single fetched-every-cycle source;
//   (b) "While the car charges" — the home BATTERY's behaviour during a charging session (master
//       toggle applies immediately, modes and watts use the explicit Save action),
//   (c) the weekly-minimum schedule (ev.schedule), rendered read-first with native rows, edited +
//       saved together with mode and watts,
//   (d) a compact detected-sessions history (GET /api/car/sessions) with an honest empty state.
// Sections (b)–(d) are backed by CarStore; (a) reads DashboardStore.
extension CarPlanSnapshot {
    var departureHeadline: String? {
        guard let departureState, let plan = journey?.recommended else { return nil }
        switch departureState {
        case .waiting: return goalText("Geen actuele accustand", "No recent battery reading")
        case .enough:
            if soc?.isEstimate != false {
                return (soc?.ageHours ?? 24) >= 24
                    ? goalText("Controleer de geschatte accustand", "Check the estimated battery level")
                    : goalText("Volgens de schatting heb je genoeg", "Estimated to have enough charge")
            }
            return goalText("Je vertrekdoel is gehaald", "Departure target reached")
        case .plug: return goalText("Sluit je auto aan", "Plug in your car")
        case .check: return goalText("Controleer de laadkabel", "Check the charging cable")
        case .short:
            let level = goalText("Ongeveer ", "About ") + String(Int(plan.endPct.rounded(.down))) + goalText("% bij vertrek", "% at departure")
            guard parallel?.declared == true else { return level }
            return level + goalText(" · Controleer je vertrek in Tibber", " · Check departure in Tibber")
        case .incomplete: return goalText("Je plan is nog niet compleet", "Your plan is incomplete")
        case .planned:
            if focus == "limited" {
                return goalText("Je laadpaal begrenst nu het vermogen", "Your charger is limiting power")
            }
            if focus == "solar", plan.solarKwh >= 1 {
                let quantity = plan.solarKwh.formatted(.number.precision(.fractionLength(0...1)))
                return goalText("Laat de auto aangesloten · ", "Leave your car plugged in · ") + quantity +
                    goalText(" kWh zon mogelijk in het proefplan", " kWh of solar possible in the trial")
            }
            return String(Int(plan.targetPct.rounded(.down))) + (charger == nil
                ? goalText("% lijkt haalbaar als je aansluit", "% looks achievable if plugged in")
                : goalText("% lijkt haalbaar voor vertrek", "% looks achievable by departure"))
        }
    }
}

private struct RideHistory {
    var period = 28
    var selected: String?
    func session(_ data: CarComparison) -> CarComparison.Session? {
        let sessions = data.history(days: period)
        let id = selected ?? (data.profile == nil ? sessions.first?.id : nil)
        return sessions.first { $0.id == id }
    }
}

struct CarView: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(\.colorScheme) private var colorScheme
    let store: CarStore
    @Binding var dashboardDestination: CarDashboardDestination?
    @State private var editBatteryOnArrival = false
    @State private var installationOpen = false
    @State private var rideSelection = "now"
    @State private var compareNow = false
    @State private var scenario = RideScenario()
    @State private var trialTab = 1
    @State private var history = RideHistory()
    @State private var settingsOpen = false
    @State private var showHouse = false
    @State private var editsNextTrip = false
    @State private var showSchedule = false

    private var hasTrip: Bool {
        carPlan.enabled && carPlan.plan != nil && carPlan.pausedForAway != true
            && carPlan.needsAnchor != true && carPlan.needsSchedule != true
    }

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    private var carPlan: CarPlanSnapshot {
        dashboardStore.snapshot?.carPlan ?? .empty
    }

    // The smallest honest "what's the house using right now" — the same coalesced reading the
    // dashboard already exposes (non_ev_load_w); feeds match_home_load's "~N W" copy + the
    // static-discharge warning threshold. nil hides both rather than guessing.
    private var houseLoadW: Double? {
        dashboardStore.snapshot?.status.nonEvLoadW
    }

    private var ride: RideCard? {
        guard hasTrip, !dashboardStore.isStale, carPlan.skipToday?.active != true, carPlan.soc?.stale == false,
              let journey = carPlan.journey, let soc = carPlan.soc?.socPct else { return nil }
        return RideCard(journey: journey, car: carPlan, soc: soc, theme: theme,
                        editable: carPlan.nextTripSupported == true && carPlan.canOperate != false
                            && dashboardStore.client != nil && dashboardStore.client?.restrictedAway != true,
                        scenario: $scenario, trialTab: $trialTab, showHouse: $showHouse,
                        selection: $rideSelection, compare: $compareNow, edit: $editsNextTrip, history: $history)
    }

    var body: some View {
        NavigationStack {
            ZStack {
                background
                DuoViewport(supportsTabletop: hasTrip) { layout in
                    let table = layout.table
                    VStack(spacing: table?.gap ?? 0) {
                        if let table, let plan = carPlan.plan {
                            ScrollView {
                                if let ride {
                                    ride.hero.padding(16)
                                } else {
                                    TripOverview(car: carPlan, plan: plan, theme: theme).padding(16)
                                }
                            }
                            .frame(height: table.top)
                            .clipped()
                        }
                        // The editor always lives in this scroll view, including when a
                        // separate trip overview appears above the horizontal division.
                        ScrollViewReader { proxy in
                            ScrollView {
                                let columns = layout.columns
                                let panes = columns.map { AnyLayout(HStackLayout(alignment: .top, spacing: $0.gap)) }
                                    ?? AnyLayout(VStackLayout(alignment: .leading, spacing: 16))
                                if let comparison = carPlan.parallel, comparison.declared,
                                   let capture = comparison.capture, !dashboardStore.isStale {
                                    TrialCaptureBanner(capture: capture, profile: comparison.profile,
                                                       check: carPlan.installationCheck) {
                                        installationOpen = true
                                    }
                                    .padding(.horizontal, 12)
                                }
                                if let ride {
                                    Group {
                                        if table != nil {
                                            ride.timeline.padding(16)
                                        } else if let columns {
                                            columns.arrange(leading: { ride.hero.padding(12) },
                                                            trailing: { ride.timeline.padding(12) })
                                        } else {
                                            ride.padding(16)
                                        }
                                    }
                                    .id("car.ride")
                                    .task(id: scenario.key(ride.journey, dashboardStore.connectionRevision)) {
                                        await simulate(ride.journey)
                                    }
                                }
                                panes {
                                    chargingPlan(showTrip: table == nil)
                                        .frame(width: columns?.leading)
                                        .id(CarDashboardDestination.plan)
                                    chargingSettings.frame(width: columns?.trailing)
                                }
                                .padding(.vertical, 16)
                            }
                            .onChange(of: dashboardDestination, initial: true) { _, destination in
                                guard let destination else { return }
                                if destination == .battery { editBatteryOnArrival = true }
                                if destination == .schedule { settingsOpen = true; showSchedule = true }
                                if destination == .plan {
                                    trialTab = 1
                                    compareNow = false
                                    rideSelection = "now"
                                    scenario = RideScenario()
                                    showHouse = false
                                }
                                if destination == .plan, ride != nil {
                                    proxy.scrollTo("car.ride", anchor: .top)
                                } else {
                                    proxy.scrollTo(destination, anchor: .top)
                                }
                                dashboardDestination = nil
                            }
                        }
                        .frame(height: table?.bottom)
                    }
                }
            }
            .onChange(of: carPlan.journey?.recommended.readyBy) { _, _ in
                rideSelection = "now"
                compareNow = false
                scenario = RideScenario()
                showHouse = false
            }
            .emsDemoBanner()
            .navigationTitle("Car")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if carPlan.enabled {
                    ToolbarItem(placement: .topBarLeading) { GoalButton(subject: .car) }
                }
                if carPlan.installationCheck != nil {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button { installationOpen = true } label: {
                            Label(goalText("Installatiecheck", "Installation check"), systemImage: "checklist")
                        }
                        .accessibilityIdentifier("car.installation")
                    }
                }
            }
            .fullScreenCover(isPresented: $installationOpen) { InstallationCheckView() }
            .sheet(isPresented: $editsNextTrip) {
                if let client = dashboardStore.client {
                    CarNextTripEditor(client: client, initialTrip: carPlan.nextTrip,
                                      nextDeadline: carPlan.plan?.deadlines.first,
                                      revision: carPlan.tripRevision)
                        .environment(\.timeZone, carPlan.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current)
                }
            }
            .refreshable {
                if store.client != nil { await store.refresh() }
            }
        }
    }

    @MainActor private func simulate(_ journey: CarJourney) async {
        let key = scenario.key(journey, dashboardStore.connectionRevision)
        guard scenario.active, journey.simulation == true else { return }
        scenario.forecast = nil
        scenario.failed = false
        guard let client = dashboardStore.client, !dashboardStore.demoSessionActive else {
            scenario.failed = true
            return
        }
        try? await Task.sleep(for: .milliseconds(200))
        guard !Task.isCancelled else { return }
        let result = try? await client.previewCharging(sun: scenario.sun, away: scenario.away, earlier: scenario.earlier)
        guard !Task.isCancelled, let current = carPlan.journey,
              key == scenario.key(current, dashboardStore.connectionRevision) else { return }
        if let result, result.version == current.version {
            scenario.forecast = result
        } else {
            scenario.failed = true
        }
    }

    private var needsReading: Bool {
        carPlan.enabled && carPlan.pausedForAway != true && carPlan.departureState == .waiting
    }

    private var batteryPanel: some View {
        CarPanel(
            carPlan: carPlan, theme: theme,
            showBatteryEditorOnArrival: $editBatteryOnArrival
        )
            .accessibilityIdentifier("car.tab.content")
            .id(CarDashboardDestination.battery)
    }

    private func chargingPlan(showTrip: Bool) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            if needsReading { batteryPanel }
            if ride == nil, let comparison = carPlan.parallel {
                CarComparisonPanel(data: comparison, car: carPlan, stale: dashboardStore.isStale, sharedHistory: $history)
                    .padding(16).residentPanel(theme)
            }
            if let costs = carPlan.chargingCosts {
                ChargingCostsView(report: costs, declared: carPlan.parallel?.declared == true,
                                  stale: dashboardStore.isStale,
                                  zone: carPlan.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current)
                    .padding(16).residentPanel(theme)
                    .tint(themeColor(theme.accent))
            }
            if let reading = carPlan.charger {
                ChargerMeterCard(reading: reading, stale: dashboardStore.isStale,
                                 needsLevel: carPlan.tibberVehicle == nil && carPlan.enabled && (carPlan.needsAnchor == true || carPlan.soc?.stale == true),
                                 theme: theme)
            }
            if carPlan.enabled {
                if showTrip, ride == nil, hasTrip, let plan = carPlan.plan {
                    TripOverview(car: carPlan, plan: plan, theme: theme)
                } else if ride != nil, let plan = carPlan.plan {
                    DisclosureGroup("Weekly schedule without household use") {
                        TripOverview(car: carPlan, plan: plan, theme: theme)
                    }
                }
                if !needsReading { batteryPanel }
                if ride == nil, carPlan.nextTripSupported == true, carPlan.soc?.stale == false,
                   dashboardStore.client != nil, dashboardStore.client?.restrictedAway != true {
                    Button(carPlan.nextTrip == nil ? "Set a one-time departure" : "Change the one-time departure") {
                        editsNextTrip = true
                    }
                    .buttonStyle(.bordered)
                }
            } else {
                CarChargingOffCard(theme: theme)
            }
        }
        .padding(.horizontal, 16)
    }

    @ViewBuilder
    private var saveStatus: some View {
        switch store.saveState {
        case .saved:
            Label("Saved", systemImage: "checkmark.circle.fill")
                .font(.caption.weight(.semibold))
                .foregroundStyle(themeColor(theme.accent))
        case .error:
            Label(store.saveError ?? "Couldn't save — try again.", systemImage: "exclamationmark.triangle")
                .font(.caption.weight(.semibold))
                .foregroundStyle(themeColor(theme.error))
                .fixedSize(horizontal: false, vertical: true)
        case .saving:
            Label("Saving…", systemImage: "arrow.triangle.2.circlepath")
                .font(.caption.weight(.semibold))
                .foregroundStyle(themeColor(theme.muted))
        case .idle:
            EmptyView()
        }
    }

    @ViewBuilder private var draftControls: some View {
        if store.hasDraft {
            Text(goalText("Nog niet opgeslagen", "Unsaved changes")).font(.subheadline.bold())
            HStack {
                Button(goalText("Annuleren", "Cancel")) { store.discardDraft() }
                Button("Save") { Task { await store.saveDraft() } }
                    .buttonStyle(.borderedProminent)
                    .disabled(carPlan.canOperate == false || !store.loaded || store.errorMessage != nil)
            }.disabled(store.saveState == .saving)
        }
        saveStatus
    }

    private var chargingSettings: some View {
        VStack(alignment: .leading, spacing: 16) {
            if carPlan.canOperate == false {
                Label(goalText("Alleen lezen · Vraag de beheerder om toegang", "Read only · Ask your administrator for access"), systemImage: "eye")
            }
            if dashboardStore.client?.restrictedAway == true {
                Label(LocalizedStringKey(RemoteAccessFailure.notAvailableAway.messageKey),
                      systemImage: "lock")
                    .font(.footnote)
                    .id(CarDashboardDestination.schedule)
            } else {
                DisclosureGroup(goalText("Thuisaccu en weekschema", "Home battery and schedule"), isExpanded: $settingsOpen) {
                    if carPlan.canOperate != false && !showSchedule {
                        Text(goalText("De schakelaar werkt direct. Kies Opslaan voor de overige wijzigingen.",
                                      "The switch takes effect immediately. Save to apply other changes.")).font(.footnote)
                    }
                    ResidentPicker(title: String(localized: "Charging settings"), selection: $showSchedule,
                                   options: [false, true], theme: theme) { schedule in
                        schedule ? String(localized: "Schedule") : String(localized: "Home battery")
                    }
                    .accessibilityIdentifier("car.settings")
                    Group {
                        if showSchedule {
                            CarScheduleCard(store: store, theme: theme)
                        } else {
                            CarModeCard(store: store, houseLoadW: houseLoadW, theme: theme)
                        }
                    }
                    .disabled(carPlan.canOperate == false || store.saveState == .saving || !store.loaded)
                }
                .id(CarDashboardDestination.schedule)
                draftControls
            }
            CarSessionsCard(
                zone: carPlan.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current,
                sessions: store.sessions,
                isLoading: store.isLoading && !store.loaded,
                theme: theme
            )
        }
        .padding(.horizontal, 16)
    }

    private var background: some View {
        LinearGradient(
            colors: [
                themeColor(theme.background),
                themeColor(theme.secondaryPanel).opacity(colorScheme == .dark ? 0.72 : 0.55),
                themeColor(theme.background)
            ],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
        .ignoresSafeArea()
    }
}

private struct ChargerMeterCard: View {
    let reading: ChargerReading
    let stale: Bool
    let needsLevel: Bool
    let theme: EMSTheme
    @Environment(\.dynamicTypeSize) private var size

    private func title(live: Bool) -> String {
        if reading.state == "fault" { return goalText("Controleer de laadpaal", "Check the charger") }
        guard live else { return goalText("Geen actuele meting", "No current reading") }
        switch reading.state {
        case "charging": return goalText("De auto laadt op", "The car is charging")
        case "unplugged": return goalText("Geen auto aangesloten", "Car unplugged")
        default: return reading.limitMa == 0
            ? goalText("Aangesloten · laden begrensd", "Connected · charging limited")
            : goalText("Aangesloten · laadt niet", "Connected · not charging")
        }
    }

    private func quantity(_ value: Int, _ unit: String) -> String {
        (Double(value) / 1000).formatted(.number.precision(.fractionLength(0...2))) + " " + unit
    }

    private func metric(_ name: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(name).foregroundStyle(.secondary).font(.caption)
            Text(value).font(.headline).monospacedDigit()
        }.accessibilityElement(children: .combine)
    }

    var body: some View {
        TimelineView(.periodic(from: .now, by: 10)) { context in
            let live = !stale && reading.fresh(at: context.date)
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label(reading.label ?? "Peblar Business", systemImage: "bolt.car.fill")
                    if let stamp = reading.measurementDate, stamp <= context.date {
                        Text(stamp, style: .relative)
                            .accessibilityLabel(goalText("Ouderdom meting", "Reading age"))
                            .accessibilityValue(Text(stamp, style: .relative))
                    }
                }
                .font(.subheadline)
                .foregroundStyle(.secondary)
                Text(title(live: live)).font(.title3.bold())
                if live {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: size.isAccessibilitySize ? 175 : 100),
                                                alignment: .leading)], alignment: .leading, spacing: 10) {
                        if let power = reading.powerW {
                            metric(goalText("Nu", "Now"), quantity(power, "kW"))
                        }
                        if let session = reading.sessionWh {
                            metric(goalText("Deze sessie", "This session"), quantity(session, "kWh"))
                        }
                        if let limit = reading.capacityW {
                            metric(goalText("Bovengrens", "Upper limit"), "≈ " + quantity(limit, "kW"))
                        }
                    }
                    if let phases = reading.currentsMa, phases.count == 3, reading.warning != true {
                        Text(goalText("Laadstroom per fase", "Charging current per phase"))
                            .font(.subheadline)
                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 18) { phaseValues(phases) }.fixedSize()
                            VStack(alignment: .leading) { phaseValues(phases) }
                        }.monospacedDigit()
                    }
                    if reading.homeLimit == "confirmed" || reading.homeLimit == "detected" {
                        Text(goalText("Je laadpaal laat nu ruimte voor het stroomverbruik in huis.",
                                      "Your charger is leaving power available for your home."))
                            .font(.subheadline)
                    }
                    if reading.warning == true {
                        Text(goalText("De laadpaal meldt een waarschuwing.", "The charger reports a warning."))
                    }
                }
                if needsLevel {
                    Text(goalText("Vul hieronder de accustand van de auto in voor een actueel advies.",
                                  "Update the car battery level below for current advice."))
                        .font(.subheadline)
                }
                DisclosureGroup(goalText("Meting en eerdere sessies", "Meter and recent sessions")) {
                    if live && reading.homeLimit == "detected" {
                        Text(goalText("Load balancing is nog niet opgegeven bij Energiemeters.",
                                      "Load balancing has not been specified under Energy meters."))
                    }
                    details(live: live)
                }
                .tint(themeColor(theme.accent))
                .accessibilityIdentifier("car.charger.details")
            }
            .dashboardCard(theme)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("car.charger")
        }
    }

    private func phaseValues(_ values: [Int]) -> some View {
        ForEach(values.indices, id: \.self) { i in
            Text("L" + String(i+1) + " · " + quantity(values[i], "A"))
        }
    }

    private func details(live: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(goalText("EMS leest alleen mee. HomeWizard telt het autoverbruik in huis. De laadpaal meet geleverde energie, geen accupercentage.",
                          "EMS only monitors. HomeWizard counts car usage at home. The charger measures energy delivered, not battery percentage."))
            if live, let limit = reading.limitMa {
                Text(quantity(limit, "A") + goalText(" per fase. De bovengrens is een schatting bij 230 V. De auto kan minder afnemen.",
                                                       " per phase. The upper limit assumes 230 V. The car may draw less."))
            }
            ForEach(reading.recent, id: \.end) { session in
                Divider()
                if let end = ISOTimestamp.parse(session.end) {
                    Text(end.formatted(date: .abbreviated, time: .shortened)).bold()
                }
                if session.partial == true {
                    Text(goalText("Laatste meting · sessie onvolledig", "Last reading · partial session"))
                }
                LabeledContent(goalText("Laadpaal", "Charger"),
                               value: session.measuredWh.map { quantity($0, "kWh") } ?? "—")
                LabeledContent("HomeWizard", value: session.homewizardWh.map { quantity($0, "kWh") } ?? "—")
            }
        }
        .font(.subheadline)
        .padding(.top, 8)
    }
}

// Shown as the hero when the EV feature is off.
private struct CarChargingOffCard: View {
    let theme: EMSTheme
    @State private var showSettings = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(goalText("Laadadvies staat uit", "Charging advice is off"), systemImage: "bolt.car.fill")
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))
            Text(goalText("Met laadadvies zie je wanneer je het beste kunt laden. Dit verandert niets aan de aansturing.",
                          "Charging advice shows you when to charge. It does not change who controls charging."))
                .font(.footnote)
                .foregroundStyle(themeColor(theme.muted))
                .fixedSize(horizontal: false, vertical: true)
            Button(goalText("Laadadvies instellen", "Set up charging advice")) { showSettings = true }
                .buttonStyle(.bordered)
                .frame(minHeight: 44)
                .accessibilityIdentifier("car.advice.settings")
                .sheet(isPresented: $showSettings) { SettingsView(initialPage: .car) }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .carCardBackground(theme)
    }
}

// MARK: - (b) "While the car charges" battery modes

private struct CarModeCard: View {
    let store: CarStore
    let houseLoadW: Double?
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("While the car charges")
                    .font(.headline)
                    .foregroundStyle(themeColor(theme.text))
                Spacer(minLength: 8)
                Toggle("", isOn: Binding(
                    get: { store.mode.holdEnabled },
                    set: { next in Task { await store.setHoldEnabled(next) } }
                ))
                .labelsHidden()
                .tint(themeColor(theme.accent))
                .disabled(store.draftMode != store.mode)
                .accessibilityLabel("Special battery behaviour while the car charges")
            }

            if store.mode.holdEnabled {
                Label(LocalizedStringKey(store.draftMode.mode.title), systemImage: "checkmark.circle")
                    .font(.subheadline.bold()).foregroundStyle(themeColor(theme.accent))
            }
            Text(store.mode.holdEnabled
                ? goalText("Je keuze geldt na opslaan.", "Your selection takes effect on save.")
                : goalText("Je thuisaccu volgt het gewone plan. Aanzetten activeert direct de opgeslagen modus.", "Your home battery follows its regular plan. Switching on immediately activates the saved mode."))
                .font(.footnote)
                .foregroundStyle(themeColor(theme.muted))
                .fixedSize(horizontal: false, vertical: true)

            VStack(spacing: 8) {
                ForEach(CarChargingMode.allCases, id: \.self) { mode in
                    CarModeRow(
                        mode: mode,
                        selected: store.draftMode.mode == mode,
                        detail: detail(for: mode),
                        theme: theme
                    ) {
                        store.editMode(mode)
                    }

                    if store.draftMode.mode == mode, mode == .staticDischarge {
                        wattsStepper
                    }
                }
            }
            .disabled(!store.mode.holdEnabled)
            .opacity(store.mode.holdEnabled ? 1 : 0.5)

        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .carCardBackground(theme)
    }

    private var wattsStepper: some View {
        VStack(alignment: .leading, spacing: 4) {
            Stepper(
                value: Binding(
                    get: { store.draftMode.dischargeW },
                    set: { next in store.editMode(.staticDischarge, watts: next) }
                ),
                in: CarModeSettings.minW ... CarModeSettings.maxW,
                step: CarModeSettings.stepW
            ) {
                HStack {
                    Text("Discharge power")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(themeColor(theme.text))
                    Spacer(minLength: 8)
                    Text("\(store.draftMode.dischargeW) W")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(themeColor(theme.accent))
                }
            }
            if let houseLoadW, Double(store.draftMode.dischargeW) > houseLoadW {
                Text(goalText("Meer dan je huis nu verbruikt. Een deel kan naar de auto gaan.", "Above current home use. Some battery power may go to the car."))
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.warningText))
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }



    private func detail(for mode: CarChargingMode) -> String {
        if mode == .matchHomeLoad, let houseLoadW {
            return String(localized: "The battery covers about \(Int(houseLoadW.rounded())) W of home use. Solar and grid power the car.")
        }
        return NSLocalizedString(mode.detail(houseLoadW: nil), comment: "Car charging battery behaviour")
    }
}

private struct CarModeRow: View {
    let mode: CarChargingMode
    let selected: Bool
    let detail: String
    let theme: EMSTheme
    let onSelect: () -> Void

    var body: some View {
        Button(action: onSelect) {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(.body)
                    .foregroundStyle(themeColor(selected ? theme.accent : theme.muted))
                VStack(alignment: .leading, spacing: 3) {
                    Text(LocalizedStringKey(mode.title))
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(themeColor(theme.text))
                    Text(detail)
                        .font(.caption)
                        .foregroundStyle(themeColor(theme.muted))
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(themeColor(selected ? theme.accent : theme.secondaryPanel).opacity(selected ? 0.16 : 1))
            .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .stroke(themeColor(selected ? theme.accent : theme.line), lineWidth: selected ? 1.5 : 1)
            }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
        .accessibilityLabel(Text(LocalizedStringKey(mode.title)))
    }
}

// MARK: - (c) Weekly schedule

private struct CarScheduleCard: View {
    let store: CarStore
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text("Weekly minimum charge")
                    .font(.headline)
                    .foregroundStyle(themeColor(theme.text))
                Text(subtitle)
                    .font(.footnote)
                    .foregroundStyle(themeColor(theme.muted))
                    .fixedSize(horizontal: false, vertical: true)
            }

            VStack(spacing: 8) {
                ForEach(CarSchedule.dayOrder, id: \.self) { day in
                    CarScheduleRow(store: store, day: day, theme: theme)
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .carCardBackground(theme)
    }

    private var subtitle: String {
        let count = store.draftSchedule.enabledDayCount
        if count == 0 {
            return String(localized: "Enable a day and set the minimum charge at departure.")
        }
        return String(localized: "Minimum charge at departure · active days: \(count)")
    }
}

private struct CarScheduleRow: View {
    let store: CarStore
    let day: String
    let theme: EMSTheme

    private var value: CarScheduleDay { store.draftSchedule[day] }

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                Text(LocalizedStringKey(CarSchedule.dayLabel[day] ?? day.capitalized))
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(themeColor(value.enabled ? theme.text : theme.muted))
                Spacer(minLength: 8)
                Toggle("", isOn: Binding(
                    get: { value.enabled },
                    set: { next in store.editDay(day) { $0.enabled = next } }
                ))
                .labelsHidden()
                .tint(themeColor(theme.accent))
                .accessibilityLabel(Text(LocalizedStringKey(CarSchedule.dayLabel[day] ?? day)))
            }

            if value.enabled {
                Stepper(
                    value: Binding(
                        get: { value.minPct },
                        set: { next in store.editDay(day) { $0.minPct = next } }
                    ),
                    in: 0 ... 100,
                    step: 5
                ) {
                    HStack {
                        Text("Minimum charge")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(themeColor(theme.muted))
                        Spacer(minLength: 8)
                        Text("\(value.minPct)%")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(themeColor(theme.accent))
                    }
                }

                DatePicker(
                    selection: Binding(
                        get: { CarScheduleTime.toDate(value.readyBy) },
                        set: { next in
                            let hhmm = CarScheduleTime.toString(next)
                            store.editDay(day) { $0.readyBy = hhmm }
                        }
                    ),
                    displayedComponents: .hourAndMinute
                ) {
                    Text("Ready by")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(themeColor(theme.muted))
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }
}

// Convert between the "HH:MM" schedule string and the Date a compact time picker needs.
private enum CarScheduleTime {
    static func toDate(_ hhmm: String) -> Date {
        let parts = hhmm.split(separator: ":")
        var comps = DateComponents()
        comps.hour = parts.first.flatMap { Int($0) } ?? 7
        comps.minute = parts.count > 1 ? (Int(parts[1]) ?? 30) : 30
        return Calendar.current.date(from: comps) ?? Date()
    }

    static func toString(_ date: Date) -> String {
        let c = Calendar.current.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", c.hour ?? 7, c.minute ?? 30)
    }
}

// MARK: - (d) Detected sessions

private struct CarSessionsCard: View {
    let zone: TimeZone
    let sessions: [CarSession]
    let isLoading: Bool
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text("Recent charging")
                    .font(.headline)
                    .foregroundStyle(themeColor(theme.text))
                Text("Charging sessions detected from your meter history.")
                    .font(.footnote)
                    .foregroundStyle(themeColor(theme.muted))
                    .fixedSize(horizontal: false, vertical: true)
            }

            if isLoading {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Reading charging history…")
                        .font(.footnote)
                        .foregroundStyle(themeColor(theme.muted))
                }
            } else if sessions.isEmpty {
                Text("No charging sessions detected recently.")
                    .font(.footnote)
                    .foregroundStyle(themeColor(theme.muted))
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                VStack(spacing: 8) {
                    ForEach(sessions) { session in
                        CarSessionRow(zone: zone, session: session, theme: theme)
                    }
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .carCardBackground(theme)
    }
}

private struct CarSessionRow: View {
    let zone: TimeZone
    let session: CarSession
    let theme: EMSTheme

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(range)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(themeColor(theme.text))
            Spacer(minLength: 8)
            Text(stats)
                .font(.caption.weight(.semibold))
                .foregroundStyle(themeColor(theme.muted))
                .multilineTextAlignment(.trailing)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(range). \(stats).")
    }

    private var range: String {
        guard let start = ISOTimestamp.parse(session.start) else { return goalText("Laadsessie", "Charging session") }
        var calendar = Calendar.current
        calendar.timeZone = zone
        let date = Date.FormatStyle(timeZone: zone).weekday(.abbreviated).day().month(.abbreviated).hour().minute()
        let startLabel = start.formatted(date)
        if let end = ISOTimestamp.parse(session.end), end >= start {
            let style = calendar.isDate(start, inSameDayAs: end) ? Date.FormatStyle(timeZone: zone).hour().minute() : date
            return startLabel + "–" + end.formatted(style)
        }
        return startLabel
    }

    private var stats: String {
        let kwh = session.kwh.formatted(.number.precision(.fractionLength(0 ... 1)))
        let avg = session.avgKw.formatted(.number.precision(.fractionLength(0 ... 1)))
        return kwh + " kWh · " + goalText("gem. ", "avg ") + avg + " kW"
    }
}

// Shared card chrome, matching the dashboard panels.
private extension View {
    func carCardBackground(_ theme: EMSTheme) -> some View {
        residentPanel(theme)
    }
}

struct CarNextTripEditor: View {
    @Environment(DashboardStore.self) private var dashboard
    @Environment(\.dismiss) private var dismiss
    let client: APIClient
    let initialTrip: CarNextTrip?
    let revision: Int?
    @Environment(\.colorScheme) private var colorScheme
    let dateRange: ClosedRange<Date>
    @State private var readyBy: Date
    @State private var target: Int
    @State private var preview: CarPlanSnapshot?
    @State private var isWorking = false
    @State private var message: LocalizedStringKey?
    @State private var didSave = false
    @State private var confirmsRemoval = false

    init(client: APIClient, initialTrip: CarNextTrip?, nextDeadline: CarDeadline?, revision: Int?) {
        self.revision = revision
        self.client = client
        self.initialTrip = initialTrip
        let now = Date()
        let earliest = now.addingTimeInterval(60)
        let latest = now.addingTimeInterval(7 * 24 * 3600 - 60)
        dateRange = earliest...latest
        let input = initialTrip?.readyBy ?? nextDeadline?.readyBy
        let date = input.flatMap(ISOTimestamp.parse) ?? now.addingTimeInterval(12 * 3600)
        _readyBy = State(initialValue: min(latest, max(earliest, date)))
        let target = nextDeadline?.minPct ?? 80
        _target = State(initialValue: initialTrip?.minPct ?? Int(min(100, max(0, target))))
    }

    private var trip: CarNextTrip {
        CarNextTrip(readyBy: readyBy.ISO8601Format(), minPct: target)
    }

    private var projection: CarJourney.Option? {
        guard let option = preview?.journey?.recommended,
              ISOTimestamp.parse(option.readyBy) == ISOTimestamp.parse(trip.readyBy) else { return nil }
        return option
    }

    private var deadline: CarDeadline? {
        let rounded = ISOTimestamp.parse(trip.readyBy)
        return preview?.plan?.deadlines.first { $0.readyBy.flatMap(ISOTimestamp.parse) == rounded }
    }

    var body: some View {
        NavigationStack {
            DuoViewport(supportsColumns: false) { _ in
                Form {
                    Section {
                        ViewThatFits(in: .horizontal) {
                            DatePicker("Departure", selection: $readyBy, in: dateRange)
                                .fixedSize(horizontal: true, vertical: false)
                            VStack(alignment: .leading, spacing: 8) {
                                Text("Departure").font(.headline).accessibilityAddTraits(.isHeader)
                                DatePicker("Date", selection: $readyBy, in: dateRange, displayedComponents: .date)
                                DatePicker("Time", selection: $readyBy, in: dateRange, displayedComponents: .hourAndMinute)
                            }
                        }
                        Stepper("Charge target \(target)%", value: $target, in: 0...100, step: 5)
                        if let soc = dashboard.snapshot?.carPlan.soc, soc.stale == false, let pct = soc.socPct,
                           let capacity = dashboard.snapshot?.carPlan.car?.batteryNetKwh {
                            let need = max(0, Double(target) - pct) * capacity / 100
                            Text("Energy needed before losses: \(need.formatted(.number.precision(.fractionLength(1)))) kWh")
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                        Button("Preview charging plan") { Task { await update(.preview) } }
                    } footer: {
                        Text("This changes the advice for one day. EMS advises when to charge and does not operate the charger.")
                    }
                    .disabled(isWorking || didSave)

                    if let deadline {
                        Section("Expected result") {
                            if let projection {
                                LabeledContent("Projected at departure", value: projection.endPct.formatted() + "%")
                            } else {
                                DepartureEstimate(goal: deadline, theme: colorScheme == .dark ? .dark : .light, showRisk: false)
                            }
                            if deadline.feasible == false {
                                Label("This target is out of reach. Choose a later departure or a lower target.", systemImage: "exclamationmark.triangle")
                            } else if projection?.status == "shortfall" {
                                Label("At the current limit you may miss your target.", systemImage: "exclamationmark.triangle")
                            } else if deadline.alreadyMet == true {
                                Label("The estimated charge already meets the target.", systemImage: "checkmark.circle")
                            } else if (deadline.pendingKwh ?? 0) > 0.05 || preview?.provisionalPrices == true {
                                Label("Price coverage is incomplete. Check the plan again before departure.", systemImage: "clock")
                            } else {
                                Label("The available plan can meet the target.", systemImage: "checkmark.circle")
                                Text("Plug in the car and follow the charging windows in the Car tab.")
                            }
                            if !didSave && deadline.feasible == true {
                                Button("Save this departure") { Task { await update(.save) } }
                                    .disabled(isWorking)
                            }
                        }
                    } else if preview != nil {
                        Section("Expected result") {
                            Label("Charging plan unavailable. Try again later.",
                                  systemImage: "clock")
                        }
                    }
                    if let message { Text(message).accessibilityAddTraits(.isHeader) }
                    if initialTrip != nil && !didSave {
                        Button("Restore weekly schedule", role: .destructive) { confirmsRemoval = true }
                            .disabled(isWorking)
                    }
                }
            }
            .navigationTitle("One-time departure")
            .interactiveDismissDisabled(isWorking)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(didSave ? "Done" : "Cancel") { dismiss() }.disabled(isWorking)
                }
            }
            .confirmationDialog("Restore weekly schedule?", isPresented: $confirmsRemoval) {
                Button("Restore weekly schedule", role: .destructive) { Task { await update(.remove) } }
            }
            .onChange(of: trip) { _, _ in
                preview = nil
                message = nil
            }
        }
    }

    private enum Operation { case preview, save, remove }

    private func update(_ operation: Operation) async {
        isWorking = true
        defer { isWorking = false }
        var requested = trip
        message = nil
        do {
            switch operation {
            case .preview:
                let result = try await client.previewCarNextTrip(requested)
                guard requested == trip else { return }
                preview = result
            case .save:
                requested.revision = preview?.tripRevision ?? revision
                preview = try await client.saveCarNextTrip(requested)
                didSave = true
                message = "Departure saved. Open Car to see the updated advice."
                await dashboard.refresh()
            case .remove:
                _ = try await client.clearCarNextTrip(revision: revision)
                preview = nil
                didSave = true
                message = "Weekly schedule restored."
                await dashboard.refresh()
            }
        } catch APIClientError.httpStatus(409) {
            preview = nil
            message = "Refresh the car’s charge level or choose a later departure or a lower target."
        } catch {
            if let text = (error as? RemoteAccessFailure)?.errorDescription {
                message = LocalizedStringKey(text) // already localized; no catalog entry, shown as-is
            } else {
                message = "Could not update the departure. Try again."
            }
        }
    }
}

func carChargeAge(_ hours: Double, source: String? = nil) -> String {
    if let source { return "\(source) · \((hours * 60).formatted(.number.precision(.fractionLength(0)))) min" }
    if hours < 1 { return String(localized: "anchored just now") }
    if hours < 48 { return String(localized: "anchored \(Int(hours.rounded()))h ago") }
    return String(localized: "anchored \(Int((hours / 24).rounded()))d ago")
}

private struct TripOverview: View {
    let car: CarPlanSnapshot
    let plan: CarPlanBody
    let theme: EMSTheme
    @Environment(DashboardStore.self) private var dashboard
    private var zone: TimeZone { car.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let goal = plan.deadlines.first {
                let date = goal.readyBy.flatMap(ISOTimestamp.parse)
                Label("Next departure", systemImage: "car.fill")
                    .font(.subheadline.bold()).foregroundStyle(themeColor(theme.accent))
                if let date {
                    Text(date.formatted(Date.FormatStyle(timeZone: zone).weekday(.wide).hour().minute()))
                        .font(.title.bold()).monospacedDigit()
                }
                if dashboard.isStale {
                    Label("Waiting for fresh data.", systemImage: "clock")
                } else if car.soc?.stale == true {
                    Label("Update the battery level first.", systemImage: "clock.badge.exclamationmark")
                } else {
                    if let soc = car.soc?.socPct {
                        HStack(alignment: .firstTextBaseline) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Current charge")
                                if let hours = car.soc?.ageHours {
                                    Text(carChargeAge(hours, source: car.soc?.isEstimate == true ? nil : car.soc?.sourceLabel))
                                        .font(.footnote).foregroundStyle(themeColor(theme.muted))
                                }
                            }
                            Spacer()
                            Text(soc.formatted() + "%").bold().monospacedDigit()
                        }
                        .font(.subheadline)
                        .accessibilityElement(children: .combine)
                        ProgressView(value: min(100, max(0, soc)), total: 100)
                            .tint(themeColor(theme.accent))
                            .accessibilityHidden(true)
                    }
                    if car.provisionalPrices == true {
                        Label("Provisional charging advice", systemImage: "clock").font(.footnote)
                    }
                    if goal.alreadyMet == true {
                        Label("Already charged enough for this.", systemImage: "checkmark.circle")
                    } else if let date, let interval = plan.nextWindow(at: origin, before: date) {
                        let time = Date.FormatStyle(timeZone: zone).hour().minute()
                        let sameDay = homeCalendar.isDate(interval.start, inSameDayAs: interval.end)
                        let from = interval.start.formatted(time.weekday(.abbreviated))
                        let to = interval.end.formatted(sameDay ? time : time.weekday(.abbreviated))
                        Label("Charge \(from)–\(to)", systemImage: "bolt.fill")
                            .font(.headline).foregroundStyle(themeColor(theme.accent))
                            .accessibilityElement(children: .combine)
                            .accessibilityIdentifier("car.nextWindow")
                    }
                    DepartureEstimate(goal: goal, theme: theme)
                        .font(.subheadline)
                }
            }
            Text("Local time at home. EMS advises and does not start the charger.")
                .font(.footnote).foregroundStyle(themeColor(theme.muted))
            if !dashboard.isStale, !plan.windows.isEmpty, car.soc?.stale != true {
                DisclosureGroup {
                    horizonChart.padding(.top, 8)
                } label: {
                    Text("Charging advice · 48 hours").frame(minHeight: 44)
                }
                .font(.subheadline.weight(.medium))
            }
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .residentPanel(theme, prominent: true)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("car.trip")
    }

    private var homeCalendar: Calendar {
        var calendar = Calendar.current
        calendar.timeZone = zone
        return calendar
    }

    private var origin: Date {
        dashboard.demoSessionActive ? (dashboard.snapshot?.generatedAt ?? Date()) : Date()
    }

    private var horizonChart: some View {
        VStack(spacing: 6) {
            let origin = self.origin
            let horizon = origin.addingTimeInterval(48 * 3600)
            Canvas { context, size in
                for i in 0...8 {
                    let x = size.width * Double(i) / 8
                    context.fill(Path(CGRect(x: x, y: 0, width: 1, height: size.height)),
                                 with: .color(themeColor(theme.muted).opacity(0.45)))
                }
                for window in plan.windows {
                    guard let left = window.start.flatMap(ISOTimestamp.parse),
                          let right = window.end.flatMap(ISOTimestamp.parse),
                          left < horizon, right > origin else { continue }
                    let x = max(left, origin).timeIntervalSince(origin) / (48 * 3600)
                    let end = min(right, horizon).timeIntervalSince(origin) / (48 * 3600)
                    let rect = CGRect(x: x * size.width, y: 2, width: max(1, (end - x) * size.width),
                                      height: size.height - 4)
                    context.fill(Path(rect), with: .color(themeColor(theme.accent)))
                }
            }
            .frame(height: 32)
            .accessibilityHidden(true)
            HStack {
                Text(origin, style: .time)
                Spacer()
                Text("+24 h")
                Spacer()
                Text("+48 h")
            }.font(.caption).environment(\.timeZone, zone)
        }
    }
}

private struct DepartureEstimate: View {
    @Environment(\.dynamicTypeSize) private var typeSize

    @ViewBuilder private func estimate(_ title: LocalizedStringKey, _ value: String) -> some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading) {
                Text(title).font(.subheadline)
                Text(value).bold()
            }
            .accessibilityElement(children: .combine)
        } else {
            LabeledContent(title, value: value)
        }
    }

    let goal: CarDeadline
    let theme: EMSTheme
    var showRisk = true
    var body: some View {
        if let pct = goal.expectedPct {
            estimate(goal.minPct == pct ? "Target and projection" : "Projected at departure", pct.formatted() + "%")
        }
        if let target = goal.minPct, goal.expectedPct != target {
            estimate("Target", target.formatted() + "%")
        }
        if showRisk && (goal.feasible == false || (goal.shortfallKwh ?? 0) > 0.05) {
            Label("This target is out of reach. Choose a later departure or a lower target.", systemImage: "exclamationmark.triangle")
                .foregroundStyle(themeColor(theme.warningText))
        } else if showRisk, let pending = goal.pendingKwh, pending > 0 {
            Label("Not fully scheduled · \(pending.formatted(.number.precision(.fractionLength(0...2)))) kWh pending",
                  systemImage: "hourglass")
                .foregroundStyle(themeColor(theme.warningText))
        }
        if let cost = goal.costEur {
            estimate("Planned costs until departure", cost.formatted(.currency(code: "EUR")))
        }
        if let share = goal.solarOverlapPct {
            Text("\(share)% of charging intervals overlap expected surplus solar.").font(.footnote)
        }
    }
}

// Keep interaction state above DuoViewport so a fold or rotation preserves the preview.
private struct RideScenario {
    var sun = 100
    var earlier = 0
    var away: [String] = []
    var forecast: CarJourney.Forecast?
    var failed = false
    var active: Bool { earlier != 0 || sun != 100 || !away.isEmpty }
    func key(_ journey: CarJourney, _ revision: Int) -> String {
        [String(revision), journey.version ?? "", String(sun), String(earlier), away.joined(separator: ",")].joined(separator: "/")
    }
}

private struct RideCard: View {
    let journey: CarJourney
    let car: CarPlanSnapshot
    let soc: Double
    let theme: EMSTheme
    let editable: Bool
    @Binding var scenario: RideScenario
    @Binding var trialTab: Int
    @Binding var showHouse: Bool
    @Binding var selection: String
    @Binding var compare: Bool
    @Binding var edit: Bool
    @Binding var history: RideHistory

    private var option: CarJourney.Option {
        if compare { return journey.immediate }
        if scenario.active, let sample = scenario.forecast, sample.version == journey.version {
            return sample.option
        }
        return journey.recommended
    }
    private var focus: CarJourney.Window? {
        selected ?? (selection == "departure" ? option.windows.last : option.windows.first)
    }
    private var selected: CarJourney.Window? { option.windows.first { $0.start == selection } }
    private var preview: Bool { selected != nil || selection == "departure" }
    private var level: Double { selected?.endPct ?? (preview ? option.endPct : soc) }
    private var zone: TimeZone { car.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current }

    private func time(_ stamp: String) -> String {
        guard let date = ISOTimestamp.parse(stamp) else { return "—" }
        return date.formatted(Date.FormatStyle(timeZone: zone).weekday(.abbreviated).hour().minute())
    }

    private func pct(_ value: Double) -> String { "\(Int(value.rounded(.down)))%" }
    private func money(_ value: Double?) -> String { value?.formatted(.currency(code: "EUR")) ?? "—" }

    private var title: String {
        if !scenario.active, !compare, let headline = car.departureHeadline { return headline }
        if option.status == "shortfall" {
            return pct(option.endPct) + goalText(" bij vertrek in plaats van ", " at departure instead of ") + pct(option.targetPct)
        }
        switch option.status {
        case "met": return car.soc?.isEstimate != false ? goalText("Geschatte accustand", "Estimated battery level") : String(localized: "Ready to leave")
        case "incomplete": return String(localized: "Your plan is incomplete")
        default:
            if let finish = option.finishAt {
                return pct(option.targetPct) + goalText(" · verwacht ", " · expected ") + time(finish)
            }
            return String(localized: "Your charging plan")
        }
    }

    private var subtitle: String {
        if journey.limited == true && option.status == "shortfall" {
            return goalText("Het laadvermogen is nu beperkt.", "Charging power is currently limited.")
        }
        switch option.status {
        case "met":
            if car.soc?.isEstimate != false {
                return goalText("Controleer de stand in de auto. Ritten sinds de invoer zijn onbekend.",
                                "Check the car’s battery level. Trips since entry are unknown.")
            }
            return String(localized: "No charging needed.")
        case "shortfall": return String(localized: "Set a lower target or leave later.")
        default: return String(localized: "Some information is missing.")
        }
    }

    private var explanation: String {
        if !scenario.active, option.status == "planned", journey.immediate.status == "planned",
           journey.pricesComplete == true, let now = journey.immediate.costEur,
           let later = option.costEur, now - later >= 0.01 {
            return goalText("Met deze laadmomenten kost de netstroom naar schatting ", "At these times, grid power costs an estimated ")
                + money(now - later)
                + goalText(" minder dan bij direct laden. Gemiste terugleververgoeding telt hierin niet mee.",
                           " less than charging immediately. This excludes forgone export earnings.")
        }
        if option.windows.first?.source == "solar" {
            return goalText("Bij de eerste laadstap is er na verbruik van huis en thuisaccu nog genoeg zon voor de auto.",
                            "At the first charge, there is enough solar left for the car after home and battery demand.")
        }
        return String(localized: "We reserve power for your home and battery first, then compare charging costs with export earnings.")
    }

    private func source(_ w: CarJourney.Window) -> String {
        if w.source == "solar" { return String(localized: "Solar charging") }
        if w.source == "mixed" { return String(localized: "Solar and grid") }
        if (w.costEur ?? 0) < 0 { return String(localized: "Negative price") }
        return String(localized: "Grid charging")
    }

    private var state: String? {
        guard let r = car.charger, r.fresh(at: Date()), r.warning != true else { return nil }
        return r.state
    }

    private var connection: String {
        switch state {
        case "charging": return String(localized: "Charging")
        case "connected": return String(localized: "Connected")
        case "unplugged": return String(localized: "Unplugged")
        default: return String(localized: "Plug status unknown")
        }
    }

    private var guidance: String {
        if scenario.active {
            if scenario.failed { return goalText("Voorbeeld niet beschikbaar. Je ziet het basisplan.", "Preview unavailable. Showing the base plan.") }
            if scenario.forecast?.version != journey.version {
                return goalText("Voorbeeld berekenen… Je ziet nog het basisplan.", "Calculating… Still showing the base plan.")
            }
            return goalText("Rekenvoorbeeld. Je vertrek en de laadregeling blijven gelijk.", "What-if only. Departure and charging controls are unchanged.")
        }
        if compare { return goalText("Zo vroeg mogelijk laden. Dit is alleen een voorbeeld.", "Earliest possible charge. Preview only.") }
        let tibber = car.parallel?.declared == true
        let reminder = tibber ? goalText(" Controleer je vertrekdoel in Tibber.", " Check your departure target in Tibber.") : ""
        if car.departureState == .check {
            return goalText("De laadpaal bevestigt de aansluiting niet. Het plan geldt alleen als je auto is aangesloten.",
                            "No confirmed connection from your charger. This estimate assumes your car is plugged in.") + reminder
        }
        if car.departureState == .plug {
            if let first = option.windows.first {
                return String(localized: "Plug in before") + " " + time(first.start) + "." + reminder
            }
            return goalText("De kabel is los. Na aansluiten werkt EMS de schatting bij.",
                            "Your car is unplugged. EMS will update the estimate when you plug in.") + reminder
        }
        if tibber {
            return option.status == "met"
                ? String(localized: "No charging needed.")
                : goalText("Controleer je vertrekdoel in Tibber. De tijden hieronder zijn een schatting van EMS.",
                           "Check your departure goal in Tibber. The times below are EMS estimates.")
        }
        if journey.limited == true { return String(localized: "The charger is limiting power. We use that lower limit.") }
        return String(localized: "Advice only. You control the charger.")
    }

    var body: some View {
        VStack(spacing: 12) { hero; timeline }
    }

    @ViewBuilder var hero: some View {
        if let data = car.parallel, data.declared, trialTab != 1 {
            reviewHeader(data)
        } else {
            tripHeader
        }
    }

    private func reviewHeader(_ data: CarComparison) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if trialTab == 2 {
                Label(goalText("Meetgegevens en koppelingen", "Readings and connections"), systemImage: "sensor")
                    .font(.title2.bold())
                Text(goalText("Tibber ingesteld voor slim laden. EMS rekent mee.", "Tibber selected for Smart Charging. EMS simulates."))
            } else if data.declared, let profile = data.profile, history.session(data) == nil {
                SmartChargingHero(data: data, profile: profile)
            } else {
                Label(goalText("Terugblik", "History"), systemImage: "clock.arrow.circlepath").font(.headline)
                if let row = history.session(data) {
                    if let departure = ISOTimestamp.parse(row.departure) {
                        let stamp = departure.formatted(Date.FormatStyle(timeZone: zone).day().month(.abbreviated).hour().minute())
                        Text(stamp + goalText(" · doel ", " · target ") + pct(row.target)).font(.title2.bold())
                    }
                    if let status = row.departureStatus {
                        Text(departureLabel(status))
                        if let at = row.levelAt, let level = row.levelPct {
                            Text(pct(level) + " · " + time(at)).font(.footnote)
                        }
                        if let first = row.reached, let at = ISOTimestamp.parse(first), at <= Date(),
                           let deadline = ISOTimestamp.parse(row.departure) {
                            Text(firstConfirmationLabel(late: at > deadline) + " · " + time(first)).font(.footnote)
                        }
                    } else if let stamp = row.reached, let reached = ISOTimestamp.parse(stamp),
                       let deadline = ISOTimestamp.parse(row.departure) {
                        Text((reached <= deadline ? goalText("Doel op tijd bevestigd", "Target confirmed in time")
                              : goalText("Pas na vertrek bevestigd", "First confirmed after departure")) + " · " + time(stamp))
                    } else {
                        Text(goalText("Vertrekdoel niet bevestigd", "Departure target unconfirmed"))
                    }
                } else {
                    let rows = data.history(days: history.period)
                    Text(goalText("Vergelijkbare ritten", "Comparable trips")).font(.title2.bold())
                    let count = rows.filter { $0.comparable && (data.profile == nil || $0.matched == true) }.count
                    Text(String(count) + " / " + String(rows.count))
                        .font(.title.bold().monospacedDigit())
                }
                if let row = history.session(data), let stamp = ISOTimestamp.parse(row.departure) {
                    let hour = Calendar(identifier: .gregorian).dateComponents(in: zone, from: stamp).hour ?? 12
                    RideScene(night: hour < 7 || hour >= 19, connected: false, running: false)
                        .frame(maxHeight: 145)
                }
                Text(goalText("De vergelijking is een simulatie voor huis en auto.", "This comparison simulates home and car costs."))
                    .font(.subheadline)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16).residentPanel(theme, prominent: true)
    }

    @ViewBuilder private var departurePreview: some View {
        if scenario.active {
            Text(goalText("Oorspronkelijk vertrek · ", "Original departure · ") + time(journey.recommended.readyBy))
                .font(.subheadline)
            if car.parallel?.declared == true {
                Text(goalText("Je echte vertrek wijzig je in Tibber.", "Change your actual departure in Tibber.")).font(.footnote)
            }
            Button(goalText("Terug naar mijn plan", "Back to my plan")) {
                scenario = RideScenario()
                selection = "now"
            }.frame(minHeight: 44).accessibilityIdentifier("car.preview.reset")
        } else if journey.simulation == true, journey.earlierSupported == true,
                  !compare, journey.recommended.status != "met", journey.recommended.status != "shortfall",
                  let departure = ISOTimestamp.parse(journey.recommended.readyBy),
                  departure.timeIntervalSinceNow > 3600 {
            Button(goalText("Bekijk een uur eerder vertrek", "Preview leaving an hour earlier")) {
                guard departure.timeIntervalSinceNow > 3600 else { return }
                selection = "now"
                scenario = RideScenario(earlier: 60)
            }.frame(minHeight: 44).accessibilityIdentifier("car.preview.earlier")
        }
    }

    private var tripHeader: some View {
        VStack(alignment: .leading, spacing: 10) {
            let model = [car.car?.brand, car.car?.model].compactMap { $0 }.joined(separator: " ")
            Label((model.isEmpty ? "" : model + " · ") + connection + " · " + (car.parallel?.declared == true
                ? goalText("Tibber regelt het laden", "Tibber controls charging")
                : String(localized: "Advice only")), systemImage: "bolt.car")
                .font(.subheadline)
            Text((scenario.active || compare ? goalText("Voorbeeld · ", "Preview · ") : "") + title)
                .font(.title2.bold()).accessibilityIdentifier("car.trip")
            Text(String(localized: "Departure") + " · " + time(option.readyBy) + goalText(" · doel ", " · target ") + pct(option.targetPct)).font(.subheadline)
            departurePreview
            if !scenario.active, !compare, car.departureState == .planned, let finish = option.finishAt {
                Text(goalText("EMS verwacht het doel rond ", "EMS estimates completion around ") + time(finish)).font(.footnote)
            }
            if zone.identifier != TimeZone.current.identifier {
                Text(goalText("Huistijd · ", "Home time · ") + zone.identifier).font(.footnote)
            }
            if option.status != "planned" { Text(subtitle).font(.subheadline) }
            if !scenario.active, !compare, car.departureState == .check, let stamp = car.charger?.measurementDate {
                Text(goalText("Laatste signaal van de laadpaal · ", "Last charger signal · ") +
                     stamp.formatted(Date.FormatStyle(timeZone: zone).day().month(.abbreviated).hour().minute()))
                    .font(.footnote)
            }
            if car.soc?.isEstimate != false, let hours = car.soc?.ageHours {
                Text(goalText("Geschat · ", "Estimated · ") + carChargeAge(hours)).font(.footnote)
            }
            if option.status == "shortfall" {
                let gap = max(0, Int(ceil(option.targetPct - option.endPct)))
                Text(String(gap) + (gap == 1 ? goalText(" procentpunt tekort", " percentage point short")
                                           : goalText(" procentpunten tekort", " percentage points short"))).font(.footnote)
            }
            if option.status != "met" || scenario.active || compare { Text(guidance).font(.footnote) }
            illustration
            if option.windows.isEmpty { levelBar }
            else { RideCurve(option: option, soc: soc, zone: zone, selection: $selection) }
            actions
            if car.parallel?.profile != nil, let watts = journey.assumedW, let efficiency = journey.efficiency {
                Button { trialTab = 2 } label: {
                    LabeledContent {
                        Text((watts / 1000).formatted(.number.precision(.fractionLength(0...2))) + " kW · " + efficiency.formatted(.percent.precision(.fractionLength(0...1))))
                    } label: {
                        Text(journey.personal == true ? goalText("Je eigen laadprofiel","Your charging profile")
                             : goalText("Voorlopige schatting","Preliminary estimate"))
                    }
                    .font(.subheadline).frame(minHeight: 44)
                }
                .buttonStyle(.bordered)
            }
            costs
            if journey.batteryMaySupplyCar == true {
                Text("Grid cost assumes no power from the home battery.").font(.caption)
            }
        }
        .padding(16)
        .residentPanel(theme, prominent: true)
    }

    private var illustration: some View {
        let stamp = selected?.start ?? (preview ? option.readyBy : "")
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        let hour = calendar.component(.hour, from: ISOTimestamp.parse(stamp) ?? Date())
        return VStack {
            if showHouse, preview, let focus, focus.houseW != nil {
                RideHouseView(window: focus, theme: theme)
                Text(goalText("Gemiddeld volgens EMS", "EMS average forecast") + " · " + time(focus.start) + " – " + time(focus.end))
                    .font(.caption).accessibilityIdentifier("car.journey.window")
            } else {
            RideScene(night: selected?.source != "solar" && !(7..<19).contains(hour),
                      connected: preview || state == "charging" || state == "connected",
                      running: selected != nil || (!preview && state == "charging"))
                .frame(maxWidth: 620)
            }
            if focus?.houseW != nil {
                Picker(goalText("Weergave", "View"), selection: Binding(
                    get: { showHouse && preview },
                    set: { house in
                        showHouse = house
                        if house, !preview, let focus { selection = focus.start }
                    }
                )) {
                    Text(goalText("Auto", "Car")).tag(false)
                    Text(goalText("Huis", "Home")).tag(true)
                }.pickerStyle(.segmented).frame(maxWidth: 240)
                    .accessibilityIdentifier("car.journey.scene")
            }
            Group {
                if preview {
                    Button { selection = "now" } label: {
                        Text(String(localized: "Back to now") + " · " + time(selected?.end ?? option.readyBy))
                    }
                    .buttonStyle(.bordered)
                } else if let first = option.windows.first {
                    Text(String(localized: "Suggested start") + " · " + time(first.start))
                        .accessibilityIdentifier("car.nextWindow")
                }
            }
            .font(.subheadline.weight(.semibold))
            .frame(minHeight: 44)
        }
        .frame(maxWidth: .infinity)
    }

    private var levelBar: some View {
        VStack {
            HStack {
                Text((preview ? String(localized: "Expected") : String(localized: "Now")) + " " + pct(level)).bold()
                Spacer()
                Text(String(localized: "Target") + " " + pct(option.targetPct))
            }
            .font(.subheadline.monospacedDigit())
            GeometryReader { proxy in
                ZStack(alignment: .leading) {
                    Capsule().fill(.secondary.opacity(0.2))
                    Capsule().fill(themeColor(theme.accent)).frame(width: proxy.size.width * level / 100)
                    Capsule().frame(width: 3, height: 14)
                        .offset(x: (proxy.size.width - 3) * option.targetPct / 100)
                }
            }
            .frame(height: 10)
            .accessibilityHidden(true)
        }
    }

    private var actions: some View {
        HStack {
            if editable {
                Button { edit = true } label: {
                    Label(car.parallel?.declared == true ? goalText("Vertrek in EMS aanpassen", "Edit EMS departure") : String(localized: "Edit departure"), systemImage: "calendar").frame(maxWidth: .infinity, minHeight: 34)
                }
            }
            if journey.recommended.status != "met" {
                Button {
                    compare.toggle()
                    scenario = RideScenario()
                    selection = "now"
                } label: {
                    Label(compare ? String(localized: "Back to plan") : goalText("Wat als ik nu laad?", "What if I charge now?"), systemImage: "bolt")
                        .frame(maxWidth: .infinity, minHeight: 34)
                }
                .accessibilityIdentifier("car.journey.compare")
            }
        }
        .font(.subheadline.weight(.semibold))
        .buttonStyle(.bordered)
    }

    private var costs: some View {
        let total = option.gridKwh + option.solarKwh
        return DisclosureGroup {
            if let latest = option.latestStart { Text(String(localized: "Latest start") + " · " + time(latest)) }
            if let efficiency = journey.efficiency {
                Text((journey.personal == true ? goalText("Geschat laadrendement ", "Estimated efficiency ") : goalText("Ingesteld laadrendement ", "Configured efficiency ")) + efficiency.formatted(.percent))
            }
            Text("Grid costs exclude forgone export earnings.")
            if journey.solarComplete != true { Text("Missing solar forecasts are excluded.") }
            if journey.homeComplete != true { Text("Home battery forecast incomplete.") }
        } label: {
            HStack {
                Label(money(option.costEur), systemImage: "eurosign.circle")
                    .accessibilityLabel(String(localized: "Grid cost") + " " + money(option.costEur))
                Spacer()
                Label(total > 0 ? pct(100 * option.solarKwh / total) : "—", systemImage: "sun.max")
                    .accessibilityLabel(String(localized: "Own solar") + " " + (total > 0 ? pct(100 * option.solarKwh / total) : "—"))
            }
            .font(.headline)
        }
        .font(.footnote)
    }

    var timeline: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let comparison = car.parallel {
                CarComparisonPanel(data: comparison, car: car, stale: false,
                                   parentTab: comparison.declared ? $trialTab : nil, sharedHistory: $history)
                Divider()
            }
            if car.parallel?.declared != true || trialTab == 1 { schedule }
        }
        .padding(16)
        .carCardBackground(theme)
    }

    private var schedule: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Until departure").font(.headline).accessibilityIdentifier("car.journey.timeline")
            if journey.pricesComplete != true { Text("Some prices are still unknown.").font(.footnote) }
            row("now", String(localized: "Now"), connection, soc, "clock")
            ForEach(option.windows) { window in
                row(window.id, source(window), windowDetail(window),
                    window.endPct, window.source == "solar" ? "sun.max" : "bolt")
            }
            row("departure", String(localized: "Departure"), time(option.readyBy), option.endPct, "flag")
            Divider()
            if let w = selected {
                Text(source(w) + " · " + (w.powerW / 1000).formatted(.number.precision(.fractionLength(1))) + " kW · " + money(w.costEur))
                    .font(.subheadline.bold())
            } else if compare {
                Text("This shows the earliest charging within your home limits.").font(.footnote)
            } else if option.status != "met" {
                Text(explanation).font(.footnote)
            }
            if journey.simulation == true, !compare, option.status != "met" {
                RideWhatIf(tibber:car.parallel?.declared == true, zone: zone, window: focus, deadline: journey.earlierSupported == true && journey.recommended.status != "shortfall" ? ISOTimestamp.parse(journey.recommended.readyBy) : nil, scenario: $scenario, selection: $selection)
                if scenario.active {
                    if scenario.forecast?.version == journey.version, !scenario.failed {
                        let grid = option.gridKwh.formatted(.number.precision(.fractionLength(0...1)))
                        Text(pct(option.endPct) + " / " + pct(option.targetPct) + goalText(" bij vertrek · net ", " at departure · grid ") + grid + " kWh · " + money(option.costEur))
                            .font(.subheadline.bold())
                    } else { Text(guidance).font(.footnote) }
                }
            }
        }
    }

    private func windowDetail(_ window: CarJourney.Window) -> String {
        let span = time(window.start) + " – " + time(window.end)
        guard let grid = window.gridKwh, let sun = window.solarKwh else { return span }
        let energy = (grid + sun).formatted(.number.precision(.fractionLength(0...2)))
        return span + "\n" + energy + " kWh · " + money(window.costEur)
    }

    private func row(_ key: String, _ label: String, _ detail: String, _ value: Double, _ icon: String) -> some View {
        let active = key == (preview ? selection : "now")
        return Button {
            selection = key
        } label: {
            HStack(spacing: 10) {
                Image(systemName: icon).frame(width: 32, height: 32)
                    .background(themeColor(theme.accent).opacity(0.1), in: Circle())
                VStack(alignment: .leading, spacing: 4) {
                    Text(label).font(.subheadline.bold())
                    Text(detail).font(.caption).foregroundStyle(themeColor(theme.muted))
                }
                Spacer(minLength: 0)
                Text(pct(value)).font(.subheadline.bold().monospacedDigit())
            }
            .padding(10)
            .frame(minHeight: 52)
            .background(themeColor(theme.accent).opacity(active ? 0.13 : 0), in: RoundedRectangle(cornerRadius: 16))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? .isSelected : [])
    }
}

struct RideScene: View {
    let night, connected, running: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ArtImage(image: UIImage(named:night ? "Ridenight" : "Rideday") ?? UIImage(), rideNight:night)
            .overlay {
                if connected {
                    RideCable().stroke(Color(red: 0.08, green: 0.17, blue: 0.21), lineWidth: 6)
                    RideCable().stroke(.mint.opacity(0.65), lineWidth: 2)
                    if running && !reduceMotion {
                        TimelineView(.animation(minimumInterval: 1.0 / 24)) { tick in
                            let phase = tick.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 2.4)
                            RideCable().stroke(.mint, style: StrokeStyle(lineWidth: 3, lineCap: .round,
                                                                        dash: [8, 34], dashPhase: -phase * 35))
                        }
                    }
                }
            }
            .accessibilityHidden(true)
    }
}

private struct RideCable: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.move(to: CGPoint(x: 111, y: 99))
        path.addCurve(to: CGPoint(x: 121, y: 221), control1: CGPoint(x: 126, y: 135), control2: CGPoint(x: 73, y: 217))
        path.addCurve(to: CGPoint(x: 158, y: 135), control1: CGPoint(x: 169, y: 225), control2: CGPoint(x: 126, y: 147))
        return path.applying(CGAffineTransform(scaleX: rect.width / 640, y: rect.height / 277))
    }
}

func comparisonReason(_ key: String) -> String {
    switch key {
    case "limit": return goalText("De netgrens zou worden overschreden.", "Grid limit would be exceeded.")
    case "energy": return goalText("De geladen hoeveelheden verschillen.", "Different amounts delivered.")
    case "goal": return goalText("Vertrekdoel niet bevestigd.", "Departure goal unconfirmed.")
    case "battery": return goalText("De thuisbatterij leverde stroom tijdens het laden.", "Home battery discharged while charging.")
    case "price": return goalText("Tarieven ontbreken.", "Missing prices.")
    case "changed": return goalText("Aansluiting of doel gewijzigd.", "Connection or goal changed.")
    default: return goalText("Metingen ontbreken of wijken af.", "Incomplete or inconsistent readings.")
    }
}

private struct CarComparisonPanel: View {
    @Environment(DashboardStore.self) private var dashboard
    private var reviewNow: Date {
        dashboard.demoSessionActive ? dashboard.snapshot?.generatedAt ?? Date() : Date()
    }
    let data: CarComparison
    let car: CarPlanSnapshot
    let stale: Bool
    var parentTab: Binding<Int>? = nil
    var sharedHistory: Binding<RideHistory>? = nil
    @State private var localHistory = RideHistory()
    private var history: Binding<RideHistory> { sharedHistory ?? $localHistory }
    private var selected: String? {
        get { history.wrappedValue.selected }
        nonmutating set { history.wrappedValue.selected = newValue }
    }
    @State private var standalone = 0
    private var period: Int { history.wrappedValue.period }
    private var sessions: [CarComparison.Session] { data.history(days: period) }
    private var tab: Int {
        get { parentTab?.wrappedValue ?? standalone }
        nonmutating set {
            if let parentTab { parentTab.wrappedValue = newValue } else { standalone = newValue }
        }
    }
    private var connections: Bool { tab == 2 }
    private var one: CarComparison.Session? {
        history.wrappedValue.session(data)
    }
    private var rows: [CarComparison.Session] {
        (one.map { [$0] } ?? comparableSessions).filter { $0.comparable }
    }
    private var comparableSessions: [CarComparison.Session] {
        sessions.filter { $0.comparable && (data.profile == nil || $0.matched == true) }
    }
    private func time(_ iso: String) -> String {
        guard let date = ISOTimestamp.parse(iso) else { return "—" }
        let fmt = DateFormatter()
        fmt.timeZone = car.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current
        fmt.setLocalizedDateFormatFromTemplate("d MMM HHmm")
        return fmt.string(from: date)
    }
    private func amount(_ value: Double?) -> String {
        guard let value else { return "—" }
        return value.formatted(.number.precision(.fractionLength(1))) + " kWh"
    }
    private var connected: Bool {
        !stale && car.charger?.fresh(at: Date()) == true && car.charger?.warning != true
    }
    private var status: String {
        if stale { return goalText("Wachten op actuele gegevens.", "Waiting for fresh data.") }
        if !data.declared {
            return goalText("Gebruik je Slim laden via Tibber? Bevestig dit bij Instellingen → Auto en laden.",
                            "Using Tibber Smart Charging? Confirm in Settings → Car and charging.")
        }
        if !car.enabled { return goalText("Zet laadadvies aan.", "Enable charging advice.") }
        if data.needsReadOnly == true {
            return goalText("Zet de Peblar REST API op Alleen lezen. EMS stuurt nog geen token.",
                            "Set the Peblar REST API to ReadOnly. EMS is withholding the token.")
        }
        if !connected { return goalText("Wachten op de laadpaal.", "Waiting for the charger.") }
        if !data.meter { return goalText("Koppel een aparte autometer.", "Connect a separate car meter.") }
        if data.source == "tibber", let v = car.tibberVehicle, !v.currentForTrial {
            return goalText("We wachten op een nieuwe meting van Tibber. Je hoeft niets in te vullen.",
                            "Waiting for a new Tibber reading. No manual entry needed.")
        }
        if data.source == "manual" || car.soc?.isEstimate != false || car.soc?.stale == true {
            return goalText("Een actuele, automatische accustand is nodig.", "A fresh automatic battery reading is required.")
        }
        if car.charger?.state == "unplugged" { return goalText("Sluit de auto aan.", "Plug in your car.") }
        if data.fuse == nil || data.fuse == "unset" {
            return goalText("Controleer de hoofdzekering in Mijn huis.", "Check the main fuse in My home.")
        }
        return data.tracking ? goalText("Proef loopt tot vertrek.", "Trial running until departure.")
            : goalText("Wachten op een volledig plan vóór de laadstart.", "Waiting for a complete plan before charging starts.")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let parentTab {
                TrialChoices(labels: [goalText("Volgende rit","Next trip"),goalText("Terugblik","History"),goalText("Meetgegevens","Readings")],
                             selection: Binding(get: { [1,0,2][parentTab.wrappedValue] }, set: { parentTab.wrappedValue = [1,0,2][$0] }))
            } else {
            ViewThatFits(in: .horizontal) {
                HStack { heading; Spacer(); toggle }.fixedSize(horizontal: true, vertical: false)
                VStack(alignment: .leading) { heading; toggle }
            }
            if data.declared {
                Text(goalText("Tibber regelt het laden","Tibber controls charging"))
                    .font(.footnote).foregroundStyle(.secondary)
                TrialChoices(labels: [goalText("Terugblik","History"), goalText("Proefplan","Trial plan"),
                                      goalText("Meetgegevens","Readings")], selection: $standalone)
            }
            }
            if connections {
                if let profile = data.profile { ChargeProfileView(profile: profile) }
                else if data.declared { trialProgress }
                setup
                checks
            } else if data.declared && tab == 1 {
                if let plan = data.active {
                    if parentTab != nil {
                        DisclosureGroup(goalText("Proefplan","Trial plan")) {
                            TrialPreview(plan: plan, time: time, amount: amount).id(plan.start)
                        }
                    } else {
                        TrialPreview(plan: plan, time: time, amount: amount).id(plan.start)
                    }
                } else {
                    Text(goalText("EMS legt het proefplan vast vóór de eerste laadstap. Daarna kun je hier de zonverwachting variëren.",
                                  "EMS saves the plan before charging starts. Then you can explore how sunlight changes the plan."))
                }
            } else {
                if data.declared, let profile = data.profile, one == nil {
                    if parentTab == nil {
                        SmartChargingHero(data: data, profile: profile)
                    }
                    SmartChargingDetails(data: data, profile: profile, stale: stale || dashboard.isStale) { tab = 2 }
                        .id(dashboard.connectionRevision)
                    Divider()
                }
                if data.profile != nil, !data.sessions.isEmpty {
                    TrialPeriodPicker(period: history.period, selected: history.selected, cardDays: data.declared && one == nil ? data.profile?.days : nil)
                    if sessions.isEmpty {
                        Text(goalText("Geen vertrekken voor deze installatie in deze periode. Kijk ook in het archief.",
                                      "No departures for this installation in this period. Check the archive too."))
                    }
                }
                if !sessions.isEmpty {
                    picker
                    if one == nil, data.profile != nil {
                        TrialHistoryList(sessions: sessions, selected: history.selected, time: time, period: period)
                    }
                }
                if let one {
                    if one.matched == true, data.declared, car.timeZone.flatMap(TimeZone.init(identifier:)) != nil,
                       let stamp = ISOTimestamp.parse(one.departure), stamp <= reviewNow {
                        WeekReviewButton(departure: one.departure)
                    }
                    if let start = one.startPct, let end = one.levelPct {
                        Text(start.formatted() + "% → " + end.formatted() + "%").font(.subheadline)
                    }
                    if parentTab == nil, let reached = one.reached {
                        Text(goalText("Eerst bevestigd ", "First confirmed ") + time(reached)).font(.footnote)
                    }
                } else if data.profile == nil && data.declared && data.sessions.isEmpty &&
                            ["started", "unseen", "ended"].contains(data.capture?.code ?? "") {
                    Text(goalText("Alleen vooraf vastgelegde plannen tellen mee.",
                                  "Only plans saved before charging count."))
                    Button(goalText("Bekijk meetgegevens", "View readings")) { tab = 2 }
                } else if data.profile == nil && data.declared && data.sessions.isEmpty {
                    Text(goalText("Nog geen vergelijking", "No comparison yet")).font(.headline)
                    Text(goalText("Na vertrek zie je hier wanneer je auto laadde en wanneer EMS zou laden.",
                                  "After departure, see when your car charged and when EMS would have charged."))
                    Button(goalText("Bekijk proefplan","View trial plan")) { tab = 1 }
                }
                if let reasonKey = one?.reason {
                    Text(goalText("Niet meegeteld. ", "Excluded. ") + comparisonReason(reasonKey))
                    Button(goalText("Controleer metingen","Check readings")) { tab = 2 }
                    if reasonKey == "energy" {
                        Text(goalText("Gemeten ", "Measured ") + amount(one?.measuredKwh) + " · EMS " + amount(one?.plannedKwh))
                    }
                } else if !rows.isEmpty {
                    totals
                } else if one != nil {
                    Text(goalText("Niet meegeteld. De kosten zijn nog niet compleet.", "Excluded. Cost data is incomplete."))
                }
                if let one {
                    if let assumptions = one.assumptions {
                        let kw = (assumptions.assumedW / 1000).formatted(.number.precision(.fractionLength(0...2)))
                        let efficiency = assumptions.efficiency.formatted(.percent.precision(.fractionLength(0...1)))
                        LabeledContent(assumptions.personal ? goalText("Plan met eigen profiel", "Plan with personal profile")
                                       : goalText("Plan met instellingen", "Plan with configured values"),
                                       value: kw + " kW · " + efficiency)
                    }
                    if let power = one.activeW {
                        LabeledContent(goalText("Laadvermogen", "Charging power"), value: (power / 1000).formatted(.number.precision(.fractionLength(0...2))) + " kW")
                    }
                }
                if let one, car.chargingCosts != nil, !stale { TrialReward(bill: one.receipt) }
                if data.declared && !sessions.isEmpty {
                    let count = comparableSessions.count
                    Text("\(count) " + goalText("van", "of") + " \(sessions.count) " + goalText("vergeleken", "compared")
                         + " · \(sessions.count - count) " + goalText("uitgesloten", "excluded"))
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            if data.capture == nil && (!data.declared || tab != 0 || parentTab == nil) {
                Text(status).font(.footnote).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("car.parallel")
    }
    private var trialProgress: some View {
        let count = min(3,data.sessions.filter { $0.comparable }.count)
        return VStack(alignment: .leading,spacing: 8) {
            Text(goalText("Praktijkproef","Field trial") + " · \(count)/3").font(.headline)
            ProgressView(value: Double(count), total: 3)
            Text(goalText("Alleen vergelijkbare vertrekken tellen mee. Tibber blijft het laden regelen, ook na drie metingen.",
                          "Only comparable departures count. Tibber stays in control even after three readings.")).font(.footnote)
        }
    }
    private var heading: some View {
        Text(connections ? goalText("Koppelingen", "Connections") : goalText("Vergelijk met Tibber", "Compare with Tibber"))
            .font(.headline)
    }
    private var toggle: some View {
        Button(connections ? goalText("Terug", "Back") : goalText("Koppelen", "Connect")) {
            tab = connections ? 0 : 2
        }.buttonStyle(.bordered)
    }
    private var setup: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text((car.charger?.label ?? goalText("Laadpaal", "Charger")) + " · " +
                 (connected ? goalText("Alleen lezen", "Read only") : goalText("Geen meting", "No reading")))
            if !connected {
                Text(goalText("Controleer op de EMS-server het adres, het token en de leesmodus van de laadpaal.",
                              "Check the address, token and read-only mode on the EMS server."))
            }
            if data.declared {
                DisclosureGroup(goalText("Aansluitherinnering", "Plug-in reminder")) {
                    Text(goalText("Met meldingen aan kan EMS je vanaf drie uur voor het eerste berekende laadmoment herinneren aan de kabel. Tibber bepaalt de werkelijke start.",
                                  "With notifications enabled, EMS can remind you to plug in from three hours before its first suggested charge. Tibber determines the actual start."))
                        .font(.footnote)
                }
            }
            if data.source == "tibber", let vehicle = car.tibberVehicle {
                TibberVehicleReading(value: vehicle, checkAge: true)
            } else {
                Text((car.soc?.sourceLabel ?? goalText("Geen automatische meting", "No automatic reading"))
                     + " · " + (car.soc?.anchorTs.map(time) ?? "—"))
                Text(goalText("Kies Tibber Data of Home Assistant bij Instellingen → Auto en laden.",
                              "Choose Tibber Data or Home Assistant in Settings → Car and charging."))
            }
            Text(goalText("Hoofdzekering", "Main fuse") + " · " + (data.fuse == "unset" ? "—" : data.fuse ?? "—"))
            Text(data.balancing ? goalText("Load balancing opgegeven. De laadpaal regelt de stroom.",
                                          "Load balancing declared. The charger controls the current.")
                 : goalText("Geen load balancing opgegeven.", "Load balancing not declared."))
        }.font(.subheadline)
    }
    @ViewBuilder private var checks: some View {
        if data.source == "tibber", let checked = car.tibberVehicle?.checkedAt {
            Text(goalText("Laatst gecontroleerd", "Last checked") + " · " + time(checked))
        }
        if connected {
            LabeledContent(goalText("Laadkabel","Cable"), value: car.charger?.state == "unplugged"
                ? goalText("Los","Unplugged") : goalText("Aangesloten","Connected"))
        }
        if let plan = data.active {
            Text((plan.restored ? goalText("Proef hervat","Trial resumed") : goalText("Plan vastgelegd","Plan saved"))
                 + " · " + time(plan.start)).bold()
        }
        Text(goalText("Na een herstart controleert EMS de auto, het doel en de meterstanden. Bij twijfel vervalt de vergelijking.",
                      "After a restart EMS checks the car, goal and meters. Uncertain trials are excluded."))
            .font(.footnote).foregroundStyle(.secondary)
        if let row = one ?? data.sessions.first {
            Divider()
            Text(goalText("Vertrek","Departure") + " · " + time(row.departure)).bold()
            if let level = row.levelPct, let at = row.levelAt {
                Text(level.formatted() + "% · " + time(at))
            }
            if row.restored == true { Text(goalText("Hervat na herstart","Resumed after restart")) }
            LabeledContent(car.charger?.label ?? goalText("Laadpaal","Charger"), value: amount(row.chargerKwh))
            LabeledContent("HomeWizard EV", value: amount(row.measuredKwh))
            if let bill = row.receipt, !stale {
                LabeledContent("Joulo", value: amount(bill.jouloWh.map { Double($0) / 1000 }))
                if let n = bill.transactions { Text(n.formatted() + goalText(" registraties"," records")).font(.footnote) }
                TrialReward(bill: bill)
            }
            if let pct = row.efficiencyPct {
                LabeledContent(goalText("Geschat laadrendement", "Estimated charging efficiency"), value: pct.formatted() + "%")
            }
            if let key = row.reason { Text(comparisonReason(key)).font(.footnote) }
        }
    }

    private var picker: some View {
        Picker(goalText("Vertrek", "Departure"), selection: Binding(
            get: { one?.id ?? "" }, set: { selected = $0 }
        )) {
            Text(goalText("Recente vertrekken", "Recent departures")).tag("")
            ForEach(sessions) { s in
                Text(time(s.departure) + " · " + s.target.formatted() + "%" + (s.comparable ? "" : " (—)")).tag(s.id)
            }
        }.pickerStyle(.menu)
    }
    private func track(_ name: String, _ cost: Double, _ maximum: Double, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            LabeledContent(name, value: cost.formatted(.currency(code: "EUR")))
            if maximum > 0 {
                ProgressView(value: cost, total: maximum).tint(color).accessibilityHidden(true)
            }
        }
    }
    private var totals: some View {
        let measured = rows.compactMap { $0.measuredEur }.reduce(0, +)
        let planned = rows.compactMap { $0.plannedEur }.reduce(0, +)
        let diff = ((measured - planned) * 100).rounded() / 100
        let peak = min(measured, planned) < 0 ? 0 : max(measured, planned)
        let direction = diff > 0 ? goalText("lager in het proefplan", "lower in the trial plan") : goalText("hoger in het proefplan", "higher in the trial plan")
        return VStack(alignment: .leading, spacing: 12) {
            Text(goalText("Simulatie · ", "Simulation · ") + (diff == 0 ? goalText("Gelijke kosten", "Same cost")
                : abs(diff).formatted(.currency(code: "EUR")) + " " + direction)).font(.title2.bold())
            Text(goalText("Huis en auto samen. Het verschil telt niet mee als besparing.", "Home and car combined. This difference is not counted as savings.")).font(.footnote)
            if let one, let start = one.start {
                if let pct = one.efficiencyPct {
                    Text(goalText("Geschat laadrendement ", "Estimated charging efficiency ") + pct.formatted() + "%").font(.footnote)
                }
                TrialMoments(row: one, start: start, time: time, amount: amount).id(one.departure)
            } else {
                let wins = rows.filter { ($0.measuredEur ?? 0) > ($0.plannedEur ?? 0) }.count
                Text(goalText("EMS goedkoper bij ", "EMS cheaper for ") + "\(wins) / \(rows.count)" + goalText(" vertrekken", " departures"))
                track(goalText("Gemeten", "Measured"), measured, peak, .blue)
                track(goalText("Proefplan", "Trial plan"), planned, peak, .mint)
            }
            DisclosureGroup(goalText("Hoe berekend?", "How is this calculated?")) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(goalText("Geschatte stroomkosten thuis inclusief teruglevering. Zelfde tarieven en gemeten thuisbatterij. Slim laden is door jou opgegeven.",
                                  "Estimated whole-home cost including exports. Same rates and measured battery. Smart Charging is self-reported."))
                    Text(goalText("Bij maximaal 5% verschil schalen we de grootste laadbeurt terug. De thuisbatterij kan in werkelijkheid anders reageren.",
                                  "For differences up to 5%, we scale down the larger charge. The home battery may respond differently in practice."))
                    Text(goalText("Schatting zonder vaste kosten of ERE. Dit is geen gerealiseerde besparing.",
                                  "Estimate excluding fixed fees and ERE. This is not a realized saving."))
                    ForEach(rows) { s in
                        Text(time(s.departure) + " · " + s.target.formatted() + "%").bold()
                        if let a = s.measuredKwh, let b = s.plannedKwh {
                            Text(goalText("Vergelijkingsbasis", "Compared volume") + " · " + amount(min(a,b)))
                        }
                        Text(goalText("Gemeten · ","Measured · ") + amount(s.measuredKwh) + " · ☀ " + amount(s.measuredSolar))
                        Text(goalText("Proefplan · ","Trial plan · ") + amount(s.plannedKwh) + " · ☀ " + amount(s.plannedSolar))
                        if let a = s.measuredStart, let b = s.plannedStart {
                            Text(goalText("Start · Gemeten ","Start · Measured ") + time(a) + goalText(" · Proefplan "," · Trial plan ") + time(b))
                        }
                    }
                }.font(.footnote)
            }
        }.monospacedDigit()
    }
}

private struct ChargingCostsView: View {
    let report: ChargingCosts
    let declared: Bool
    let stale: Bool
    let zone: TimeZone
    @State private var selected = ""
    @State private var tab = 0

    private var month: ChargingCosts.Month? {
        report.months.first { $0.month == selected } ?? report.months.first
    }

    private func money(_ cents: Int?) -> String {
        guard let cents else { return "—" }
        return (Double(cents) / 100).formatted(.currency(code: "EUR"))
    }

    private func energy(_ wh: Int?) -> String {
        guard let wh else { return "—" }
        return (Double(wh) / 1000).formatted(.number.precision(.fractionLength(0...3))) + " kWh"
    }

    private func when(_ iso: String) -> String {
        let parser = ISO8601DateFormatter()
        parser.formatOptions.insert(.withFractionalSeconds)
        guard let d = parser.date(from: iso) ?? ISO8601DateFormatter().date(from: iso) else { return "—" }
        var style = Date.FormatStyle().month(.abbreviated).day().hour().minute()
        style.timeZone = zone
        return d.formatted(style)
    }

    private func title(_ month: String) -> String {
        guard let d = ISO8601DateFormatter().date(from: month + "-15T12:00:00Z") else { return month }
        return d.formatted(.dateTime.month(.wide).year())
    }

    private var notice: String? {
        if stale { return goalText("Gegevens verouderd", "Outdated readings") }
        switch report.status {
        case "online": return nil
        case "loading": return goalText("Metingen ophalen…", "Loading readings…")
        case "unlinked": return goalText("Koppel Joulo op de Mac mini voor je ERE-vergoeding.",
                                         "Connect Joulo on the Mac mini for ERE estimates.")
        case "configuration": return goalText("Controleer de Joulo-koppeling op de Mac mini.",
                                               "Check Joulo setup on the Mac mini.")
        default: return goalText("Joulo is tijdelijk niet bereikbaar. Laden gaat door.",
                                 "Joulo is unavailable. Charging continues.")
        }
    }

    private var tabs: [String] {
        [goalText("Kosten", "Costs"), goalText("Sessies", "Sessions"), "Joulo", goalText("Regeling","Control")]
    }

    private var tabPicker: some View {
        Picker(goalText("Onderdeel", "Section"), selection: $tab) {
            ForEach(tabs.indices, id: \.self) { i in Text(tabs[i]).tag(i) }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ViewThatFits(in: .horizontal) {
                HStack { heading.fixedSize(); Spacer(); monthPicker.fixedSize() }
                VStack(alignment: .leading) { heading; monthPicker }
            }
            if let notice { Text(notice).font(.subheadline) }
            if report.access == "blocked" && tab != 3 {
                Button(goalText("Uitlezing geblokkeerd · bekijk regeling", "Reading blocked · see controls")) { tab = 3 }
            }
            if !stale {
                if let month { summary(month) }
                ViewThatFits(in: .horizontal) {
                    tabPicker.pickerStyle(.segmented).fixedSize(horizontal: true, vertical: false)
                    tabPicker.pickerStyle(.menu)
                }
                switch tab {
                case 1:
                    if let month {
                        ForEach(month.sessions.indices, id: \.self) { i in
                            session(month.sessions[i])
                        }
                    }
                case 2: joulo
                case 3: control
                default:
                    if let month { breakdown(month) }
                }
            }
        }
        .monospacedDigit()
        .accessibilityIdentifier("car.chargingCosts")
    }

    private var heading: some View {
        Text(goalText("Je laadkosten", "Charging costs")).font(.headline)
    }

    @ViewBuilder private var monthPicker: some View {
        if let month {
            Picker(goalText("Maand", "Month"), selection: Binding(
                get: { month.month }, set: { selected = $0 }
            )) {
                ForEach(report.months, id: \.month) { m in Text(title(m.month)).tag(m.month) }
            }.pickerStyle(.menu)
        }
    }

    private func summary(_ m: ChargingCosts.Month) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(m.net == nil ? goalText("Vóór vergoeding · schatting", "Before ERE · estimate")
                  : goalText("Na ERE · schatting", "After ERE · estimate")).font(.subheadline)
            Text(money(m.net ?? m.cost)).font(.largeTitle.bold())
            if m.sessions.isEmpty {
                Text(goalText("Geen afgeronde sessies", "No completed sessions"))
            } else if let wh = m.wh, let net = m.net, wh > 0 {
                Text(energy(wh) + " · " + (Double(net) * 10 / Double(wh)).formatted(.currency(code: "EUR")) + "/kWh")
            } else if let wh = m.wh { Text(energy(wh)) }
            if m.localOnly == true {
                Text(goalText("Alleen lokale sessies. Sommige Joulo-sessies missen een lokale meting.",
                              "Local sessions only. Some Joulo sessions have no local reading.")).font(.footnote)
            }
            if let stamp = report.asOf {
                Text(goalText("Bijgewerkt", "Updated") + " · " + when(stamp)).font(.caption).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14)
        .background(.tint.opacity(0.10), in: RoundedRectangle(cornerRadius: 16))
    }

    private func breakdown(_ m: ChargingCosts.Month) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            LabeledContent(goalText("Stroomkosten", "Electricity"), value: money(m.cost))
            LabeledContent(goalText("Vergoeding via Joulo", "Joulo estimate"),
                           value: m.fee.map { $0 > 0 ? "− " + money($0) : money($0) } ?? "—")
            Divider()
            LabeledContent(goalText("Netto geschat", "Estimated net"), value: money(m.net)).bold()
            if !m.sessions.isEmpty && m.net == nil {
                Button(goalText("Bekijk ontbrekende gegevens", "Review missing data")) { tab = 1 }
            }
            DisclosureGroup(goalText("Hoe is dit berekend?", "How is this calculated?")) {
                Text(goalText("EMS schat de extra stroomkosten per kwartier, inclusief gemiste teruglevering. De geschatte ERE-vergoeding gaat er één keer af. Deze telt niet als besparing door slim laden.",
                              "EMS estimates additional costs per quarter hour, including lost export credits. The ERE estimate is deducted once and kept separate from smart charging savings.")).font(.footnote)
            }
        }
    }

    private func reason(_ state: String) -> String {
        switch state {
        case "matched": return goalText("Meters komen overeen", "Meters agree")
        case "mixed": return goalText("Telt deels mee", "Partly eligible")
        case "excluded": return goalText("Telt niet mee voor ERE", "Not eligible for ERE")
        case "mismatch": return goalText("Meters wijken af", "Meters disagree")
        case "missing": return goalText("Nog niet bij Joulo", "Waiting for Joulo")
        case "ambiguous": return goalText("Meerdere mogelijke sessies", "Ambiguous match")
        case "pending": return goalText("Vergoeding nog onbekend", "Estimate pending")
        case "unmatched": return goalText("Lokale sessie ontbreekt", "Local session missing")
        case "unavailable": return goalText("Joulo niet beschikbaar", "Joulo unavailable")
        default: return goalText("Onvolledige meting", "Incomplete measurement")
        }
    }

    private func session(_ s: ChargingCosts.Session) -> some View {
        DisclosureGroup {
            LabeledContent(goalText("Laadpaal", "Charger"), value: energy(s.chargerWh))
            LabeledContent("HomeWizard", value: energy(s.homewizardWh))
            LabeledContent("Joulo", value: energy(s.jouloWh))
            LabeledContent(goalText("Stroomkosten", "Electricity"), value: money(s.cost))
            if s.cost == nil && s.state == "matched" {
                Text(goalText("Onvoldoende kwartierprijzen of vermogensmetingen.",
                              "Missing prices or power readings.")).font(.footnote)
            }
            LabeledContent(goalText("ERE geschat", "Estimated ERE"), value: money(s.fee))
            LabeledContent(goalText("Netto geschat", "Estimated net"), value: money(s.net)).bold()
        } label: {
            VStack(alignment: .leading) {
                Text(when(s.end))
                Text(reason(s.state)).font(.footnote)
            }.frame(minHeight: 44)
        }
    }

    private var joulo: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let p = report.position, let year = report.year {
                Text(goalText("Hele Joulo-account", "Entire Joulo account") + " · " + String(year)).bold()
                LabeledContent(goalText("Uitbetaald", "Paid"), value: money(p.paid))
                LabeledContent(goalText("Klaar voor uitbetaling", "Payable"), value: money(p.payable))
                LabeledContent(goalText("Gereserveerd", "Reserved"), value: money(p.reserved))
            } else { Text(goalText("Geen jaaroverzicht beschikbaar.", "Yearly totals unavailable.")) }
            Text(goalText("Joulo verkoopt de emissiereductie-eenheden (ERE) voor je geregistreerde laadstroom. Uitbetalingen staan los van de maandberekening.",
                          "Joulo sells emission reduction units (ERE) for eligible charging. Payouts are separate from monthly estimates.")).font(.footnote)
        }
    }

    private var control: some View {
        VStack(alignment: .leading, spacing: 10) {
            if declared { Text(goalText("Tibber plant het laden", "Tibber schedules charging")).bold() }
            Text(goalText("EMS leest alleen. De laadpaal bewaakt de stroomgrens. Joulo verzorgt de ERE-registratie via OCPP.",
                          "EMS only reads. The charger manages current limits. Joulo handles ERE registration via OCPP."))
            LabeledContent(goalText("Lokale API", "Local API"),
                           value: report.access == "blocked" ? "ReadWrite" : report.access == "unknown" ? "—" : report.access)
            if report.access == "blocked" {
                Text(goalText("Kies Alleen lezen of geef op de Mac mini expliciet toestemming voor uitlezen bij ReadWrite. Laat Managed actief.",
                              "Select ReadOnly or explicitly allow monitoring of ReadWrite on the Mac mini. Keep Managed enabled."))
            }
        }
    }
}

private struct TrialChoices: View {
    let labels: [String]
    @Binding var selection: Int
    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) { buttons }.fixedSize(horizontal: true, vertical: false)
            HStack(spacing: 2) { buttons }.controlSize(.small).font(.footnote)
                .fixedSize(horizontal: true, vertical: false)
            if labels.count == 4 {
                Grid(horizontalSpacing: 6, verticalSpacing: 4) {
                    GridRow { choice(0); choice(1) }
                    GridRow { choice(2); choice(3) }
                }
                .fixedSize(horizontal: true, vertical: false)
            }
            VStack(alignment: .leading, spacing: 2) { buttons }
        }
        .font(.subheadline)
        .buttonStyle(.bordered)
        .buttonBorderShape(.capsule)
    }
    private var buttons: some View {
        ForEach(labels.indices, id: \.self) { choice($0) }
    }
    private func choice(_ i: Int) -> some View {
        Button { selection = i } label: {
            Text(labels[i]).fixedSize(horizontal: false, vertical: true).frame(minHeight: 36)
        }
        .tint(i == selection ? Color.accentColor : Color.primary)
        .fontWeight(i == selection ? .semibold : .regular)
        .accessibilityAddTraits(i == selection ? .isSelected : [])
    }
}

private struct TrialLane: View {
    let name: String
    let color: Color
    let start, end: String
    let windows: [CarComparison.Span]
    let time: (String) -> String
    var body: some View {
        HStack {
            Text(name).font(.footnote.bold()).frame(minWidth: 52, alignment: .leading)
            Canvas { context, size in
                guard let a = ISOTimestamp.parse(start), let b = ISOTimestamp.parse(end), b > a else { return }
                let scale = size.width / b.timeIntervalSince(a)
                for w in windows {
                    guard let left = ISOTimestamp.parse(w.start), let right = ISOTimestamp.parse(w.end),
                          left >= a, right > left, right <= b else { continue }
                    let rect = CGRect(x: left.timeIntervalSince(a) * scale, y: 0,
                                      width: right.timeIntervalSince(left) * scale, height: size.height)
                    context.fill(Path(roundedRect: rect, cornerRadius: 3), with: .color(w.solar ? .orange : color))
                }
            }.frame(height: 12).background(.secondary.opacity(0.13), in: RoundedRectangle(cornerRadius: 4))
        }
        .accessibilityElement(children: .combine)
        .accessibilityValue(trialPeriods(windows, time))
    }
}

private func trialPeriods(_ spans: [CarComparison.Span], _ time: (String) -> String) -> String {
    spans.map { time($0.start) + " – " + time($0.end) + ($0.solar ? goalText(" · zon"," · solar") : "") }
        .joined(separator: "  ·  ")
}

private struct TrialMoments: View {
    let row: CarComparison.Session
    let start: String
    let time: (String) -> String
    let amount: (Double?) -> String
    @State private var focus = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let a = row.measuredKwh, let b = row.plannedKwh {
                Text(goalText("Schatting voor huis en auto bij ", "Estimated home and car cost for ") + amount(min(a,b)))
                    .foregroundStyle(.secondary)
            }
            if let a = row.measuredWindows, let b = row.plannedWindows {
                TrialLane(name: goalText("Gemeten","Measured"), color: .blue, start: start, end: row.departure, windows: a, time: time)
                TrialLane(name: goalText("Proefplan","Trial plan"), color: .mint, start: start, end: row.departure, windows: b, time: time)
                Text(time(start) + " – " + time(row.departure)).foregroundStyle(.secondary)
                if (a+b).contains(where: { $0.solar }) {
                    Label(goalText("Volledig op eigen zon","Entirely solar"), systemImage: "sun.max.fill")
                        .foregroundStyle(.orange)
                }
            }
            measurement(goalText("Gemeten","Measured"), row.measuredStart, row.measuredSolar, row.measuredEur)
            measurement(goalText("Proefplan","Trial plan"), row.plannedStart, row.plannedSolar, row.plannedEur)
            TrialChoices(labels: [goalText("Waarom","Why"),goalText("Tijden","Times"),goalText("Kosten","Costs")],
                         selection: $focus)
            explanation.foregroundStyle(.secondary)
        }.font(.footnote)
    }

    private func measurement(_ label: String, _ at: String?, _ solar: Double?, _ cost: Double?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            LabeledContent(label, value: cost?.formatted(.currency(code: "EUR")) ?? "—").font(.subheadline.bold())
            Text("Start " + (at.map(time) ?? "—") + goalText(" · eigen zon ", " · solar ") + amount(solar))
        }
    }
    @ViewBuilder private var explanation: some View {
        if focus == 1 {
            Text(goalText("Gemeten · ","Measured · ") + (row.measuredWindows.map { trialPeriods($0,time) } ?? "—"))
            Text(goalText("Proefplan · ","Trial plan · ") + (row.plannedWindows.map { trialPeriods($0,time) } ?? "—"))
        } else if focus == 2 {
            Text(goalText("Dezelfde kwartierprijzen en hetzelfde verbruik in huis. Alleen het laadmoment verandert.",
                          "Same quarter-hour prices and household demand. Only the charging times change."))
        } else {
            Text(goalText("EMS kiest vooraf de voordeligste uren met ruimte voor de auto. Eigen zon telt mee tegen de terugleverprijs.",
                          "EMS picks the cheapest available hours in advance. Solar is valued at the export price."))
        }
    }
}

private struct TrialPreview: View {
    let plan: CarComparison.Active
    let time: (String) -> String
    let amount: (Double?) -> String
    @State private var sun = 100
    private var options: [CarComparison.Scenario] { plan.scenarios.sorted { $0.sunPct < $1.sunPct } }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text((plan.restored ? goalText("Proef hervat","Trial resumed") : goalText("Plan vastgelegd","Plan saved"))
                 + " · " + time(plan.start)).bold()
            Text(plan.soc.formatted() + "% → " + plan.target.formatted() + "% · " + time(plan.departure))
            if let at = plan.reached { Text(goalText("Eerst bevestigd ", "First confirmed ") + time(at)) }
            if let s = options.first(where: { $0.sunPct == sun }) { scenario(s) }
            else { Text(goalText("Zonverwachting niet beschikbaar.","Solar forecast unavailable.")) }
        }.font(.subheadline).monospacedDigit()
    }
    @ViewBuilder private func scenario(_ s: CarComparison.Scenario) -> some View {
        Text(goalText("Zo zou EMS laden","How EMS would charge")).font(.headline)
        TrialLane(name: goalText("Proefplan","Trial plan"), color: .mint, start: plan.start, end: plan.departure, windows: s.windows, time: time)
        Text(trialPeriods(s.windows,time)).font(.footnote)
        LabeledContent(goalText("Eigen zon","Solar"), value: amount(s.solarKwh))
        LabeledContent(goalText("Net","Grid"), value: amount(s.gridKwh))
        if s.complete {
            LabeledContent(goalText("Geschatte laadkosten","Estimated charging cost"),
                           value: s.costEur?.formatted(.currency(code: "EUR")) ?? "—").bold()
        } else {
            Text(goalText("Doel niet haalbaar in dit scenario","Target out of reach in this scenario")).bold()
        }
        Divider()
        Text(goalText("Hoeveel van de verwachte zon?", "How much of the solar forecast?")).bold()
        TrialChoices(labels: options.map { String($0.sunPct) + "%" }, selection: Binding(
            get: { options.firstIndex { $0.sunPct == sun } ?? 0 },
            set: { i in if options.indices.contains(i) { sun = options[i].sunPct } }
        ))
        Text(goalText("Opwek ", "Generation ") + amount(s.generationKwh)
             + goalText(" · naar huis ", " · home ") + amount(s.homeKwh)
             + goalText(" · naar thuisaccu ", " · home battery ") + amount(s.batteryKwh)).font(.footnote)
        if sun != 100 {
            Text(goalText("Rekenvoorbeeld. Het opgeslagen plan blijft gelijk.", "What-if only. The saved plan stays unchanged."))
            Button(goalText("Terug naar het vaste plan","Back to saved plan")) { sun = 100 }
        }
    }
}

private struct TrialReward: View {
    let bill: CarComparison.Receipt?
    private func euros(_ cents: Double) -> String { (cents / 100).formatted(.currency(code: "EUR")) }
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Joulo · ERE").bold()
            if let fee = bill?.fee {
                LabeledContent(goalText("Geschatte vergoeding","Estimated reward"), value: euros(Double(fee)))
                if let cost = bill?.cost {
                    LabeledContent(goalText("Netto laadkosten","Net charging cost"), value: euros(Double(cost) - Double(fee)))
                }
                Text(goalText("Alleen voor de echte laadbeurt. Staat los van de vergelijking.",
                              "Actual charge only. Separate from the comparison.")).foregroundStyle(.secondary)
            } else if bill?.state == "mismatch" || bill?.state == "ambiguous" {
                Text(goalText("Registratie wijkt af.","Records disagree."))
            } else {
                Text(goalText("Nog geen bevestigde vergoeding.","No confirmed reward yet."))
            }
        }.font(.footnote).padding(12).background(.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 14))
    }
}

private struct RideHouseView: View {
    let window: CarJourney.Window
    let theme: EMSTheme
    @State private var detail: EnergyFlow.Channel?
    @AppStorage("energy.motion") private var motion = true
    var body: some View {
        HomeScene(power: EnergyFlow(window: window), date: ISOTimestamp.parse(window.start) ?? Date(),
                  sky: nil, theme: theme, motion: motion, live: false,
                  detail: $detail, playing: .constant(false))
            .frame(maxWidth: 420)
    }
}

private struct RideCurve: View {
    let option: CarJourney.Option
    let soc: Double
    let zone: TimeZone
    @Binding var selection: String

    private var moments: [CarJourney.Window?] {
        let windows = option.windows
        let index = windows.firstIndex { $0.id == selection } ?? (selection == "departure" ? windows.count-1 : 0)
        let start = max(0, min(index - 1, windows.count - 4))
        var points = [nil] + windows.dropFirst(start).prefix(3).map { Optional($0) }
        if windows.count > 3 { points.append(windows.last) }
        return points
    }

    private func tick(_ moment: CarJourney.Window?) -> String {
        guard let moment, let date = ISOTimestamp.parse(moment.end) else { return goalText("Nu","Now") }
        return date.formatted(Date.FormatStyle(timeZone: zone).weekday(.abbreviated).hour().minute())
    }

    var body: some View {
        let points = moments
        let low = min(soc,90)
        let range = max(10, (points.last.flatMap { $0 }?.endPct ?? soc) - low)
        let levels = points.map { 52 - 42 * (($0?.endPct ?? soc)-low)/range }
        let active = selection == "departure" ? option.windows.last?.id : option.windows.first { $0.id == selection }?.id
        HStack(alignment: .top, spacing: 0) {
            ForEach(points.indices, id: \.self) { i in
                let moment = points[i]
                let chosen = active == moment?.id
                Button {
                    selection = moment?.id ?? "now"
                } label: {
                    VStack(spacing: 3) {
                        Color.clear.frame(height: 60)
                        Text(tick(moment)).font(.caption).foregroundStyle(.secondary)
                        Text(EnergyFlow.batteryPercent(moment?.endPct ?? soc)).font(.subheadline.bold())
                    }.frame(maxWidth: .infinity).padding(.bottom, 6)
                    .background(.tint.opacity(chosen ? 0.13 : 0), in: RoundedRectangle(cornerRadius: 12))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(chosen ? .isSelected : [])
            }
        }
        .overlay(alignment: .top) {
            Canvas { ctx,size in
                var path = Path()
                for (i,y) in levels.enumerated() {
                    let p = CGPoint(x: size.width * (Double(i)+0.5) / Double(levels.count), y: y)
                    if i == 0 { path.move(to:p) } else { path.addLine(to:p) }
                    let radius: Double = active == points[i]?.id ? 6 : 3.5
                    ctx.fill(Path(ellipseIn: CGRect(x:p.x-radius,y:y-radius,width:radius*2,height:radius*2)),with:.color(.accentColor))
                }
                ctx.stroke(path,with:.color(.accentColor),lineWidth:2)
            }.frame(height:60).allowsHitTesting(false)
        }
        .monospacedDigit()
    }
}

private struct RideWhatIf: View {
    let tibber: Bool
    let zone: TimeZone
    let window: CarJourney.Window?
    let deadline: Date?
    @Binding var scenario: RideScenario
    @Binding var selection: String
    private let sunshine = [0,50,100,125]
    private var days: [String] {
        var days = scenario.away
        if let date = window.flatMap({ ISOTimestamp.parse($0.start) }) {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier:"en_US_POSIX")
            formatter.timeZone = zone
            formatter.dateFormat = "yyyy-MM-dd"
            let key = formatter.string(from: date)
            if !days.contains(key) { days.append(key) }
        }
        return days
    }
    private var shifts: [Int] {
        guard let deadline else { return [0] }
        return [0, 60, 120].filter { $0 == 0 || deadline.timeIntervalSinceNow > Double($0 * 60) }
    }
    private func change(sun: Int, away: [String], earlier: Int? = nil) {
        let shift = earlier ?? scenario.earlier
        guard scenario.sun != sun || scenario.away != away || shift != scenario.earlier else { return }
        selection = "now"
        scenario = RideScenario(sun:sun, earlier:shift, away:away)
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Divider()
            Text(goalText("Wat als de zon verandert?", "What if the sunshine changes?")).font(.headline)
            TrialChoices(labels: [goalText("Geen","None"),goalText("Minder","Less"),
                                  goalText("Verwacht","Expected"),goalText("Meer","More")],
                         selection: Binding(get: { sunshine.firstIndex(of:scenario.sun) ?? 2 },
                                            set: { change(sun:sunshine[$0],away:scenario.away) }))
            Text(String(scenario.sun) + goalText("% van de voorspelde opwek","% of forecast generation")).font(.caption)
            if deadline != nil {
                let shifts = self.shifts
                if shifts.count > 1 {
                    Text(goalText("Eerder vertrekken?", "Leaving earlier?")).font(.headline)
                    TrialChoices(labels: shifts.map { $0 == 0 ? goalText("Volgens plan","As planned") :
                        "−" + String($0 / 60) + goalText(" uur"," h") },
                        selection: Binding(get: { shifts.firstIndex(of: scenario.earlier) ?? 0 },
                                           set: { change(sun: scenario.sun, away: scenario.away, earlier: shifts[$0]) }))
                    if scenario.earlier > 0, let deadline {
                        let shift = deadline.addingTimeInterval(-Double(scenario.earlier * 60))
                        Text(shift,format:Date.FormatStyle(timeZone:zone).weekday().hour().minute()).bold()
                        if tibber {
                            Text(goalText("Pas je echte vertrek aan in Tibber.","Change your actual departure in Tibber.")).font(.subheadline)
                        }
                    }
                    Text(goalText("Alleen een voorbeeld. Je vertrek blijft hetzelfde.",
                                  "Preview only. Your departure is unchanged.")).font(.caption)
                }
            }
            ForEach(days, id: \.self) { day in
                let absent = scenario.away.contains(day)
                Button(day + " · " + (absent ? goalText("Toch thuis","Restore availability") :
                                     goalText("Weg van 08:00 tot 18:00","Away from 08:00 to 18:00"))) {
                    change(sun:scenario.sun,away:absent ? scenario.away.filter { $0 != day } : scenario.away + [day])
                }.frame(minHeight: 44)
            }
            if scenario.active {
                Button(goalText("Herstel verwachting","Reset forecast")) { change(sun:100,away:[],earlier:0) }
            }
        }.font(.subheadline)
        .onChange(of: shifts, initial: true) { _, available in
            if !available.contains(scenario.earlier) {
                change(sun: scenario.sun, away: scenario.away, earlier: 0)
            }
        }
    }
}

private struct TrialHistoryList: View {
    let sessions: [CarComparison.Session]
    @Binding var selected: String?
    let time: (String) -> String
    let period: Int
    @State private var offset = 0

    private func outcome(_ row: CarComparison.Session) -> String {
        guard row.comparable, let actual = row.measuredEur, let plan = row.plannedEur else {
            return goalText("Niet meegeteld", "Excluded")
        }
        if actual == plan { return goalText("Gelijk", "Equal") }
        let amount = abs(actual - plan).formatted(.currency(code: "EUR"))
        return goalText("Simulatie · ", "Simulation · ") + amount + " · " + (actual > plan ? goalText("lager in het proefplan", "lower in the trial plan") : goalText("hoger in het proefplan", "higher in the trial plan"))
    }

    var body: some View {
        let start = offset < sessions.count ? offset : 0
        VStack(alignment: .leading, spacing: 6) {
            ForEach(sessions.dropFirst(start).prefix(4)) { row in
                Button { selected = row.id } label: {
                    LabeledContent(time(row.departure), value: outcome(row))
                        .frame(minHeight: 44).contentShape(Rectangle())
                }.buttonStyle(.plain)
                    .accessibilityIdentifier("trial.departure." + row.id)
            }
            if sessions.count > 4 {
                HStack {
                    Button(goalText("Nieuwer", "Newer")) { offset = start - 4 }.disabled(start == 0)
                    Spacer()
                    Text("\(start / 4 + 1) / \((sessions.count + 3) / 4)")
                    Spacer()
                    Button(goalText("Ouder", "Older")) { offset = start + 4 }.disabled(start + 4 >= sessions.count)
                }
            }
        }.font(.subheadline)
        .onChange(of: period) { _, _ in offset = 0 }
    }
}

private struct TrialPeriodPicker: View {
    @Binding var period: Int
    @Binding var selected: String?
    let cardDays: Int?
    private let choices = [7, 14, 28, 0]

    var body: some View {
        Picker(goalText("Vertrekken tonen", "Show departures"), selection: Binding(
            get: { period }, set: { period = $0; selected = "" }
        )) {
            ForEach(choices, id: \.self) { days in
                Text(days == 0 ? goalText("Archief", "Archive") : String(days) + goalText(" dagen", " days")).tag(days)
            }
        }
        .pickerStyle(.menu)
        .frame(minHeight: 44)
        .accessibilityIdentifier("trial.period")
        if let days = cardDays, days != period {
            Text(goalText("Alleen de lijst en het totaal hieronder veranderen. De kaart toont altijd de laatste ", "Only the list and total below change. The card always covers the last ") + String(days) + goalText(" dagen.", " days."))
                .font(.footnote).foregroundStyle(.secondary)
        }
        if period == 0 {
            Text(goalText("Ook eerdere installaties staan hier. Alleen de huidige installatie telt mee voor het totaal.",
                          "Includes older installations. Only the current installation counts towards totals."))
                .font(.footnote).foregroundStyle(.secondary)
        }
    }
}

private struct ChargingReviewView: View {
    @State private var expanded = false
    let report: CarComparison.Evaluation

    private func money(_ cents: Double) -> String {
        (cents / 100).formatted(.currency(code: "EUR"))
    }

    private var outcome: String {
        guard let measured = report.measuredCents, let planned = report.plannedCents else {
            return goalText("Nog geen kostenvergelijking", "No cost comparison yet")
        }
        let delta = Double(measured) - Double(planned)
        if delta == 0 { return goalText("Hetzelfde bedrag", "Same cost") }
        return money(abs(delta)) + (delta > 0
            ? goalText(" lager in het proefplan", " less in the trial plan")
            : goalText(" hoger in het proefplan", " more in the trial plan"))
    }

    var body: some View {
        Button {
            expanded.toggle()
        } label: {
            HStack {
                Text(goalText("Wat als EMS had geladen?", "What if EMS had charged?"))
                    .multilineTextAlignment(.leading)
                Spacer()
                Image(systemName: expanded ? "chevron.up" : "chevron.down").accessibilityHidden(true)
            }.frame(minHeight: 44).contentShape(Rectangle())
        }
        .buttonStyle(.borderless)
        .accessibilityValue(expanded ? goalText("Uitgeklapt", "Expanded") : goalText("Ingeklapt", "Collapsed"))
        .accessibilityIdentifier("car.chargingReview")
        if expanded {
            VStack(alignment: .leading, spacing: 10) {
                Text(goalText("Accustand in de laatste 15 minuten voor vertrek",
                              "Battery level in the last 15 minutes before departure")).bold()
                LabeledContent(goalText("Doel bevestigd", "Target confirmed"), value: String(report.confirmed))
                LabeledContent(goalText("Laatste meting onder doel", "Last reading below target"), value: String(report.below))
                LabeledContent(goalText("Onbekend", "Unknown"), value: String(report.unknown))
                Divider()
                Text(outcome).font(.headline)
                if let measured = report.measuredCents, let planned = report.plannedCents {
                    LabeledContent(goalText("Vertrekken vergeleken", "Departures compared"), value: String(report.compared))
                    LabeledContent(goalText("Gemeten", "Measured"), value: money(Double(measured)))
                    LabeledContent(goalText("EMS-proefplan", "EMS trial plan"), value: money(Double(planned)))
                    Text(goalText("Proefplan goedkoper bij ", "Trial cheaper for ") + String(report.cheaper)
                         + goalText(" · duurder bij ", " · more expensive for ") + String(report.dearer))
                    Text(goalText("Geschatte kosten voor het hele huis bij evenveel laden, zonder ERE. Het verschil is een simulatie.",
                                  "Estimated whole-home costs for equal charging volumes, excluding ERE. The difference is simulated."))
                }
                if !report.excluded.isEmpty {
                    Text(goalText("Buiten de kostenvergelijking", "Excluded from costs")).bold()
                    ForEach(report.excluded.keys.sorted(), id: \.self) { key in
                        Text(String(report.excluded[key] ?? 0) + " × " + comparisonReason(key))
                    }
                }
            }
            .font(.subheadline)
            .padding(.vertical, 8)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("car.chargingReview.details")
        }
    }
}

private struct TrialCaptureBanner: View {
    let capture: CarComparison.Capture
    let profile: CarComparison.Profile?
    let check: InstallationCheck?
    let open: () -> Void

    var body: some View {
        TimelineView(.periodic(from: .now, by: 10)) { clock in
            if let check, !check.isCurrent(at: clock.date) {
                Button(goalText("Installatiecheck vernieuwen", "Refresh installation check"), action: open)
                    .frame(minHeight: 44)
            } else {
                VStack(alignment: .leading, spacing: 5) {
                    Text(goalText(capture.summary.nl, capture.summary.en)).font(.subheadline.bold())
                    Text(goalText(capture.guide.nl, capture.guide.en))
                        .font(.footnote).foregroundStyle(.secondary)
                    if let profile {
                        TrialProgress(profile: profile, banner: true)
                    }
                    if let check {
                        Button(action: open) {
                            Label(goalText("Installatiecheck", "Installation check"), systemImage: "checklist")
                                .font(.subheadline.bold()).frame(minHeight: 44)
                        }
                        if let issue = check.items.first(where: { $0.status == "warn" && $0.id != "trial" })
                            ?? check.items.first(where: { $0.id == "balance" && check.circuitUnconfirmed == true }) {
                            Text(goalText(issue.summary.nl, issue.summary.en)).font(.footnote)
                        }
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
                .padding(12)
                .frame(maxWidth: 620, alignment: .leading)
                .background(.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 18))
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("car.capture")
            }
        }
    }
}

private struct TrialProgress: View {
    let profile: CarComparison.Profile
    var banner = false
    var body: some View {
        let p = profile
        ProgressView(value: Double(min(p.comparable, p.reviewMinimum)), total: Double(max(1, p.reviewMinimum))) {
            Text(goalText("Vergelijkbare vertrekken", "Comparable departures")
                 + " · " + String(p.comparable) + "/" + String(p.reviewMinimum))
                .font(.footnote.monospacedDigit())
        }
        .accessibilityIdentifier(banner ? "car.trial.departures" : "car.profile.departures")
    }
}

private struct ChargeProfileView: View {
    let profile: CarComparison.Profile

    private func power(_ watts: Double) -> String {
        (watts / 1000).formatted(.number.precision(.fractionLength(0...2))) + " kW"
    }

    var body: some View {
        let p = profile
        VStack(alignment: .leading, spacing: 10) {
            Text(p.learned ? goalText("Je eigen laadprofiel", "Your charging profile")
                 : goalText("We leren je auto kennen", "Learning about your car")).font(.headline)
            Text(String(p.days) + goalText(" dagen", " days") + " · " + String(p.sessions)
                 + goalText(" laadbeurten", " charger sessions") + " · " + p.sessionKwh.formatted() + " kWh")
            if let wall = p.wallKwh, let pack = p.packKwh, wall > 0 {
                Text(goalText("Voor je profiel", "For your profile") + " · " + wall.formatted()
                     + goalText(" kWh uit de laadpaal → circa ", " kWh from the charger → about ")
                     + pack.formatted() + goalText(" kWh in de accu", " kWh in the battery")).font(.footnote)
            }
            if p.scopeKnown == false {
                Text(goalText("EMS kan de auto en laadpaal nog niet aan dezelfde installatie koppelen. Controleer de installatiecheck.",
                              "EMS cannot yet match the car and charger to this installation. Open the installation check."))
            } else if p.sessions > 0 && p.departures == 0 {
                Text(goalText("Nog geen vertrek met een vooraf vastgelegd plan. Alleen zulke ritten tellen mee voor de vergelijking.",
                              "No departures with a plan saved before charging yet. Only those trips count towards the comparison."))
            }
            TrialProgress(profile: p)
            if p.departures > p.comparable {
                Text(String(p.departures - p.comparable) + goalText(" uitgesloten", " excluded"))
            }
            ProgressView(value: Double(min(p.samples,p.minimum)), total: Double(max(1,p.minimum))) {
                Text(goalText("Profielmetingen", "Profile readings") + " · "
                     + String(p.samples) + "/" + String(p.minimum))
                    .font(.footnote.monospacedDigit())
            }
            if let efficiency = p.efficiencyPct, let watts = p.activeW {
                LabeledContent(goalText("Geschat rendement", "Estimated efficiency"), value: efficiency.formatted() + "%")
                LabeledContent(goalText("Typisch vermogen", "Typical power"), value: power(watts))
            }
            if !p.learned {
                Text(goalText("Tot ", "Until ") + String(p.minimum)
                     + goalText(" bruikbare metingen gebruiken we je instellingen.", " usable readings, we use your settings."))
            }
            DisclosureGroup(goalText("Welke metingen tellen mee?", "Which readings count?")) {
                Text(goalText("Alleen vergelijkbare vertrekken met minimaal 10 procentpunt erbij en voldoende actieve laadtijd. We wegen het rendement naar geladen energie. Wachttijd telt niet mee voor het vermogen.",
                              "Only comparable departures with a gain of at least 10 percentage points and sufficient active charging time. Efficiency is energy-weighted. Power excludes idle time."))
                if let low = p.lowW, let high = p.highW {
                    Text(goalText("Medianen per laadbeurt", "Session medians") + " · " + power(low) + " – " + power(high))
                }
                Text(goalText("Een lage meting kan meerdere oorzaken hebben. De laadpaal bewaakt de aansluiting.",
                              "Low readings can have several causes. The charger manages load balancing."))
            }
            Text((p.review ? goalText("Genoeg gegevens voor evaluatie","Enough data for review")
                  : goalText("Nog aan het meten","Still collecting data"))).bold()
            if let report = p.evaluation, p.departures > 0 {
                ChargingReviewView(report: report)
            }
            Text(goalText("Tibber blijft sturen. EMS neemt het laden nooit automatisch over.",
                          "Tibber stays in control. EMS never takes over automatically."))
                .font(.footnote).foregroundStyle(.secondary)
        }
        .font(.subheadline)
        .padding(14)
        .background(.tint.opacity(0.06), in: RoundedRectangle(cornerRadius: 16))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("car.chargingProfile")
    }
}
