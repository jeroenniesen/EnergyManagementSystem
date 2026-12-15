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
//       toggle + four modes + the fixed-watts stepper), saved immediately via POST /api/settings;
//   (c) the weekly-minimum schedule (ev.schedule), rendered read-first with native rows, edited +
//       saved through the same immediate-save path;
//   (d) a compact detected-sessions history (GET /api/car/sessions) with an honest empty state.
// Sections (b)–(d) are backed by CarStore; (a) reads DashboardStore.
struct CarView: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(\.colorScheme) private var colorScheme
    let store: CarStore
    @Binding var dashboardDestination: CarDashboardDestination?
    @State private var editBatteryOnArrival = false
    @State private var editsNextTrip = false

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

    var body: some View {
        NavigationStack {
            ZStack {
                background
                DuoViewport(supportsTabletop: carPlan.enabled && carPlan.plan != nil) { layout in
                    let table = layout.table
                    VStack(spacing: table?.gap ?? 0) {
                        if let table, let plan = carPlan.plan {
                            ScrollView {
                                TripOverview(car: carPlan, plan: plan, theme: theme).padding(16)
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
                                panes {
                                    chargingPlan(showTrip: table == nil).frame(width: columns?.leading)
                                    chargingSettings.frame(width: columns?.trailing)
                                }
                                .padding(.vertical, 16)
                            }
                            .onChange(of: dashboardDestination, initial: true) { _, destination in
                                guard let destination else { return }
                                if destination == .battery { editBatteryOnArrival = true }
                                proxy.scrollTo(destination == .battery ? CarDashboardDestination.plan : destination, anchor: .top)
                                dashboardDestination = nil
                            }
                        }
                        .frame(height: table?.bottom)
                    }
                }
            }
            .emsDemoBanner()
            .navigationTitle("Car")
            .navigationBarTitleDisplayMode(.inline)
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

    private func chargingPlan(showTrip: Bool) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            if carPlan.enabled {
                if showTrip, let plan = carPlan.plan {
                    TripOverview(car: carPlan, plan: plan, theme: theme)
                }
                CarPanel(
                    carPlan: carPlan, theme: theme,
                    showBatteryEditorOnArrival: $editBatteryOnArrival
                )
                    .accessibilityIdentifier("car.tab.content")
                    .id(CarDashboardDestination.plan)
                if carPlan.nextTripSupported == true, carPlan.soc?.stale == false,
                   dashboardStore.client != nil, dashboardStore.connectionRoute != .away {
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

    private var chargingSettings: some View {
        VStack(alignment: .leading, spacing: 16) {
            if carPlan.canOperate == false {
                Label("Read-only access", systemImage: "eye")
            }
            if dashboardStore.connectionRoute == .away {
                Label(LocalizedStringKey(RemoteAccessFailure.notAvailableAway.messageKey),
                      systemImage: "lock")
                    .font(.footnote)
                    .id(CarDashboardDestination.schedule)
            } else {
                Group {
                    CarModeCard(store: store, houseLoadW: houseLoadW, theme: theme)
                    CarScheduleCard(store: store, theme: theme)
                        .id(CarDashboardDestination.schedule)
                }
                .disabled(carPlan.canOperate == false)
            }
            CarSessionsCard(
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

// Shown as the hero when the EV feature is off — honest, and points at where to enable it.
private struct CarChargingOffCard: View {
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Car charging", systemImage: "bolt.car.fill")
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))
            Text("Car charging is off. Turn it on in the web app's Settings → Car to get a cheapest-time-to-charge plan here.")
                .font(.footnote)
                .foregroundStyle(themeColor(theme.muted))
                .fixedSize(horizontal: false, vertical: true)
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
                .accessibilityLabel("Special battery behaviour while the car charges")
            }

            Text(store.mode.holdEnabled
                ? "The battery follows the mode you pick below whenever the car is charging."
                : "Off — the planner runs exactly as with no car; the battery is untouched. Turn "
                    + "this on to apply the mode you pick below.")
                .font(.footnote)
                .foregroundStyle(themeColor(theme.muted))
                .fixedSize(horizontal: false, vertical: true)

            VStack(spacing: 8) {
                ForEach(CarChargingMode.allCases, id: \.self) { mode in
                    CarModeRow(
                        mode: mode,
                        selected: store.mode.mode == mode,
                        detail: detail(for: mode),
                        theme: theme
                    ) {
                        Task { await store.setMode(mode) }
                    }

                    if store.mode.mode == mode, mode == .staticDischarge {
                        wattsStepper
                    }
                }
            }
            .disabled(!store.mode.holdEnabled)
            .opacity(store.mode.holdEnabled ? 1 : 0.5)

            saveStatus
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .carCardBackground(theme)
    }

    private var wattsStepper: some View {
        VStack(alignment: .leading, spacing: 4) {
            Stepper(
                value: Binding(
                    get: { store.mode.dischargeW },
                    set: { next in Task { await store.setDischargeW(next) } }
                ),
                in: CarModeSettings.minW ... CarModeSettings.maxW,
                step: CarModeSettings.stepW
            ) {
                HStack {
                    Text("Discharge power")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(themeColor(theme.text))
                    Spacer(minLength: 8)
                    Text("\(store.mode.dischargeW) W")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(themeColor(theme.accent))
                }
            }
            if let houseLoadW, Double(store.mode.dischargeW) > houseLoadW {
                Text("Above your home's usual draw — the extra feeds the car from the battery, which is your choice.")
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.amber))
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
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

    private func detail(for mode: CarChargingMode) -> String {
        // static_discharge's live wattage is already in the stepper; keep its row copy generic.
        mode == .matchHomeLoad ? mode.detail(houseLoadW: houseLoadW) : mode.detail(houseLoadW: nil)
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
                    Text(mode.title)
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
        .accessibilityLabel(mode.title)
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
        let count = store.schedule.enabledDayCount
        if count == 0 {
            return "No days set. Turn on a day to have EMS reach that charge by your ready-by time."
        }
        return "EMS reaches each enabled day's minimum charge by its ready-by time. "
            + "\(count) day\(count == 1 ? "" : "s") on."
    }
}

private struct CarScheduleRow: View {
    let store: CarStore
    let day: String
    let theme: EMSTheme

    private var value: CarScheduleDay { store.schedule[day] }

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                Text(CarSchedule.dayLabel[day] ?? day.capitalized)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(themeColor(value.enabled ? theme.text : theme.muted))
                Spacer(minLength: 8)
                Toggle("", isOn: Binding(
                    get: { value.enabled },
                    set: { next in Task { await store.updateScheduleDay(day) { $0.enabled = next } } }
                ))
                .labelsHidden()
                .tint(themeColor(theme.accent))
                .accessibilityLabel("Enable \(CarSchedule.dayLabel[day] ?? day)")
            }

            if value.enabled {
                Stepper(
                    value: Binding(
                        get: { value.minPct },
                        set: { next in Task { await store.updateScheduleDay(day) { $0.minPct = next } } }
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
                            Task { await store.updateScheduleDay(day) { $0.readyBy = hhmm } }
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
                        CarSessionRow(session: session, theme: theme)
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
        guard let start = ISOTimestamp.parse(session.start) else { return "Charging session" }
        let startLabel = start.formatted(.dateTime.weekday(.abbreviated).hour().minute())
        if let end = ISOTimestamp.parse(session.end) {
            return "\(startLabel)–\(end.formatted(.dateTime.hour().minute()))"
        }
        return startLabel
    }

    private var stats: String {
        let kwh = session.kwh.formatted(.number.precision(.fractionLength(0 ... 1)))
        let avg = session.avgKw.formatted(.number.precision(.fractionLength(0 ... 1)))
        return "\(kwh) kWh · avg \(avg) kW"
    }
}

// Shared card chrome, matching the dashboard panels.
private extension View {
    func carCardBackground(_ theme: EMSTheme) -> some View {
        self
            .background(themeColor(theme.panel))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(theme.line), lineWidth: 1)
            }
    }
}

private struct CarNextTripEditor: View {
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
                        Button("Preview charging plan") { Task { await update(.preview) } }
                    } footer: {
                        Text("This changes the advice for one day. EMS advises when to charge and does not operate the charger.")
                    }
                    .disabled(isWorking || didSave)

                    if let deadline {
                        Section("Expected result") {
                            DepartureEstimate(goal: deadline, theme: colorScheme == .dark ? .dark : .light, showRisk: false)
                            if deadline.feasible == false {
                                Label("This target is out of reach. Choose a later departure or a lower target.", systemImage: "exclamationmark.triangle")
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

private struct TripOverview: View {
    let car: CarPlanSnapshot
    let plan: CarPlanBody
    let theme: EMSTheme
    @Environment(DashboardStore.self) private var dashboard
    private var zone: TimeZone { car.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let goal = plan.deadlines.first, let date = goal.readyBy.flatMap(ISOTimestamp.parse) {
                Label("Next departure", systemImage: "car.fill").font(.headline)
                Text(date.formatted(Date.FormatStyle(timeZone: zone).weekday(.wide).hour().minute()))
                    .font(.title2.bold())
                if car.soc?.stale == true {
                    Text("Update the battery level first.")
                } else {
                    DepartureEstimate(goal: goal, theme: theme)
                }
            }
            if let start = plan.windows.first?.start.flatMap(ISOTimestamp.parse) {
                let origin = dashboard.demoSessionActive ? (dashboard.snapshot?.generatedAt ?? start) : Date()
                let horizon = origin.addingTimeInterval(48 * 3600)
                Text("Charging advice · 48 hours").font(.subheadline.bold())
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
            Text("Local time at home. EMS advises and does not start the charger.").font(.footnote)
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel), in: RoundedRectangle(cornerRadius: 16))
        .accessibilityIdentifier("car.trip")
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
            estimate("Projected at departure", pct.formatted() + "%")
            if let target = goal.minPct { estimate("Target", target.formatted() + "%") }
        }
        if showRisk && goal.feasible == false {
            Label("Target unreachable", systemImage: "exclamationmark.triangle")
                .foregroundStyle(themeColor(theme.amber))
        } else if showRisk && (goal.pendingKwh ?? 0) > 0 {
            Text("Not fully scheduled").foregroundStyle(themeColor(theme.amber))
        }
        if let cost = goal.costEur {
            estimate("Planned costs until departure", cost.formatted(.currency(code: "EUR")))
        }
        if let share = goal.solarOverlapPct {
            Text("\(share)% of charging intervals overlap expected surplus solar.").font(.footnote)
        }
    }
}
