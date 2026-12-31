import SwiftUI
import Charts
import UserNotifications
import Accessibility
import EMSControlCore

/// Build snapshot-heavy views in their own SwiftUI body. Inlining their values
/// into every layout branch exhausted the main thread stack on a cold launch.
private struct DashboardPanel<Content: View>: View {
    @ViewBuilder let content: () -> Content

    var body: some View { content() }
}

struct DashboardView: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(NotificationRouter.self) private var notificationRouter
    @State private var path: [Route] = []
    @State private var presentedRevision = 0
    @State private var washNotificationText: String?
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    let notificationsStore: NotificationsStore
    let openSavings: (InsightsPeriod) -> Void
    let openCar: (CarDashboardDestination) -> Void
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showsSettings = false
    @State private var isDuoCover = false
    @State private var selectedPlanDate: Date?
    @AppStorage("ems.dashboard.myDay.v1") private var dayOrder = ""
    @State private var energyPlaying = false
    @State private var revealHouse = 0
    @State private var editingDay = false
    @State private var guidePresented = false
    // A timeline tap shows the explanation below the rows. The chart and the
    // explicit house link show it with the illustration instead.
    @State private var comparingSteps = false
    @State private var energyTime: Date?
    @State private var energyChannel: EnergyFlow.Channel?
    @State private var energyFrames: [EnergyFlow.Frame] = []
    @State private var energyExpanded = false
    @State private var showsDayPath = false
    @State private var showsBatteryControl = false
    @State private var skyTimes: SkyTimes?
    @State private var moment: DailyMoment?
    @State private var momentFetchedAt: Date?
    @State private var chargeNowSet = false

    private var decisionsAtHome: Bool { DayLayout(dayOrder).decisionsAtHome }
    private var preview: EnergyFlow.Frame? {
        guard let energyTime else { return nil }
        return energyFrames.first { $0.time == energyTime }
    }

    private enum Route: Hashable {
        case plan, notifications, system, washTip
        case priceHour(String?)
        case incident(String)
    }

    private var theme: EMSTheme { colorScheme == .dark ? .dark : .light }

    var body: some View {
        // Read both selections before the layout branch. The compact view only needs
        // their bindings, but the first wide render must see their latest values.
        let channel = energyChannel
        let time = energyTime
        NavigationStack(path: $path) {
            DuoViewport(supportsColumns: !dashboardStore.failureState.showUnreachableBanner) { layout in
                if let snapshot = dashboardStore.snapshot {
                    ScrollViewReader { reader in
                        dashboard(snapshot, layout: layout, channel: channel, time: time)
                            .onChange(of: revealHouse) {
                                withAnimation(EMSMotion.disclosure(reduceMotion)) {
                                    reader.scrollTo("dashboard.house", anchor: .top)
                                }
                            }
                    }
                }
            }
            .onChange(of: dashboardStore.snapshot?.energyStory, initial: true) { _, story in
                let previous = preview
                energyFrames = story.map(EnergyFlow.frames) ?? []
                // A forecast that has become a measurement is a different observation.
                if let previous, preview?.measured != previous.measured || preview?.action != previous.action {
                    energyPlaying = false
                    energyTime = nil
                }
            }
            .onChange(of: dashboardStore.isStale) {
                if dashboardStore.isStale {
                    energyPlaying = false
                    energyTime = nil
                }
            }
            .onDuoCoverChange { isDuoCover = $0 }
            // The band's sky follows the sun at home; away (or on an older server) the clock.
            .task(id: dashboardStore.client == nil) {
                skyTimes = try? await dashboardStore.client?.fetchSky()
            }
            // A charge-now lives apart from /api/override, so the pill reads it after each refresh.
            .task(id: dashboardStore.snapshot?.generatedAt) {
                guard let client = dashboardStore.client else { return }
                if let state = try? await client.fetchMustCharge() {
                    chargeNowSet = state.hasRequest
                }
                // Ask at most once per price slot (15 minutes), and again as soon as a new slot has
                // begun, so a negative-price card never outlives its slot.
                let slot: TimeInterval = 15 * 60
                let newSlot = momentFetchedAt.map {
                    floor($0.timeIntervalSince1970 / slot) != floor(Date().timeIntervalSince1970 / slot)
                } ?? true
                if newSlot {
                    moment = try? await client.fetchMoment()
                    momentFetchedAt = Date()
                    // Current cloud cover belongs to the live house only.
                    skyTimes = try? await client.fetchSky()
                }
            }
            .background(themeColor(theme.background).ignoresSafeArea())
            .emsDemoBanner()
            .navigationTitle("Today")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItemGroup(placement: .topBarTrailing) {
                    NavigationLink(value: Route.notifications) {
                        Image(systemName: "bell")
                            .overlay(alignment: .topTrailing) {
                                if notificationsStore.unread > 0 {
                                    Circle()
                                        .fill(Color.red)
                                        .frame(width: 8, height: 8)
                                        .offset(x: 4, y: -3)
                                        .accessibilityHidden(true)
                                }
                            }
                    }
                    .accessibilityLabel("Notifications")
                    .accessibilityValue(notificationsStore.unread > 0
                        ? String(localized: "\(notificationsStore.unread) unread") : "")
                    .accessibilityIdentifier("dashboard.notifications")
                    Button {
                        showsSettings = true
                    } label: {
                        Label("Settings", systemImage: "gearshape")
                    }
                    .accessibilityIdentifier("dashboard.settings")
                }
            }
            .sheet(isPresented: $guidePresented) {
                HomeGuide(manual: dashboardStore.snapshot?.decision.overrideActive == true || chargeNowSet) {
                    guidePresented = false
                    openCar(.plan)
                }
            }
            .sheet(isPresented: $showsSettings) {
                SettingsView(showsSignOut: true)
                    .environment(\.openLinkedCar, LinkedCarAction {
                        showsSettings = false
                        openCar(.plan)
                    })
            }
            .onChange(of: showsBatteryControl) {
                if showsBatteryControl {
                    energyPlaying = false
                    energyTime = nil
                }
            }
            .sheet(isPresented: $showsBatteryControl) {
                if let client = dashboardStore.client {
                    BatteryControlSheet(
                        client: client,
                        watchOnly: dashboardStore.snapshot?.status.writingState != .live
                    ) {
                        Task { await dashboardStore.refresh() }
                    }
                }
            }
            .navigationDestination(for: Route.self) { route in
                switch route {
                case .plan:
                    if let snapshot = dashboardStore.snapshot {
                        BatteryPlanDetailView(
                            snapshot: snapshot, prices: dashboardStore.priceOverview, theme: theme,
                            isOffline: dashboardStore.failureState.showUnreachableBanner,
                            lastContact: dashboardStore.lastUpdatedAt, selectedDate: $selectedPlanDate
                        )
                    }
                case .notifications:
                    NotificationsListView(
                        store: notificationsStore,
                        systemAlerts: dashboardStore.failureState.hideServerAlerts
                            ? [] : dashboardStore.snapshot?.alerts.alerts ?? []
                    )
                case let .priceHour(body):
                    PriceHourDetail(store: notificationsStore, bodyText: body)
                case .washTip:
                    WashAdviceView(notification: washNotificationText, theme: theme)
                case let .incident(key):
                    IncidentDetailView(key: key, store: notificationsStore)
                case .system:
                    if let snapshot = dashboardStore.snapshot {
                        SystemDetailsView(
                            snapshot: snapshot, theme: theme,
                            lastContact: dashboardStore.lastUpdatedAt,
                            isOffline: dashboardStore.failureState.showUnreachableBanner
                        )
                    }
                }
            }
            .refreshable {
                await dashboardStore.refresh()
                async let finance: Void = dashboardStore.refreshMonthlyFinance()
                async let notifications: Void = notificationsStore.refresh()
                async let washTip: Void = dashboardStore.refreshWashAdvice()
                async let usage: Void = dashboardStore.refreshUsageToday()
                _ = await (finance, notifications, washTip, usage)
            }
            .task(id: scenePhase) {
                guard scenePhase == .active, dashboardStore.client != nil else { return }
                while !Task.isCancelled {
                    async let finance: Void = dashboardStore.refreshMonthlyFinance()
                    async let washTip: Void = dashboardStore.refreshWashAdvice()
                    async let usage: Void = dashboardStore.refreshUsageToday()
                    _ = await (finance, washTip, usage)
                    try? await Task.sleep(for: .seconds(300))
                }
            }
        }
        .onAppear(perform: openPushDestination)
        .onChange(of: notificationRouter.navigationRevision) { _, _ in openPushDestination() }
    }

    @ViewBuilder private func dashboard(_ snapshot: MobileDashboardSnapshot, layout: DuoLayout,
                                        channel: EnergyFlow.Channel?, time: Date?) -> some View {
        switch layout {
        case let .tabletop(table):
            // On a shallow upper pane, give the illustration all the available
            // height. Keep the status in the lower scroll view with its controls.
            let shallow = table.top < 344 || typeSize > .large
            let inset: CGFloat = shallow ? 6 : 12
            let reserved: CGFloat = shallow ? 44 : 168
            let width = min(460, max(260, (table.top - reserved) * 400 / 252))
            table.arrange {
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if !shallow {
                            if let alert = primaryAlert(in: snapshot) { alertPreview(alert) }
                            let soc = snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct
                            statusBand(snapshot, soc: soc, simulated: simulated(snapshot), showConnection: true)
                        }
                        energyView(snapshot, separate: true, part: .illustration, limit: width)
                    }
                    .dashboardCard(theme)
                    .padding(inset)
                }
            } lower: {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        if shallow, let alert = primaryAlert(in: snapshot) { alertPreview(alert) }
                        carAttention(snapshot)
                        currentState(snapshot, separateDetail: true, part: .timeline, showStatus: shallow)
                        selection(channel, time, snapshot)
                        if let change = snapshot.exportChange, change.isVisibleOnHome {
                            SalderingCard(change: change, theme: theme).dashboardCard(theme)
                        }
                        pairedCards(snapshot, showsHouse: false)
                        systemLink
                    }
                    .padding(16)
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("dashboard.duo.tabletop")
        case let .columns(columns):
            ScrollView {
                VStack(spacing: 16) {
                    // Keep the house and each column in separate view bodies. Building
                    // both column values here exhausts the Duo stack on a cold launch,
                    // even when the house in the leading column is hidden.
                    if decisionsAtHome {
                        DashboardPanel {
                            wideHouse(snapshot, columns: columns, channel: channel, time: time)
                        }
                    }
                    columns.arrange {
                        DashboardPanel {
                            VStack(alignment: .leading, spacing: 16) {
                                if !decisionsAtHome {
                                    houseStatus(snapshot, separateDetail: true)
                                } else if let change = snapshot.exportChange, change.isVisibleOnHome {
                                    SalderingCard(change: change, theme: theme).dashboardCard(theme)
                                }
                                priceNow
                                systemLink
                                dayGlance(snapshot, collapsible: energyFrames.count > 1)
                            }
                            .padding(.leading, 16)
                            .padding(.trailing, 8)
                        }
                    } trailing: {
                        DashboardPanel {
                            VStack(alignment: .leading, spacing: 14) {
                                if !decisionsAtHome { selection(channel, time, snapshot) }
                                momentCard
                                personalDay(snapshot, wide: true, section: decisionsAtHome ? .remaining : .all)
                                schedule(snapshot)
                            }
                            .padding(.leading, 8)
                            .padding(.trailing, 16)
                        }
                    }
                }
                .padding(.vertical, 12)
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("dashboard.duo.columns")
            }
        case .portrait:
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    houseStatus(snapshot, separateDetail: true, limit: 460)
                    selection(channel, time, snapshot)
                    pairedCards(snapshot)
                    systemLink
                }
                .frame(maxWidth: 760)
                .padding(16)
                .frame(maxWidth: .infinity)
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("dashboard.duo.portrait")
            }
        default:
            ScrollView { singleColumn(snapshot) }
        }
    }

    /// One continuous card. Only the background crosses the division.
    private func wideHouse(_ snapshot: MobileDashboardSnapshot, columns: DuoColumns,
                           channel: EnergyFlow.Channel?, time: Date?) -> some View {
        columns.arrange {
            VStack(alignment: .leading, spacing: 12) {
                if let alert = primaryAlert(in: snapshot) { alertPreview(alert) }
                currentState(snapshot, separateDetail: true, limit: 396, splitPlan: true)
            }
            .padding(.leading, 32).padding(.trailing, 16).padding(.vertical, 16)
        } trailing: {
            VStack(alignment: .leading, spacing: 8) {
                carAttention(snapshot)
                selection(channel, time, snapshot)
                if energyFrames.count > 1 {
                    FlowTimeBar(frames: energyFrames, goal: snapshot.batteryPlan.graph.chargeGoal, selected: energyTime) {
                        energyPlaying = false
                        comparingSteps = false
                        energyTime = $0
                    }
                }
                batteryTimeline(snapshot, wide: true, showsHouse: false)
                Divider()
                personalDay(snapshot, wide: true, section: .overview)
            }
            .padding(.leading, 16).padding(.trailing, 32).padding(.vertical, 12)
        }
        .background {
            let shape = RoundedRectangle(cornerRadius: 22, style: .continuous)
            HStack(spacing: 0) {
                LinearGradient(colors: [themeColor(theme.winter).opacity(0.17), .clear],
                               startPoint: .top, endPoint: .bottom)
                    .frame(width: columns.leading - 16 + columns.gap / 2)
                Divider()
                Color.clear
            }
            .background(themeColor(theme.panel))
            .clipShape(shape)
            .overlay { shape.strokeBorder(themeColor(theme.line), lineWidth: 1) }
            .padding(.horizontal, 16)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dashboard.duo.housePlan")
    }

    private func selection(_ channel: EnergyFlow.Channel?, _ time: Date?, _ snapshot: MobileDashboardSnapshot) -> some View {
        Group {
            if let channel {
                energySelection(channel, at: time, snapshot: snapshot)
                    .transition(.opacity.combined(with: .scale(scale: 0.98, anchor: .top)))
            }
        }
        .animation(EMSMotion.disclosure(reduceMotion), value: channel)
    }

    // A confirmed issue belongs before the timeline. Keep the existing route and show it only once.
    private func needsCarAttention(_ snapshot: MobileDashboardSnapshot) -> Bool {
        let car = snapshot.carPlan
        guard preview == nil, !dashboardStore.isStale, car.enabled, car.pausedForAway != true else { return false }
        switch car.departureState {
        case .plug, .check, .short: return true
        case .waiting: return car.tibberVehicle != nil || car.journey != nil
        default: return false
        }
    }

    @ViewBuilder private func carAttention(_ snapshot: MobileDashboardSnapshot) -> some View {
        if needsCarAttention(snapshot) {
            carLink(snapshot.carPlan, wide: true)
                .dashboardCard(theme)
                .overlay(alignment: .leading) {
                    Capsule().fill(themeColor(theme.warningText)).frame(width: 4).padding(.vertical, 16)
                }
        }
    }

    private func schedule(_ snapshot: MobileDashboardSnapshot) -> some View {
        VStack(spacing: 0) {
            if snapshot.carPlan.enabled && !needsCarAttention(snapshot) {
                carLink(snapshot.carPlan, wide: true)
                Divider().padding(.leading, 49)
            }
            planLink(snapshot, wide: true)
        }
        .dashboardGroup(theme)
    }

    private func batteryTimeline(_ snapshot: MobileDashboardSnapshot, wide: Bool = false, showsHouse: Bool = true) -> some View {
        DashboardPanel {
            BatteryTimeline(snapshot: snapshot, manual: snapshot.decision.overrideActive || chargeNowSet,
                            theme: theme, frames: energyFrames, selected: preview, wide: wide, embedded: decisionsAtHome,
                            sky: skyTimes, showHouse: showsHouse ? {
                comparingSteps = false
                if typeSize.isAccessibilitySize { energyExpanded = true }
                revealHouse += 1
            } : nil) { frame in
                energyPlaying = false
                comparingSteps = frame != nil
                energyTime = frame?.time
            }
        }
    }

    private func personalDay(_ snapshot: MobileDashboardSnapshot, wide: Bool = false,
                             paired: Bool = false, section: DaySection = .all, showsHouse: Bool = true) -> some View {
        DashboardPanel {
            MyDayView(snapshot: snapshot, manual: snapshot.decision.overrideActive || chargeNowSet, theme: theme,
                      paired: paired, section: section, editing: $editingDay, showGuide: { guidePresented = true }) {
                batteryTimeline(snapshot, showsHouse: showsHouse).dashboardCard(theme)
            } advice: {
                PersonalAdvice(data:dashboardStore.isStale ? nil : dashboardStore.priceOverview?.personalDay, theme:theme) {
                    washTip
                }
            } savings: {
                savingsSection(snapshot, wide: wide)
            } schedule: {
                if paired { schedule(snapshot) }
            }
        }
    }

    @ViewBuilder private func pairedCards(_ snapshot: MobileDashboardSnapshot, showsHouse: Bool = true) -> some View {
        momentCard
        personalDay(snapshot, wide: true, paired: true, showsHouse: showsHouse)
        priceNow
        dayGlance(snapshot, collapsible: energyFrames.count > 1)
    }

    private func singleColumn(_ snapshot: MobileDashboardSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            connectionStatus
            if dashboardStore.failureState.showUnreachableBanner {
                UnreachableFailureBanner(
                    lastUpdatedAt: dashboardStore.lastUpdatedAt,
                    theme: theme,
                    remoteFailure: dashboardStore.failureState.remoteFailure,
                    retry: { await dashboardStore.refresh() }
                )
                if let soc = snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct {
                    batteryReading(soc, lastKnown: true).dashboardCard(theme)
                }
            } else {
                houseStatus(snapshot)
                // Keep plan controls within reach when large text makes the cards much taller.
                if typeSize.isAccessibilitySize {
                    nextSection(snapshot)
                    if decisionsAtHome { batteryTimeline(snapshot).dashboardCard(theme) }
                }
                momentCard
                personalDay(snapshot)
                priceNow
                dayGlance(snapshot)
                if !typeSize.isAccessibilitySize { nextSection(snapshot) }
                systemLink
            }
        }
        .frame(maxWidth: 620)
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity)
    }

    @ViewBuilder private var connectionStatus: some View {
        if let route = dashboardStore.connectionRoute {
            Label(LocalizedStringKey(route.messageKey), systemImage: route == .home ? "house" : "location")
                .font(.caption.weight(.medium))
                .foregroundStyle(themeColor(theme.muted))
        }
    }

    @ViewBuilder private func houseStatus(_ snapshot: MobileDashboardSnapshot, separateDetail: Bool = false, limit: CGFloat? = nil) -> some View {
        if let alert = primaryAlert(in: snapshot) {
            alertPreview(alert)
        }
        carAttention(snapshot)
        currentState(snapshot, separateDetail: separateDetail, limit: limit)
        // Older servers omit this additive field.
        if let change = snapshot.exportChange, change.isVisibleOnHome {
            SalderingCard(change: change, theme: theme)
                .dashboardCard(theme)
        }
    }

    @ViewBuilder private var priceNow: some View {
        if !dashboardStore.demoSessionActive, let prices = dashboardStore.priceOverview {
            TimelineView(.everyMinute) { context in
                if let status = prices.status(at: context.date) {
                    PriceNowCard(status: status, now: context.date, theme: theme).dashboardCard(theme)
                }
            }
        }
    }

    private var washTip: some View {
        TimelineView(.everyMinute) { context in
            let advice = dashboardStore.washAdvice(at: context.date).advice
            if dashboardStore.demoSessionActive || advice != nil {
                Button {
                    washNotificationText = nil
                    path.append(.washTip)
                } label: {
                    if isDuoCover, !typeSize.isAccessibilitySize, case let .wait(start, end, _) = advice,
                       Calendar.current.isDate(start, inSameDayAs: end) {
                        let time = "\(start.formatted(date: .omitted, time: .shortened))–\(end.formatted(date: .omitted, time: .shortened))"
                        DashboardRow(symbol: "washer", title: LocalizedStringKey(time),
                                     subtitle: washTipHeadline(advice, at: context.date),
                                     eyebrow: "Advice for you")
                    } else if isDuoCover, !typeSize.isAccessibilitySize, dashboardStore.demoSessionActive, advice == nil {
                        DashboardRow(symbol: "washer", title: LocalizedStringKey(washTipSummary(nil)),
                                     subtitle: String(localized: "Wash or run the dishwasher"),
                                     eyebrow: "Advice for you")
                    } else {
                        DashboardRow(symbol: "washer",
                                     title: LocalizedStringKey(washTipHeadline(advice, at: context.date)),
                                     subtitle: washTipSummary(advice), eyebrow: "Advice for you")
                    }
                }
                .buttonStyle(.plain)
                .dashboardGroup(theme, tint: themeColor(theme.accent).opacity(0.10))
                .accessibilityIdentifier("dashboard.washTip")
            }
        }
    }

    @ViewBuilder private var momentCard: some View {
        if let moment, !dashboardStore.demoSessionActive {
            MomentCardView(moment: moment, phase: SkyPhase.at(Date(), sunrise: skyTimes?.sunrise.flatMap(ISOTimestamp.parse),
                                                              sunset: skyTimes?.sunset.flatMap(ISOTimestamp.parse)))
                .id(moment.kind) // a new kind later in the day starts un-hidden
        }
    }

    private var showDayPath: Bool {
        #if DEBUG && targetEnvironment(simulator)
        if ProcessInfo.processInfo.arguments.contains("-UITestDayPath") { return true }
        #endif
        return !dashboardStore.demoSessionActive
    }

    @ViewBuilder private func dayGlance(_ snapshot: MobileDashboardSnapshot, collapsible: Bool = false) -> some View {
        if showDayPath {
            TimelineView(.everyMinute) { context in
                let now = dashboardStore.demoSessionActive ? snapshot.generatedAt : context.date
                if let glance = DayGlance(snapshot: snapshot, prices: dashboardStore.priceOverview, now: now) {
                    let chart = NavigationLink(value: Route.plan) {
                        DayGlanceChart(glance: glance, theme: theme, insideDisclosure: collapsible)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("dashboard.dayGlance")
                    if collapsible {
                        DisclosureGroup(isExpanded: $showsDayPath) {
                            chart.padding(.top, 8)
                        } label: {
                            Label("Day path", systemImage: "chart.xyaxis.line")
                                .font(.headline)
                                .frame(minHeight: 36)
                        }
                        .dashboardCard(theme)
                    } else {
                        chart.dashboardCard(theme)
                    }
                }
            }
        }
    }

    private var systemLink: some View {
        NavigationLink(value: Route.system) {
            DashboardRow(symbol: "waveform.path.ecg", title: "System details")
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("dashboard.system")
        .dashboardGroup(theme)
    }

    private func washTipHeadline(_ advice: WashAdvice?, at now: Date) -> String {
        switch advice {
        case .startNow:
            return String(localized: "Wash or run the dishwasher now")
        case .wait(let start, _, _):
            return Calendar.current.isDate(start, inSameDayAs: now)
                ? String(localized: "Wash or run the dishwasher later today")
                : String(localized: "Wash or run the dishwasher tomorrow")
        case .flat:
            return String(localized: "Wash whenever suits you")
        case nil:
            return String(localized: "Wash or run the dishwasher later today")
        }
    }

    private func washTipSummary(_ advice: WashAdvice?) -> String {
        switch advice {
        case .startNow:
            return String(localized: "It won't get noticeably cheaper in the next 24 hours.")
        case let .wait(start, end, saving):
            let from = start.formatted(date: .omitted, time: .shortened)
            let to = end.formatted(date: .omitted, time: .shortened)
            if Calendar.current.isDate(start, inSameDayAs: end) {
                return String(localized: "\(from)–\(to) · About \(euro(saving)) cheaper")
            }
            let day = end.formatted(.dateTime.weekday(.abbreviated).hour().minute())
            return String(localized: "\(from)–\(day) · About \(euro(saving)) cheaper")
        case .flat:
            return String(localized: "Prices are close together.")
        case nil:
            return String(localized: "12:30–14:30")
        }
    }

    private func openPushDestination() {
        let revision = notificationRouter.navigationRevision
        guard revision > presentedRevision, let destination = notificationRouter.dashboardDestination else { return }
        presentedRevision = revision
        switch destination {
        case .home: path = []
        case let .priceHour(body): path = [.priceHour(body)]
        case .washTip:
            washNotificationText = notificationRouter.washNotificationText
            path = [.washTip]
        case let .incident(key): path = [.incident(key)]
        }
    }

    private func energySelection(_ channel: EnergyFlow.Channel, at time: Date?, snapshot: MobileDashboardSnapshot) -> some View {
        let frame = energyFrames.first { $0.time == time }
        let power = frame?.flow ?? EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
        return VStack(alignment: .leading, spacing: 12) {
            if let frame {
                let kind = frame.measured ? String(localized: "Recorded") : String(localized: "Forecast")
                Text(kind + " · " + frame.time.formatted(.dateTime.weekday(.abbreviated).hour().minute()))
                    .font(.caption)
            }
            EnergyDetail(channel: channel, power: power, theme: theme)
            switch channel {
            case .battery:
                NavigationLink("Battery plan", value: Route.plan)
            case .car:
                Button("Car") { openCar(.plan) }
            default:
                NavigationLink("System details", value: Route.system)
            }
        }
        .dashboardCard(theme)
    }

    private func simulated(_ snapshot: MobileDashboardSnapshot) -> Bool {
        dashboardStore.demoSessionActive || snapshot.isSimulatedServer || snapshot.status.devMode == "replay"
    }

    private func energyView(_ snapshot: MobileDashboardSnapshot, separate: Bool,
                            part: EnergyHomeView.Part, limit: CGFloat?, chartHere: Bool = true) -> some View {
        DashboardPanel {
            EnergyHomeView(part: part, illustrationLimit: limit, chartHere: chartHere, snapshot: snapshot, sky: skyTimes,
                           simulated: simulated(snapshot), demo: dashboardStore.demoSessionActive, theme: theme, separateDetail: separate,
                           frames: energyFrames, selected: Binding(get: { energyTime }, set: {
                               comparingSteps = false
                               energyTime = $0
                           }), detail: $energyChannel,
                           editGoal: openLiveControl, playing: $energyPlaying)
        }
    }

    private func batteryControls(_ snapshot: MobileDashboardSnapshot) -> some View {
        let soc = snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct
        let selected = preview
        let level = selected == nil ? soc : selected?.batteryLevel(goal: snapshot.batteryPlan.graph.chargeGoal)
        // The plan's promise only holds while the plan runs, not during a manual choice.
        let manual = snapshot.decision.overrideActive || chargeNowSet
        let liveCaption = manual ? nil : enoughCaption(snapshot.batteryPlan.enoughUntil)
        let ring = BatteryRingView(soc: level, reserve: snapshot.batteryPlan.reserveSocPct,
                                   caption: selected.map { $0.measured ? String(localized: "Recorded") : String(localized: "Forecast") }
                                       ?? liveCaption, liveCaption: liveCaption, theme: theme)
        return ViewThatFits(in: .horizontal) {
            if !typeSize.isAccessibilitySize {
                HStack(spacing: 10) {
                    ring
                    Spacer(minLength: 0)
                    availableControl(manual: manual)
                }
            }
            VStack(alignment: .leading, spacing: 10) {
                ring
                availableControl(manual: manual)
            }
        }
    }

    private func currentState(_ snapshot: MobileDashboardSnapshot, separateDetail: Bool,
                              part: EnergyHomeView.Part = .all, limit: CGFloat? = nil, showStatus: Bool = true,
                              splitPlan: Bool = false) -> some View {
        let soc = snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct
        let selected = preview
        return VStack(alignment: .leading, spacing: 12) {
            if !splitPlan { batteryControls(snapshot) }
            if showStatus {
                statusBand(snapshot, soc: soc, simulated: simulated(snapshot), showConnection: separateDetail, splitPlan: splitPlan)
            }
            let energy = energyView(snapshot, separate: separateDetail, part: part, limit: limit, chartHere: !splitPlan)
            if typeSize.isAccessibilitySize {
                DisclosureGroup("Energy flows", isExpanded: $energyExpanded) { energy }
                    .accessibilityIdentifier("dashboard.energyDisclosure")
            } else {
                energy
            }

            if splitPlan { batteryControls(snapshot) }
            if decisionsAtHome && !splitPlan && !typeSize.isAccessibilitySize {
                Divider()
                batteryTimeline(snapshot, wide: separateDetail, showsHouse: part != .timeline)
            }
            if !dashboardStore.isStale && (selected != nil || !decisionsAtHome) {
                HouseComparison(snapshot: snapshot, frames: energyFrames, selected: selected, theme: theme)
            }
            if !dashboardStore.demoSessionActive, let usage = dashboardStore.usageTodayIfCurrent(at: Date()),
               let parts = usage.parts {
                Divider().padding(.vertical, 3)
                UsageTodayView(total: usage.totalKwh, parts: parts, theme: theme)
            }
        }
        .padding(splitPlan ? 0 : 14)
        .background {
            if !splitPlan {
                let shape = RoundedRectangle(cornerRadius: 18, style: .continuous)
                shape.fill(themeColor(theme.panel))
                    .overlay {
                        LinearGradient(colors: [themeColor(theme.winter).opacity(0.13), .clear],
                                       startPoint: .top, endPoint: .center)
                            .clipShape(shape)
                    }
                    .shadow(color: .black.opacity(0.05), radius: 8, y: 3)
            }
        }
        .id("dashboard.house")
    }

    @ViewBuilder private func controlStatus(_ snapshot: MobileDashboardSnapshot, simulated: Bool) -> some View {
        if simulated {
            Label("Simulated server", systemImage: "play.rectangle")
        } else {
            switch snapshot.status.writingState {
            case .live: Label("Live control", systemImage: "checkmark.circle")
            case .starting: Label("Starting", systemImage: "clock")
            case .watching: Label("Watch-only", systemImage: "eye")
            }
        }
    }

    private func previewReason(_ frame: EnergyFlow.Frame, snapshot: MobileDashboardSnapshot) -> String {
        if let goal = snapshot.batteryPlan.graph.chargeGoal {
            if goal.begins == frame.time, goal.state == "planned", (frame.flow.battery ?? 0) > 0 {
                return String(localized: "EMS chose this time to reach your target within your price limit.")
            }
            if goal.due == frame.time || goal.expected == frame.time { return goal.statusText }
        }
        return plannedReason(action: frame.action, price: frame.price, now: snapshot.energyStory.currentPriceEurPerKwh)
    }

    private func statusBand(_ snapshot: MobileDashboardSnapshot, soc: Double?, simulated: Bool, showConnection: Bool, splitPlan: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if !dashboardStore.demoSessionActive {
                HStack(spacing: 12) {
                    Group {
                        if let preview, snapshot.status.writingState == .live, !simulated {
                            Label(preview.measured ? "Recorded" : "Forecast", systemImage: "clock")
                        } else {
                            controlStatus(snapshot, simulated: simulated)
                        }
                    }
                    .font(.subheadline.weight(.semibold))
                    if showConnection, dashboardStore.connectionRoute != nil {
                        Spacer(minLength: 0)
                        connectionStatus
                    }
                }
            }
            ZStack(alignment: .topLeading) {
                if preview == nil || comparingSteps {
                    currentHeadline(snapshot, soc: soc)
                        .opacity(preview == nil ? 1 : 0)
                        .accessibilityHidden(preview != nil)
                }
                if let preview {
                    if preview.measured, let watts = preview.flow.battery {
                        Text(recordedHeadline(watts))
                    } else {
                        Text(meterHeadline(preview.flow.battery))
                    }
                }
            }
            .font(.title2.weight(.bold))
            .accessibilityAddTraits(.isHeader)
            .fixedSize(horizontal: false, vertical: true)
            if !simulated, snapshot.status.writingState != .live,
               let reason = snapshot.status.dryRunReason, !reason.isEmpty {
                Text(ServerCopy.watchReason(cause: snapshot.status.dryRunCause, serverText: reason))
                    .font(.subheadline)
            } else if let preview, !comparingSteps {
                if !preview.measured && !splitPlan {
                    Text(previewReason(preview, snapshot: snapshot))
                        .font(.subheadline)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else if soc == nil {
                Text("band.waitingForBattery")
                    .font(.subheadline)
                    .opacity(preview == nil ? 1 : 0)
                    .accessibilityHidden(preview != nil)
            }
        }
        .foregroundStyle(themeColor(theme.text))
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dashboard.statusBand")
    }

    @ViewBuilder private func availableControl(manual: Bool) -> some View {
        if !dashboardStore.demoSessionActive, dashboardStore.client != nil {
            controlPill(manual: manual)
        }
        #if DEBUG && targetEnvironment(simulator)
        if dashboardStore.demoSessionActive, ProcessInfo.processInfo.arguments.contains("-UITestControlLabel") {
            controlPill(manual: manual).disabled(true)
        }
        #endif
    }

    private func openLiveControl() {
        energyPlaying = false
        energyTime = nil
        showsBatteryControl = true
    }

    private func controlPill(manual: Bool) -> some View {
        Button(action: openLiveControl) {
            let mode = Text(manual ? "control.pill.manual" : "control.pill.auto")
                .foregroundStyle(themeColor(theme.text))
            let action = Text("control.pill.action").foregroundStyle(themeColor(theme.accent))
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) {
                    BatteryTowerGlyph()
                        .stroke(themeColor(theme.text), style: StrokeStyle(lineWidth: 1.6, lineJoin: .round))
                        .frame(width: 10, height: 16)
                        .accessibilityHidden(true)
                    mode
                    Text(verbatim: "·").foregroundStyle(themeColor(theme.muted)).accessibilityHidden(true)
                    action
                }.fixedSize(horizontal: true, vertical: false)
                VStack(spacing: 3) { mode; action }.padding(.vertical, 8)
            }
            .font(.subheadline.weight(.semibold))
            .padding(.horizontal, 16)
            .frame(minHeight: 44)
            .contentShape(Capsule())
            .emsControlSurface(theme, interactive: true, emphasized: manual)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(manual ? Text("control.pill.a11y.manual") : Text("control.pill.a11y.auto"))
        .accessibilityIdentifier("dashboard.batteryControl")
    }

    /// "genoeg tot 07:00" / "genoeg tot morgen 07:00" / "genoeg voor vandaag".
    private func enoughCaption(_ enough: EnoughUntil?) -> String? {
        guard let enough else { return nil }
        if enough.kind == "horizon" { return String(localized: "ring.enough.horizon") }
        guard let at = ISOTimestamp.parse(enough.at) else { return nil }
        let time = at.formatted(date: .omitted, time: .shortened)
        let tomorrow = !Calendar.current.isDateInToday(at)
        switch (enough.kind, tomorrow) {
        case ("refill", false): return String(localized: "ring.enough.until \(time)")
        case ("refill", true): return String(localized: "ring.enough.untilTomorrow \(time)")
        case ("reserve", false): return String(localized: "ring.reserve.at \(time)")
        case ("reserve", true): return String(localized: "ring.reserve.atTomorrow \(time)")
        default: return nil
        }
    }

    private func currentHeadline(_ snapshot: MobileDashboardSnapshot, soc: Double?) -> Text {
        if dashboardStore.demoSessionActive {
            return Text("Your home is running on solar power")
        }
        guard soc != nil else { return Text("Waiting for a battery reading") }
        if snapshot.status.writingState == .starting {
            return Text("We're checking your home")
        }
        if let headline = snapshot.decision.homeState?.headline, !headline.isEmpty {
            if headline.localizedCaseInsensitiveContains("running the house") {
                return Text(meterHeadline(EnergyFlow(status: snapshot.status, freshness: snapshot.freshness).battery))
            }
            return Text(ServerCopy.headline(headline))
        }
        return Text("We're keeping an eye on your home")
    }

    private func batteryReading(_ soc: Double?, lastKnown: Bool) -> some View {
        let symbol = batterySymbol(for: soc)
        return VStack(alignment: .leading, spacing: 8) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Label(lastKnown ? "Last known battery level" : "Home battery", systemImage: symbol)
                        .fixedSize(horizontal: true, vertical: false)
                    Spacer()
                    Text(EnergyFlow.batteryPercent(soc)).font(.title2.weight(.semibold)).monospacedDigit()
                }
                VStack(alignment: .leading, spacing: 3) {
                    Label(lastKnown ? "Last known battery level" : "Home battery", systemImage: symbol)
                    Text(EnergyFlow.batteryPercent(soc)).font(.title2.weight(.semibold)).monospacedDigit()
                }
            }
            if let soc, !lastKnown {
                ProgressView(value: min(max(soc, 0), 100), total: 100)
                    .tint(themeColor(theme.accent))
                    .accessibilityHidden(true)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(lastKnown ? "Last known battery level" : "Home battery")
        .accessibilityValue(soc.map { EnergyFlow.batteryPercent($0) } ?? String(localized: "Unavailable"))
        .accessibilityIdentifier("dashboard.metric.battery")
    }

    private func batterySymbol(for charge: Double?) -> String {
        guard let charge, charge.isFinite else { return "questionmark.circle" }
        switch charge {
        case ..<12.5: return "battery.0percent"
        case ..<37.5: return "battery.25percent"
        case ..<62.5: return "battery.50percent"
        case ..<87.5: return "battery.75percent"
        default: return "battery.100percent"
        }
    }

    private func nextSection(_ snapshot: MobileDashboardSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Scheduled").font(.headline).accessibilityAddTraits(.isHeader)
            VStack(spacing: 0) {
                planLink(snapshot)
                if snapshot.carPlan.enabled && !needsCarAttention(snapshot) {
                    Divider().padding(.leading, 49)
                    carLink(snapshot.carPlan)
                }
            }
            .dashboardGroup(theme)
        }
    }

    private func planLink(_ snapshot: MobileDashboardSnapshot, wide: Bool = false) -> some View {
        NavigationLink(value: Route.plan) {
            DashboardRow(symbol: "battery.100percent.bolt", title: "Battery plan", subtitle: planSubtitle(snapshot))
                .frame(minHeight: wide ? 76 : nil)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("dashboard.plan")
    }

    private func carLink(_ car: CarPlanSnapshot, wide: Bool = false) -> some View {
        let stamp = car.journey?.recommended.readyBy ?? car.plan?.deadlines.first?.readyBy
        let departure = (wide || car.journey != nil) && car.pausedForAway != true && car.skipToday?.active != true && !dashboardStore.isStale
            ? stamp.flatMap(ISOTimestamp.parse) : nil
        let summary = carSummary(car, showsDeparture: departure != nil)
        let zone = car.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current
        return Button { openCar(summary.destination) } label: {
            if let departure {
                let time = departure.formatted(Date.FormatStyle(timeZone: zone).weekday(.wide).hour().minute())
                let target = car.journey.map { goalText(" · doel ", " · target ") + percent($0.recommended.targetPct) } ?? ""
                DashboardRow(symbol: "car", title: LocalizedStringKey(time + target), subtitle: summary.subtitle,
                             eyebrow: car.parallel?.declared == true && car.departureState != .check && car.departureState != .plug ? LocalizedStringKey(goalText("Tibber regelt het laden", "Tibber controls charging")) : "Next departure")
                    .frame(minHeight: 80)
                    .contentShape(Rectangle())
            } else {
                DashboardRow(symbol: "car", title: "Car charging", subtitle: summary.subtitle)
                    .frame(minHeight: wide ? 76 : nil)
                    .contentShape(Rectangle())
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("dashboard.car")
    }

    private func savingsSection(_ snapshot: MobileDashboardSnapshot, wide: Bool = false) -> some View {
        let monthlyFinance = dashboardStore.monthlyFinance
        let month = monthlyFinance?.totals.savedEur
        let value = month ?? snapshot.finance.totals.savedEur
        let finance = (month != nil ? monthlyFinance : snapshot.finance)
        let provisional = finance?.days.contains { $0.provisional == true } == true
            || (month == nil && snapshot.report.provisional == true)
        return Button {
            openSavings(month == nil ? .day : .month)
        } label: {
            DashboardRow(
                symbol: "eurosign",
                title: value == nil ? "Savings unavailable" : month == nil ? "Saved today" : "Saved this month",
                subtitle: value == nil ? String(localized: "Waiting for meter data and prices.")
                    : provisional ? String(localized: "Includes provisional data") : nil,
                value: value.map { euro($0) },
                prominentAmount: wide
            )
            .frame(minHeight: wide ? 80 : nil)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("dashboard.savings")
        .dashboardGroup(theme)
    }

    private func planSubtitle(_ snapshot: MobileDashboardSnapshot) -> String? {
        let plan = snapshot.batteryPlan
        guard plan != .empty else { return String(localized: "Waiting for planning data.") }
        if let goal = plan.graph.chargeGoal { return goal.titleText }
        switch plan.status {
        case "data_stale": return String(localized: "Waiting for fresh plan data")
        case "paused_safely": return String(localized: "Battery plan paused")
        case "behind_target": return String(localized: "Battery behind target")
        default: break
        }
        if plan.status == "needs_topup" {
            let now = dashboardStore.demoSessionActive
                ? ISOTimestamp.parse(plan.windowStart) ?? snapshot.generatedAt : snapshot.generatedAt
            let nextCharge = plan.graph.plannedActions
                .filter { $0.action == "grid_charge" || $0.action == "grid_charge_to_target" }
                .compactMap { ISOTimestamp.parse($0.start) }
                .filter { $0 >= now }.min()
            if let nextCharge {
                let time = nextCharge.formatted(.dateTime.weekday(.abbreviated).hour().minute())
                return String(localized: "Grid top-up starts \(time)")
            }
            return String(localized: "Grid top-up planned")
        }
        guard let target = plan.targetSocPct else {
            if plan.status == "on_track" || plan.status == "ahead" {
                return String(localized: "Battery plan is on track")
            }
            return nonEmpty(plan.summary)
        }
        if let deadline = plan.targetDeadline.flatMap(ISOTimestamp.parse) {
            return String(localized: "Target \(percent(target)) by \(deadline.formatted(.dateTime.hour().minute()))")
        }
        return String(localized: "Battery target \(percent(target))")
    }

    private func carSummary(_ plan: CarPlanSnapshot, showsDeparture: Bool) -> (subtitle: String, destination: CarDashboardDestination) {
        if dashboardStore.isStale { return (String(localized: "Waiting for fresh data."), .plan) }
        if plan.pausedForAway == true {
            return (String(localized: "away.carPaused"), .plan)
        }
        if plan.skipToday?.active == true {
            return (goalText("Laadadvies voor vandaag overgeslagen", "Charging advice skipped for today"), .plan)
        }
        if let source = plan.tibberVehicle, plan.departureState == .waiting {
            let waiting = ["waiting", "older", "offline", "limited", "current"].contains(source.status ?? "")
            return (waiting ? goalText("Wachten op Tibber", "Waiting for Tibber")
                            : goalText("Controleer je Tibber-koppeling", "Check your Tibber connection"), .battery)
        }
        if plan.needsAnchor == true {
            return (String(localized: "Update car battery level"), .battery)
        }
        if plan.needsSchedule == true {
            return (String(localized: "Set a car charging schedule"), .schedule)
        }
        if plan.soc?.stale == true {
            return (String(localized: "Update car battery level"), .battery)
        }
        if let headline = plan.departureHeadline {
            return (headline, .plan)
        }
        guard let chargingPlan = plan.plan, let deadline = chargingPlan.deadlines.first else {
            return (String(localized: "No charging plan yet."), .plan)
        }

        let targetDescription: String?
        if showsDeparture, let target = deadline.minPct {
            targetDescription = String(localized: "Target") + " " + percent(target)
        } else if let date = deadline.readyBy.flatMap(ISOTimestamp.parse), let target = deadline.minPct {
            let time = date.formatted(.dateTime.weekday(.abbreviated).hour().minute())
            targetDescription = String(localized: "Target \(percent(target)) by \(time)")
        } else {
            targetDescription = nil
        }

        let status: String?
        if deadline.alreadyMet == true {
            status = String(localized: "Car charging target met")
        } else if deadline.feasible == false || (deadline.shortfallKwh ?? 0) > 0.05 {
            status = String(localized: "Car may miss its charging target")
        } else if (deadline.pendingKwh ?? 0) > 0.05 {
            status = String(localized: "Waiting for charging prices")
        } else if chargingPlan.windows.isEmpty {
            status = String(localized: "No charging plan yet.")
        } else if plan.provisionalPrices == true {
            status = String(localized: "Provisional charging advice")
        } else {
            status = nil
        }

        let summary = [status, targetDescription].compactMap { $0 }.joined(separator: " · ")
        return (summary.isEmpty ? String(localized: "Car charging target") : summary, .plan)
    }

    private func primaryAlert(in snapshot: MobileDashboardSnapshot) -> DashboardAlert? {
        snapshot.alerts.alerts.first { $0.severity == "critical" }
            ?? snapshot.alerts.alerts.first { $0.severity == "warning" && nonEmpty($0.action) != nil }
    }

    private func alertPreview(_ alert: DashboardAlert) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Label(alert.severity == "critical" ? "Critical alert" : "Action needed",
                  systemImage: "exclamationmark.triangle")
                .font(.subheadline.weight(.semibold))
            Text(alert.message).font(.headline)
            if let explanation = nonEmpty(alert.emsDoing) ?? nonEmpty(alert.action) {
                Text(explanation).font(.subheadline)
            }
            NavigationLink(value: Route.incident(IncidentIdentity.family(alert.key) ?? alert.key)) {
                Text("View system alerts")
                    .font(.subheadline.weight(.semibold))
                    .frame(minHeight: 44, alignment: .leading)
            }
        }
        .dashboardCard(theme, tint: themeColor(alert.severity == "critical" ? theme.error : theme.amber).opacity(0.13))
        .accessibilityIdentifier("dashboard.primaryAlert")
    }
}

/// The daily moment (2026-12-14): one small, true thing a day, in the band's sky style. Hide it
/// for the day, or share it.
private struct MomentCardView: View {
    let moment: DailyMoment
    let phase: SkyPhase
    @State private var hidden = false

    /// The LOCAL day, so hiding at 00:30 lasts until the next local midnight.
    private var key: String {
        let day = Calendar.current.dateComponents([.year, .month, .day], from: Date())
        return "moment.dismissed.\(day.year ?? 0)-\(day.month ?? 0)-\(day.day ?? 0).\(moment.kind)"
    }

    private var title: String {
        moment.kind == "negative_price"
            ? String(localized: "You get paid to use power right now")
            : String(localized: "You slept on yesterday's sun")
    }

    private var bodyText: String {
        if moment.kind == "negative_price" {
            let value = moment.priceEurPerKwh ?? 0
            // Small negative prices need a third decimal, or they read as "€ -0,00".
            let digits = abs(value) < 0.01 ? 3 : 2
            let price = value.formatted(.currency(code: "EUR").precision(.fractionLength(digits)))
            return String(localized: "Power costs \(price) per kWh right now. Wash, charge or heat now if you can.")
        }
        let kwh = (moment.batteryKwh ?? 0).formatted(.number.precision(.fractionLength(1)))
        return String(localized: "Last night \(kwh) kWh came from the battery, filled by the sun. The grid barely helped.")
    }

    var body: some View {
        if !hidden && !UserDefaults.standard.bool(forKey: key)
            && (moment.kind == "negative_price" || moment.kind == "slept_on_sun") {
            VStack(alignment: .leading, spacing: 8) {
                Text(title).font(.headline)
                Text(bodyText).font(.subheadline).foregroundStyle(.white.opacity(0.85))
                HStack(spacing: 12) {
                    ShareLink(item: "\(title). \(bodyText)") {
                        Label("Share", systemImage: "square.and.arrow.up")
                    }
                    Button("Hide") {
                        UserDefaults.standard.set(true, forKey: key)
                        hidden = true
                    }
                }
                .font(.subheadline.weight(.semibold))
                .buttonStyle(.bordered)
                .tint(.white)
            }
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(
                LinearGradient(colors: [themeColor(phase.colors.top), themeColor(phase.colors.bottom)],
                               startPoint: .top, endPoint: .bottom),
                in: RoundedRectangle(cornerRadius: 16, style: .continuous)
            )
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("dashboard.moment")
        }
    }
}

/// The home battery as it stands in the hall: a tall tower of stacked modules. The same glyph as
/// the web's "battery-tower" icon, so both platforms use one sign for "your battery".
struct BatteryTowerGlyph: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path(roundedRect: rect, cornerRadius: rect.width * 0.2)
        let w = rect.width
        let h = rect.height
        path.move(to: CGPoint(x: rect.minX, y: rect.minY + h * 0.35))
        path.addLine(to: CGPoint(x: rect.maxX, y: rect.minY + h * 0.35))
        path.move(to: CGPoint(x: rect.minX, y: rect.minY + h * 0.675))
        path.addLine(to: CGPoint(x: rect.maxX, y: rect.minY + h * 0.675))
        path.move(to: CGPoint(x: rect.minX + w * 0.35, y: rect.minY + h * 0.175))
        path.addLine(to: CGPoint(x: rect.minX + w * 0.65, y: rect.minY + h * 0.175))
        return path
    }
}

/// The Dagbaan (dashboard redesign, 2026-12-14): the one day chart on Thuis, on every layout.
/// One chart language, the same as the web: cheap/dear hours as background bands, the battery as
/// a solid teal line (recorded strong, planned lighter), solar as a soft area, the reserve as the
/// only dashed line, and the plan as a solid ribbon that names itself in place. `nil` when there
/// is nothing to draw.
struct DayGlance {
    struct Point: Identifiable {
        let date: Date
        let soc: Double
        let recorded: Bool
        var id: String { "\(recorded)-\(date.timeIntervalSince1970)" }
    }

    struct Solar: Identifiable {
        let date: Date
        let share: Double // 0...1 of the day's peak
        var id: Date { date }
    }

    struct Run: Identifiable {
        let start: Date
        let end: Date
        let action: String
        var id: String { "\(start.timeIntervalSince1970)-\(action)" }
    }

    static let lookBack: TimeInterval = 4 * 60 * 60
    static let lookAhead: TimeInterval = 20 * 60 * 60
    static let slot: TimeInterval = 15 * 60

    let range: ClosedRange<Date>
    let bands: [PriceBandWindow]
    let soc: [Point]
    let goal: ChargeGoal?
    let solar: [Solar]
    let runs: [Run]
    let reserve: Double?
    let now: Date

    init?(snapshot: MobileDashboardSnapshot, prices: PriceOverview?, now: Date, window: ClosedRange<Date>? = nil) {
        let range = window ?? (now.addingTimeInterval(-Self.lookBack)...now.addingTimeInterval(Self.lookAhead))
        let story = snapshot.energyStory
        let bands = prices?.bandWindows(in: range) ?? []
        func points(_ slots: [StorySlot], recorded: Bool) -> [Point] {
            slots.compactMap { slot in
                guard let date = ISOTimestamp.parse(slot.start), range.contains(date),
                      let value = slot.socPct, value.isFinite else { return nil }
                return Point(date: date, soc: min(max(value, 0), 100), recorded: recorded)
            }
        }
        let goal = snapshot.batteryPlan.graph.chargeGoal
        self.goal = goal
        var forecast = points(story.slots, recorded: false)
        if let goal, !goal.points.isEmpty, let due = goal.due {
            let curve = goal.points.compactMap { point -> Point? in
                guard let date = ISOTimestamp.parse(point.ts), range.contains(date),
                      let level = point.socPct else { return nil }
                return Point(date: date, soc: level, recorded: false)
            }
            forecast = curve + forecast.filter { $0.date > due }
        }
        let soc = points(story.recent, recorded: true) + forecast
        let graph = snapshot.batteryPlan.graph
        // The detailed plan can cover more hours than the home preview.
        let sun = window != nil && !graph.solar.isEmpty
            ? graph.solar.map { ($0.ts, $0.forecastW) }
            : story.slots.map { ($0.start, $0.solarW) }
        let peak = sun.map { $0.1 }.max() ?? 0
        let solar: [Solar] = peak > 50 ? sun.compactMap { stamp, watts in
            guard let date = ISOTimestamp.parse(stamp), range.contains(date) else { return nil }
            return Solar(date: date, share: max(watts, 0) / peak)
        } : []
        var runs: [Run] = []
        func append(_ actionKey: String, from begin: Date, to finish: Date) {
            let start = max(begin, range.lowerBound)
            let end = min(finish, range.upperBound)
            guard end > start else { return }
            let action = Self.canonical(actionKey)
            if let last = runs.last, last.action == action, abs(last.end.timeIntervalSince(start)) < 1 {
                runs[runs.count - 1] = Run(start: last.start, end: end, action: action)
            } else {
                runs.append(Run(start: start, end: end, action: action))
            }
        }
        if window != nil && !graph.plannedActions.isEmpty {
            for block in graph.plannedActions {
                if let start = ISOTimestamp.parse(block.start), let end = ISOTimestamp.parse(block.end) {
                    append(block.action, from: start, to: end)
                }
            }
        } else {
            for slot in story.slots {
                guard let start = ISOTimestamp.parse(slot.start) else { continue }
                append(slot.action, from: start, to: start.addingTimeInterval(Self.slot))
            }
        }
        guard !bands.isEmpty || soc.count > 1 || (window != nil && (!runs.isEmpty || !solar.isEmpty)) else { return nil }
        self.range = range
        self.bands = bands
        self.soc = soc
        self.solar = solar
        self.runs = runs
        self.reserve = story.reserveSocPct
        self.now = now
    }

    /// The web's plan actions (planStoryModel.ts canonicalAction): full-speed export joins the
    /// amber discharge ribbon; unknown values are idle, never "hold".
    static func canonical(_ action: String) -> String {
        switch action {
        case "solar_charge", "grid_charge", "self_consume", "discharge", "hold": return action
        case "full_speed_discharge": return "discharge"
        default: return "idle"
        }
    }

    static func label(_ action: String) -> String {
        switch action {
        case "solar_charge": return String(localized: "Charging from solar")
        case "grid_charge": return String(localized: "Charging from the grid")
        case "self_consume": return String(localized: "Self-consumption")
        case "discharge": return String(localized: "Powering the house")
        case "hold": return String(localized: "Holding")
        default: return String(localized: "Idle")
        }
    }

    /// One spoken sentence for VoiceOver: where the battery goes and when the plan changes.
    var summary: String {
        var parts: [String] = []
        if let goal { parts.append(goal.titleText + ". " + goal.statusText) }
        if let first = soc.first(where: { !$0.recorded }), let last = soc.last {
            let from = EnergyFlow.batteryPercent(first.soc)
            let to = EnergyFlow.batteryPercent(last.soc)
            parts.append(String(localized: "Battery from \(from) to \(to)"))
        }
        let ahead = runs.filter { $0.end > now }
        for run in ahead.prefix(4) {
            let from = max(run.start, now).formatted(date: .omitted, time: .shortened)
            parts.append("\(Self.label(run.action)) \(String(localized: "from \(from)"))")
        }
        for band in bands where band.end > now {
            let from = band.start.formatted(date: .omitted, time: .shortened)
            let to = band.end.formatted(date: .omitted, time: .shortened)
            parts.append(band.tier == .cheap
                ? String(localized: "Cheap \(from)–\(to)")
                : String(localized: "Expensive \(from)–\(to)"))
        }
        return parts.joined(separator: ". ")
    }
}

/// Audio Graph for the Dagbaan: VoiceOver users can hear the battery line rise and fall.
private struct DayGlanceAudioGraph: AXChartDescriptorRepresentable {
    let glance: DayGlance

    func makeChartDescriptor() -> AXChartDescriptor {
        let start = glance.range.lowerBound
        let hours = glance.range.upperBound.timeIntervalSince(start) / 3600
        let xAxis = AXNumericDataAxisDescriptor(
            title: String(localized: "Time"),
            range: 0...hours,
            gridlinePositions: []
        ) { value in
            start.addingTimeInterval(value * 3600).formatted(date: .omitted, time: .shortened)
        }
        let yAxis = AXNumericDataAxisDescriptor(
            title: String(localized: "Battery"),
            range: 0...100,
            gridlinePositions: []
        ) { value in "\(Int(value.rounded()))%" }
        let points = glance.soc.map { point in
            AXDataPoint(x: point.date.timeIntervalSince(start) / 3600, y: point.soc)
        }
        let series = AXDataSeriesDescriptor(name: String(localized: "Battery"), isContinuous: true,
                                            dataPoints: points)
        return AXChartDescriptor(title: String(localized: "Day path"), summary: glance.summary,
                                 xAxis: xAxis, yAxis: yAxis, additionalAxes: [], series: [series])
    }
}

extension ChargeGoal {
    var statusText: String {
        switch state {
        case "met": return String(localized: "Target reached")
        case "limited", "shortfall": return String(localized: "This plan may fall short.")
        case "paused": return String(localized: "Plan paused")
        case "watch_only": return String(localized: "Advice only. EMS is not controlling the battery.")
        default:
            if let expected {
                return String(localized: "Expected around \(expected.formatted(date: .omitted, time: .shortened))")
            }
            return String(localized: "No estimate yet")
        }
    }

    var titleText: String {
        let when = due?.formatted(.dateTime.weekday(.abbreviated).hour().minute()) ?? "—"
        return String(localized: "Charge target \(Int(targetSocPct.rounded()))% · \(when)")
    }
}

struct NightlyCaption: View {
    let night: NightlyForecast

    private func time(_ iso: String) -> String {
        ISOTimestamp.parse(iso)?.formatted(date: .omitted, time: .shortened) ?? "—"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            let mode = night.mode == "safe" ? goalText("Extra reserve", "Extra reserve")
                : night.mode == "cheap" ? goalText("Goedkope stroom", "Cheap power")
                : goalText("Elke nacht vol", "Full every night")
            let title = mode + " · " + (night.targetPct ?? 100).formatted() + goalText("% om ", "% by ")
            Label(title + time(night.deadline), systemImage: "moon.fill").fontWeight(.semibold)
            if night.watchOnly { Text(goalText("Alleen advies", "Advice only")) }
            if let windows = night.windows, !windows.isEmpty {
                let times = windows.map { time($0.start) + "–" + time($0.end) }.joined(separator: ", ")
                Text(goalText("Gepland netladen · ", "Planned grid charging · ") + times)
            }
            if night.state == "pending" {
                Text(goalText("EMS wacht op de nachtprijzen om het goedkoopste laadmoment te kiezen.",
                              "EMS is waiting for overnight prices to pick the cheapest time to charge."))
            } else if night.state == "unavailable" {
                Text(goalText("EMS kan nu geen netlading plannen.", "EMS cannot plan grid charging right now."))
            } else if night.state == "limited", let pct = night.projectedPct {
                Text(goalText("Verwacht \(pct)% door beperkte tijd of laadlimieten.",
                              "Expected \(pct)% due to time or charging limits."))
            } else if night.state == "planned", night.windows?.isEmpty == true {
                Text(night.mode != nil ? goalText("Doel al bereikt", "Target already met")
                     : goalText("Naar verwachting al vol", "Expected to be full without grid charging"))
            }
        }
        .font(.footnote).monospacedDigit()
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityElement(children: .combine)
    }
}

struct GoalCaption: View {
    let goal: ChargeGoal
    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Label(goal.titleText, systemImage: "flag.fill").fontWeight(.semibold)
            if let start = goal.begins, goal.state == "planned" {
                Text("Charging from \(start.formatted(date: .omitted, time: .shortened))")
                    .foregroundStyle(.secondary)
            }
            Text(goal.statusText)
        }
        .font(.footnote).monospacedDigit()
        .accessibilityElement(children: .combine)
    }
}

private struct GoalMarks: ChartContent {
    let goal: ChargeGoal
    let range: ClosedRange<Date>
    let tint: Color

    var body: some ChartContent {
        if let due = goal.due, range.contains(due) {
            RuleMark(x: .value("Time", due), yStart: .value("Base", 0), yEnd: .value("Target", goal.targetSocPct))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3])).foregroundStyle(.secondary)
            PointMark(x: .value("Time", due), y: .value("Target", goal.targetSocPct))
                .symbol(.diamond).symbolSize(65).foregroundStyle(.primary)
        }
        if let start = goal.begins, range.contains(start),
           let level = goal.points.first(where: { $0.ts == goal.chargeStart })?.socPct {
            PointMark(x: .value("Time", start), y: .value("Charge", level))
                .symbolSize(30).foregroundStyle(tint)
        }
        if let ready = goal.expected, range.contains(ready) {
            PointMark(x: .value("Time", ready), y: .value("Charge", goal.targetSocPct))
                .symbolSize(24).foregroundStyle(tint)
        }
        if let first = goal.points.first.flatMap({ ISOTimestamp.parse($0.ts) }), let due = goal.due,
           first < range.upperBound, due > range.lowerBound {
            RuleMark(xStart: .value("Start", max(range.lowerBound, first)),
                     xEnd: .value("End", min(range.upperBound, due)),
                     y: .value("Target", goal.targetSocPct))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 4])).foregroundStyle(tint)
        }
    }
}

/// Both charts use the same price windows, solar scale and action strip.
private struct DayBackdrop: ChartContent {
    let glance: DayGlance
    let theme: EMSTheme

    var body: some ChartContent {
        ForEach(glance.bands) { band in
            RectangleMark(
                xStart: .value("Start", band.start),
                xEnd: .value("End", band.end),
                yStart: .value("Low", 0),
                yEnd: .value("High", 100)
            )
            .foregroundStyle(color(band.tier).opacity(0.16))
        }
        ForEach(glance.solar) { point in
            AreaMark(x: .value("Time", point.date),
                     yStart: .value("Base", 0),
                     yEnd: .value("Solar", point.share * 38))
                .foregroundStyle(themeColor(theme.amber).opacity(0.22))
                .interpolationMethod(.monotone)
        }
    }

    private func color(_ tier: PriceNowStatus.Tier) -> Color {
        tier == .cheap ? themeColor(theme.priceCheap) : themeColor(theme.priceExpensive)
    }
}

private struct DayRibbon: ChartContent {
    let glance: DayGlance
    let theme: EMSTheme

    // The plan ribbon lives under the battery scale: y -30...-6 of a -34...100 domain.
    static let ribbonLow = -30.0
    private static let ribbonHigh = -6.0
    private static let labelMinimum: TimeInterval = 3 * 60 * 60

    var body: some ChartContent {
        ForEach(glance.runs) { run in
            RectangleMark(
                xStart: .value("Start", run.start),
                xEnd: .value("End", run.end),
                yStart: .value("Low", Self.ribbonLow),
                yEnd: .value("High", Self.ribbonHigh)
            )
            // Idle (nothing planned) is fainter than a deliberate hold, like the web outline.
            .foregroundStyle(actionColor(run.action).opacity(run.action == "idle" ? 0.12 : 0.28))
            .annotation(position: .overlay, alignment: .center) {
                let duration = glance.range.upperBound.timeIntervalSince(glance.range.lowerBound)
                let span = run.end.timeIntervalSince(run.start)
                if span >= duration * 0.10 {
                    ViewThatFits(in: .horizontal) {
                        if span >= max(Self.labelMinimum, duration * 0.26) {
                            Text(DayGlance.label(run.action)).fixedSize()
                        }
                        Image(systemName: symbol(run.action))
                    }
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(themeColor(theme.text))
                        .clipped()
                }
            }
        }
    }

    private func symbol(_ action: String) -> String {
        switch action {
        case "solar_charge": return "sun.max.fill"
        case "grid_charge": return "powerplug.fill"
        case "self_consume": return "house"
        case "discharge": return "house.fill"
        case "hold": return "pause.fill"
        default: return "minus"
        }
    }

    /// Same colours as the web ribbon: solar teal, grid magenta, house slate, hold/idle grey.
    private func actionColor(_ action: String) -> Color {
        switch action {
        case "solar_charge": return themeColor(theme.accent)
        case "grid_charge": return themeColor(theme.gridCharge)
        case "self_consume": return themeColor(theme.house)
        case "discharge": return themeColor(theme.amber)
        default: return themeColor(theme.muted)
        }
    }
}

private struct DayPriceKey: View {
    let glance: DayGlance
    let theme: EMSTheme

    var body: some View {
        if glance.bands.contains(where: { $0.tier == .cheap }) {
            legendItem(color(.cheap), String(localized: "Cheap hours"))
        }
        if glance.bands.contains(where: { $0.tier == .expensive }) {
            legendItem(color(.expensive), String(localized: "Expensive hours"))
        }
        if !glance.solar.isEmpty {
            legendItem(themeColor(theme.amber), String(localized: "Solar"))
        }
    }

    private func legendItem(_ color: Color, _ text: String) -> some View {
        HStack(spacing: 4) {
            RoundedRectangle(cornerRadius: 2).fill(color.opacity(0.5)).frame(width: 10, height: 10)
            Text(text)
        }
    }

    private func color(_ tier: PriceNowStatus.Tier) -> Color {
        tier == .cheap ? themeColor(theme.priceCheap) : themeColor(theme.priceExpensive)
    }
}

private struct DayGlanceChart: View {
    let glance: DayGlance
    let theme: EMSTheme
    let insideDisclosure: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if !insideDisclosure {
                HStack {
                    Text("Day path").font(.headline)
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(themeColor(theme.muted))
                }
            }
            Chart {
                DayBackdrop(glance: glance, theme: theme)
                if let reserve = glance.reserve {
                    RuleMark(y: .value("Reserve", reserve))
                        .foregroundStyle(themeColor(theme.muted))
                        .lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 4]))
                }
                ForEach(glance.soc) { point in
                    LineMark(x: .value("Time", point.date), y: .value("Battery", point.soc),
                             series: .value("Kind", point.recorded ? "recorded" : "planned"))
                        .foregroundStyle(themeColor(theme.accent).opacity(point.recorded ? 1 : 0.55))
                        .lineStyle(StrokeStyle(lineWidth: point.recorded ? 2.5 : 2, dash: point.recorded ? [] : [5, 4]))
                        .interpolationMethod(.monotone)
                }
                if let goal = glance.goal {
                    GoalMarks(goal: goal, range: glance.range, tint: themeColor(theme.accent))
                }
                DayRibbon(glance: glance, theme: theme)
                RuleMark(x: .value("Now", glance.now))
                    .foregroundStyle(themeColor(theme.text).opacity(0.5))
            }
            .chartXScale(domain: glance.range)
            .chartYScale(domain: (DayRibbon.ribbonLow - 4)...100)
            .chartYAxis(.hidden)
            .chartXAxis {
                AxisMarks(values: .stride(by: .hour, count: 6)) { _ in
                    AxisValueLabel(format: .dateTime.hour())
                }
            }
            .frame(height: 150)
            if let goal = glance.goal { GoalCaption(goal: goal) }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) { key }
                VStack(alignment: .leading, spacing: 6) { key }
            }
            .font(.caption)
            .foregroundStyle(themeColor(theme.muted))
            if insideDisclosure {
                HStack {
                    Text("Battery plan")
                    Spacer()
                    Image(systemName: "chevron.right")
                }
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(themeColor(theme.accent))
                .frame(minHeight: 44)
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(insideDisclosure ? Text("Battery plan") : Text("Day path"))
        .accessibilityValue(Text(glance.summary))
        .accessibilityHint(Text("Opens the battery plan"))
        .accessibilityChartDescriptor(DayGlanceAudioGraph(glance: glance))
    }

    @ViewBuilder private var key: some View {
        DayPriceKey(glance: glance, theme: theme)
        if !glance.soc.isEmpty {
            HStack(spacing: 4) {
                Capsule().fill(themeColor(theme.accent)).frame(width: 16, height: 3)
                Text("Battery")
            }
        }
    }
}

/// "Vandaag verbruikt": today's house use and how much came from battery, solar and grid.
private struct UsageTodayView: View {
    let total: Double
    let parts: [UsageToday.Part]
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("\(kwh(total)) used today")
                .font(.subheadline.weight(.semibold))
            GeometryReader { proxy in
                HStack(spacing: 0) {
                    ForEach(parts, id: \.source) { part in
                        Rectangle()
                            .fill(color(part.source))
                            .frame(width: proxy.size.width * part.share)
                    }
                }
            }
            .frame(height: 8)
            .clipShape(Capsule())
            .accessibilityHidden(true)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) { legend }
                VStack(alignment: .leading, spacing: 2) { legend }
            }
            .font(.caption)
            .foregroundStyle(themeColor(theme.muted))
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dashboard.usageToday")
    }

    @ViewBuilder private var legend: some View {
        ForEach(parts, id: \.source) { part in
            HStack(spacing: 4) {
                RoundedRectangle(cornerRadius: 2).fill(color(part.source)).frame(width: 9, height: 9)
                Text("\(label(part.source)) \(kwh(part.kwh))")
            }
        }
    }

    private func label(_ source: UsageToday.Part.Source) -> String {
        switch source {
        case .battery: return String(localized: "Battery")
        case .solar: return String(localized: "Solar")
        case .grid: return String(localized: "Grid")
        }
    }

    private func color(_ source: UsageToday.Part.Source) -> Color {
        switch source {
        case .battery: return themeColor(theme.accent)
        case .solar: return themeColor(theme.amber)
        case .grid: return themeColor(theme.muted)
        }
    }
}

/// End of Dutch net metering on 1 January 2027: what changes, and that EMS switches by itself.
/// Mirrors the web SalderingCard; copy in Localizable.xcstrings (NL + EN).
private struct SalderingCard: View {
    let change: ExportChangeSnapshot
    let theme: EMSTheme
    @State private var showsDetails = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.headline)
            Text(message)
                .font(.subheadline)
                .foregroundStyle(themeColor(theme.muted))
                .fixedSize(horizontal: false, vertical: true)
            DisclosureGroup(isExpanded: $showsDetails) {
                VStack(alignment: .leading, spacing: 6) {
                    if change.exportModel != "fixed", let tax = change.energyTaxEurPerKwh {
                        Text("Energy tax taken off the export value: \(perKwh(tax, digits: 4)) per kWh.")
                    }
                    if let fee = change.exportFeeEurPerKwh, fee > 0 {
                        Text("Your supplier's export fee: \(perKwh(fee, digits: 3)) per kWh.")
                    } else {
                        Text("No export fee is set. Does your supplier charge one? Add it in the web Settings.")
                    }
                    if change.batteryTaxRefund == true {
                        Text("Your supplier refunds the energy tax on power that only passed through the battery.")
                    } else {
                        Text("Does your battery buy grid power to export it later? From 2027 you then pay energy tax on it twice, unless your supplier refunds it.")
                    }
                }
                .font(.footnote)
                .foregroundStyle(themeColor(theme.muted))
                .padding(.top, 4)
            } label: {
                Text("What does this mean for me?")
                    .font(.subheadline.weight(.semibold))
            }
            .tint(themeColor(theme.accent))
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityIdentifier("dashboard.saldering")
    }

    private var title: String {
        switch change.phase {
        case .switched: return String(localized: "We now value export without net metering")
        case .ended: return String(localized: "Net metering has ended")
        default:
            let days = change.daysLeft ?? 0
            if days <= 0 { return String(localized: "Net metering ends today") }
            return days == 1 ? String(localized: "Net metering ends tomorrow")
                : String(localized: "Net metering ends in \(days) days")
        }
    }

    private var message: String {
        if change.exportModel == "fixed" {
            return goalText("EMS rekent met een vaste terugleververgoeding. Controleer het bedrag op het web bij Instellingen → Energiecontract.",
                            "EMS uses a fixed export tariff. Check the amount on the web in Settings → Energy contract.")
        }
        switch change.phase {
        case .switched:
            return String(localized: "Since 1 January exported power is worth less, so we value it at the market price and keep more of your solar power. Paid a fixed price per kWh? Choose it on the web in Settings → Energy contract.")
        case .ended:
            return String(localized: "We already used the new export value.")
        default:
            return change.willSwitch == true
                ? String(localized: "Until 1 January, exported power is worth as much as power from the grid. After that you get roughly the market price. We switch by ourselves on 1 January and keep more of your solar power.")
                : String(localized: "We already value export the way it works after 1 January.")
        }
    }

    private func perKwh(_ value: Double, digits: Int) -> String {
        value.formatted(.currency(code: "EUR").precision(.fractionLength(digits)))
    }
}

/// "Stroom nu": the price this quarter-hour, whether that is cheap / normal / expensive for the
/// day (server labels), and the next cheap and expensive windows.
private struct PriceNowCard: View {
    let status: PriceNowStatus
    let now: Date
    let theme: EMSTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Power price now")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(themeColor(theme.muted))
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(price(status.eurPerKwh))
                    .font(.title2.weight(.bold))
                    .monospacedDigit()
                if let tier = status.tier {
                    Text(tierLabel(tier))
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(tierColor(tier).opacity(0.16)))
                        .foregroundStyle(tierColor(tier))
                }
            }
            if status.fixedBackup {
                Text("Fixed backup price: no live market prices right now.")
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.muted))
            }
            if let cheap = status.cheap {
                Text(cheapLine(cheap))
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.muted))
            }
            if let expensive = status.expensive {
                Text(expensiveLine(expensive))
                    .font(.subheadline)
                    .foregroundStyle(themeColor(theme.muted))
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dashboard.priceNow")
    }

    private func tierLabel(_ tier: PriceNowStatus.Tier) -> String {
        switch tier {
        case .cheap: return String(localized: "cheap")
        case .normal: return String(localized: "normal")
        case .expensive: return String(localized: "expensive")
        }
    }

    private func tierColor(_ tier: PriceNowStatus.Tier) -> Color {
        switch tier {
        case .cheap: return themeColor(theme.priceCheap)
        case .normal: return themeColor(theme.muted)
        case .expensive: return themeColor(theme.priceExpensive)
        }
    }

    private func time(_ date: Date) -> String {
        Calendar.current.isDate(date, inSameDayAs: now)
            ? date.formatted(date: .omitted, time: .shortened)
            : date.formatted(.dateTime.weekday(.abbreviated).hour().minute())
    }

    private func cheapLine(_ window: PriceNowStatus.Window) -> String {
        if window.isNow {
            return String(localized: "Cheap until \(time(window.end))")
        }
        let from = time(window.start)
        let to = window.end.formatted(date: .omitted, time: .shortened)
        if let low = window.minEurPerKwh {
            return String(localized: "Cheap from \(from) to \(to) (\(price(low)))")
        }
        return String(localized: "Cheap from \(from) to \(to)")
    }

    private func expensiveLine(_ window: PriceNowStatus.Window) -> String {
        if window.isNow {
            return String(localized: "Expensive until \(time(window.end))")
        }
        let from = time(window.start)
        let to = window.end.formatted(date: .omitted, time: .shortened)
        return String(localized: "Expensive \(from)–\(to)")
    }
}

private struct DashboardRow: View {
    let symbol: String
    let title: LocalizedStringKey
    var subtitle: String? = nil
    var value: String? = nil
    var eyebrow: LocalizedStringKey? = nil
    var prominentAmount = false
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol)
                .font(.body.weight(.medium))
                .foregroundStyle(themeColor(theme.accent))
                .frame(minWidth: 24)
                .accessibilityHidden(true)
            if typeSize.isAccessibilitySize || prominentAmount {
                VStack(alignment: .leading, spacing: 5) { labels; amount }
            } else {
                labels
                amount
            }
            Image(systemName: "chevron.right")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .frame(minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var theme: EMSTheme { colorScheme == .dark ? .dark : .light }

    private var labels: some View {
        VStack(alignment: .leading, spacing: 3) {
            if let eyebrow {
                Text(eyebrow).font(.caption.weight(.medium))
                    .foregroundStyle(themeColor(theme.muted))
            }
            Text(title).font((eyebrow == nil ? Font.subheadline : .headline).weight(.semibold))
            if let subtitle {
                Text(subtitle)
                    .font(.footnote)
                    .foregroundStyle(themeColor(theme.muted))
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private var amount: some View {
        if let value {
            Text(value)
                .font((prominentAmount ? Font.title2 : .subheadline).weight(.semibold))
                .foregroundStyle(themeColor(prominentAmount ? theme.accent : theme.text))
                .monospacedDigit()
        }
    }
}

extension View {
    func dashboardCard(_ theme: EMSTheme, tint: Color? = nil) -> some View {
        labeledContentStyle(ResidentReadingStyle(theme: theme))
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background {
                themeColor(theme.panel)
                if let tint { tint }
            }
            .clipShape(RoundedRectangle(cornerRadius: 16))
    }

    func dashboardGroup(_ theme: EMSTheme, tint: Color? = nil) -> some View {
        background {
            RoundedRectangle(cornerRadius: 13)
                .fill(themeColor(theme.panel))
            if let tint {
                RoundedRectangle(cornerRadius: 13).fill(tint)
            }
        }
    }
}

private func nonEmpty(_ string: String?) -> String? {
    guard let string, !string.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
    return string
}

private struct DecisionReasonDetailsView: View {
    let reason: DecisionReasonSnapshot?
    let theme: EMSTheme

    private var rows: [DecisionReasonRow] {
        DecisionReasonFormatting.detailRows(from: reason)
    }

    var body: some View {
        if rows.isEmpty {
            EmptyView()
        } else {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(rows) { row in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(row.title)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(themeColor(theme.muted))
                        Text(row.detail)
                            .font(.footnote)
                            .foregroundStyle(themeColor(theme.text))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel("\(row.title): \(row.detail)")
                }
            }
            .accessibilityIdentifier("decision-reason-details")
        }
    }
}

private struct BatteryPlanDetailView: View {
    let snapshot: MobileDashboardSnapshot
    let prices: PriceOverview?
    let theme: EMSTheme
    let isOffline: Bool
    let lastContact: Date?
    @Binding var selectedDate: Date?
    @Environment(\.requestEMSHelp) private var requestHelp

    private var plan: BatteryPlanSnapshot { snapshot.batteryPlan }
    private var story: EnergyStorySnapshot { snapshot.energyStory }

    var body: some View {
        let showsTimeline = !isOffline && plan != .empty
        DuoViewport(supportsColumns: showsTimeline, supportsTabletop: showsTimeline) { layout in
            if showsTimeline {
                switch layout {
                case let .tabletop(table):
                    table.arrange {
                        ScrollView {
                            timeline(.chart, chartHeight: min(220, max(100, table.top - 108))).padding(16)
                        }
                    } lower: {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 18) {
                                timeline(.controls)
                                summary
                                planDetails
                                energyTotals
                            }
                            .padding(16)
                        }
                    }
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("dashboard.plan.tabletop")
                case let .columns(columns):
                    ScrollView {
                        columns.arrange {
                            VStack(alignment: .leading, spacing: 18) {
                                if !usable { summary }
                                timeline(.chart)
                                if usable { summary }
                            }
                            .padding(16)
                        } trailing: {
                            VStack(alignment: .leading, spacing: 18) {
                                timeline(.controls)
                                planDetails
                                energyTotals
                            }
                            .padding(16)
                        }
                    }
                    .accessibilityIdentifier("dashboard.plan.columns")
                default:
                    singleColumn
                }
            } else {
                singleColumn
            }
        }
        .background(themeColor(theme.background).ignoresSafeArea())
        .emsDemoBanner()
        .navigationTitle("Battery plan")
        .navigationBarTitleDisplayMode(.inline)
        .accessibilityIdentifier("dashboard.plan.detail")
    }

    private var singleColumn: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if isOffline {
                    UnreachableFailureBanner(lastUpdatedAt: lastContact, theme: theme)
                } else {
                    if plan == .empty {
                        ContentUnavailableView("No plan available yet", systemImage: "calendar.badge.exclamationmark",
                                               description: Text("Waiting for planning data."))
                        if let soc = snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct {
                            LabeledContent("Home battery now", value: EnergyFlow.batteryPercent(soc))
                                .dashboardCard(theme)
                        }
                    } else {
                        if !usable { summary }
                        timeline(.full)
                        if usable { summary }
                        planDetails
                    }
                    energyTotals
                }
            }
            .frame(maxWidth: 620)
            .padding(16)
            .frame(maxWidth: .infinity)
        }
    }

    private var usable: Bool { plan.status != "data_stale" && plan.status != "paused_safely" }

    private var summary: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let summary = nonEmpty(plan.summary) {
                Label(NSLocalizedString(summary, comment: "Battery plan"), systemImage: usable ? "battery.75percent" : "pause.circle")
                    .font(.headline)
            } else if let action = nonEmpty(plan.currentAction) {
                LabeledContent("First planned action", value: DecisionReasonFormatting.actionLabel(action))
            }
            if usable, plan.graph.chargeGoal == nil, let target = plan.targetSocPct {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Battery target").font(.subheadline).foregroundStyle(themeColor(theme.muted))
                    if let date = plan.targetDeadline.flatMap(ISOTimestamp.parse) {
                        let time = date.formatted(.dateTime.weekday(.wide).hour().minute())
                        Text("\(percent(target)) · \(time)")
                            .font(.title2.bold()).monospacedDigit()
                    } else {
                        Text(percent(target)).font(.title2.bold())
                    }
                }
                .foregroundStyle(themeColor(theme.accent))
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("dashboard.plan.goal")
            }
            let soc = snapshot.status.socPct ?? plan.currentSocPct
            LabeledContent(plan.status == "data_stale" ? String(localized: "Last known charge") : String(localized: "Home battery now"),
                           value: EnergyFlow.batteryPercent(soc))
            LabeledContent("Reserve", value: percent(plan.reserveSocPct))
            if usable, let topUp = plan.plannedGridTopupKwh {
                LabeledContent("Planned grid top-up",
                               value: topUp > 0.05 ? kwh(topUp) : String(localized: "None planned"))
            }
        }
        .font(.subheadline)
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .residentPanel(theme, prominent: true)
    }

    @ViewBuilder private var planDetails: some View {
        let deviation = nonEmpty(plan.deviation.message).flatMap { $0 == plan.summary ? nil : $0 }
        if deviation != nil || !plan.warnings.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                if let deviation {
                    Text(NSLocalizedString(deviation, comment: "Battery projection")).font(.subheadline)
                }
                ForEach(Array(plan.warnings.enumerated()), id: \.offset) { _, warning in
                    Label(warning, systemImage: "exclamationmark.triangle")
                        .font(.subheadline)
                }
            }
            .dashboardCard(theme)
        }

        DisclosureGroup("Why this plan?") {
            VStack(alignment: .leading, spacing: 10) {
                if let action = nonEmpty(plan.currentAction) {
                    LabeledContent("Planned action", value: DecisionReasonFormatting.actionLabel(action))
                }
                if let reason = nonEmpty(plan.currentReason) { Text(NSLocalizedString(reason, comment: "Battery plan reason")) }
                if plan.reason != nil {
                    DecisionReasonDetailsView(reason: plan.reason, theme: theme)
                }
                if let validation = snapshot.decision.planValidation {
                    Text(validation.ok ? "Plan validation passed" : "Plan validation needs attention")
                        .font(.headline)
                    ForEach(Array(validation.findings.enumerated()), id: \.offset) { _, finding in
                        Text(finding.message)
                    }
                }
            }
            .padding(.top, 12)
        }
        .dashboardCard(theme)
        .accessibilityIdentifier("dashboard.plan.why")
        Button("Ask for an explanation") {
            requestHelp(HelpTopic(title: String(localized: "Battery plan"),
                                  question: String(localized: "Why is the battery using this plan?"),
                                  status: plan.status, date: snapshot.generatedAt))
        }
    }

    @ViewBuilder private var energyTotals: some View {
        if plan.status != "data_stale", let totals = story.totals {
            DisclosureGroup("Plan energy and costs") {
                VStack(alignment: .leading, spacing: 10) {
                    if let headline = nonEmpty(story.headline) ?? nonEmpty(snapshot.chargeNeed.reason) {
                        Text(headline).fontWeight(.semibold)
                    }
                    if let assessment = nonEmpty(story.onTrack?.message) {
                        Text(assessment)
                    }
                    LabeledContent("Grid cost", value: euro(totals.gridCostEur))
                    LabeledContent("Grid import", value: kwh(totals.importKwh))
                    LabeledContent("Grid export", value: kwh(totals.exportKwh))
                    LabeledContent("Solar", value: kwh(totals.solarKwh))
                    LabeledContent("Battery charged", value: kwh(totals.chargeKwh))
                    LabeledContent("Battery discharged", value: kwh(totals.dischargeKwh))
                    LabeledContent("Powered by you", value: percent(totals.selfSufficiencyPct))
                    if let recent = story.recentReview?.message, !recent.isEmpty {
                        Text(recent).foregroundStyle(.secondary)
                    }
                    ForEach(story.trustMarkers ?? [], id: \.self) { marker in
                        Label(marker, systemImage: "info.circle")
                            .foregroundStyle(.secondary)
                    }
                }
                .font(.subheadline)
                .padding(.top, 12)
            }
            .dashboardCard(theme)
        }
    }

    private func timeline(_ section: PlanTimeline.Section, chartHeight: CGFloat = 206) -> some View {
        let context: DayGlance? = {
            guard section != .controls, plan.status != "data_stale", plan.status != "paused_safely",
                  let start = ISOTimestamp.parse(plan.windowStart), let end = ISOTimestamp.parse(plan.windowEnd),
                  end > start else { return nil }
            return DayGlance(snapshot: snapshot, prices: prices, now: snapshot.generatedAt, window: start...end)
        }()
        return PlanTimeline(plan: plan, story: story, context: context,
                     fixedTariff: snapshot.status.pricesKind == "fixed_backup", theme: theme,
                     section: section, referenceDate: snapshot.generatedAt,
                     chartHeight: chartHeight, selectedDate: $selectedDate)
            .dashboardCard(theme)
    }
}

/// Details keep their reading order on a phone. A physical division separates
/// the summary from the independently scrollable settings or explanation.
private struct DetailPanes<Overview: View, Detail: View>: View {
    @ViewBuilder let overview: () -> Overview
    @ViewBuilder let detail: () -> Detail

    var body: some View {
        DuoViewport { layout in
            if let table = layout.table {
                table.arrange {
                    ScrollView { overview().padding(16) }
                } lower: {
                    ScrollView { detail().padding(16) }
                }
            } else if let columns = layout.columns {
                columns.arrange {
                    ScrollView { overview().padding(16) }
                } trailing: {
                    ScrollView { detail().padding(16) }
                }
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        overview()
                        detail()
                    }
                    .frame(maxWidth: 620, alignment: .leading)
                    .padding(16)
                    .frame(maxWidth: .infinity)
                }
            }
        }
    }
}

private struct LaundryReminder: View {
    let start: Date
    @State private var scheduled = false
    @State private var busy = false
    @State private var failure = false
    private let id = "ems.laundry.reminder"
    private var fire: Date { start.addingTimeInterval(-600) }

    var body: some View {
        let center = UNUserNotificationCenter.current()
        Button {
            busy = true
            failure = false
            Task {
                defer { busy = false }
                if scheduled {
                    center.removePendingNotificationRequests(withIdentifiers: [id])
                    scheduled = false
                    return
                }
                do {
                    guard try await center.requestAuthorization(options: [.alert, .sound]),
                          fire > Date() else { failure = true; return }
                    let message = UNMutableNotificationContent()
                    message.title = goalText("Wasmoment", "Laundry window")
                    message.body = goalText("Je gekozen moment begint over tien minuten.",
                                            "Your selected time starts in ten minutes.")
                    message.sound = .default
                    message.userInfo = ["key": "appliance_tip"]
                    let date = Calendar.current.dateComponents(
                        [.timeZone, .year, .month, .day, .hour, .minute], from: fire)
                    let trigger = UNCalendarNotificationTrigger(dateMatching: date, repeats: false)
                    try await center.add(UNNotificationRequest(identifier: id, content: message, trigger: trigger))
                    scheduled = true
                } catch { failure = true }
            }
        } label: {
            Label(scheduled ? goalText("Herinnering uitzetten", "Cancel reminder") :
                    goalText("Herinner me ", "Remind me ") + fire.formatted(.dateTime.weekday().hour().minute()),
                  systemImage: scheduled ? "bell.slash" : "bell")
        }
        .buttonStyle(.bordered)
        .disabled(busy || (!scheduled && fire <= Date()))
        .task(id: start) {
            scheduled = await center.pendingNotificationRequests().contains { $0.identifier == id }
        }
        if failure {
            Text(goalText("Controleer het tijdstip en je meldingsinstellingen.",
                          "Check the time and your notification settings.")).font(.footnote)
        }
    }
}

private struct WashAdviceView: View {
    @Environment(DashboardStore.self) private var store
    @Environment(\.requestEMSHelp) private var requestHelp
    let notification: String?
    let theme: EMSTheme

    var body: some View {
        TimelineView(.everyMinute) { tick in
            let current = store.washAdvice(at: tick.date)
            let demo = store.demoSessionActive
            let advice = store.failureState.showUnreachableBanner ? nil : current.advice
            DetailPanes {
                VStack(alignment: .leading, spacing: 16) {
                    if demo || advice != nil {
                        VStack(alignment: .leading, spacing: 12) {
                            Label(demo ? LocalizedStringKey("Example advice") : "Current price advice", systemImage: "washer")
                                .font(.subheadline.bold()).foregroundStyle(themeColor(theme.accent))
                            if demo {
                                Text("Wash between 12:30 and 14:30").font(.title2.bold())
                            } else if let advice {
                                recommendation(advice, fromServer: current.fromServer)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(16)
                        .residentPanel(theme, prominent: true)
                    } else {
                        Label("This advice has expired or is no longer available.", systemImage: "clock.badge.exclamationmark")
                            .dashboardCard(theme)
                    }
                    if let notification {
                        VStack(alignment: .leading, spacing: 6) {
                            Label("From your notification", systemImage: "bell").font(.headline)
                            Text(notification).foregroundStyle(.secondary)
                        }
                        .dashboardCard(theme)
                    }
                }
            } detail: {
                VStack(alignment: .leading, spacing: 14) {
                    if demo || advice != nil {
                        VStack(alignment: .leading, spacing: 10) {
                            Label("On your appliance", systemImage: "timer").font(.headline)
                            if demo || isLater(advice) {
                                Text("Check whether the timer sets the start or finish time.")
                                Text("Use the delayed start on your appliance. EMS does not start the wash.")
                            } else {
                                Text("Start the programme yourself when convenient. EMS does not start the wash.")
                            }
                        }
                        .font(.subheadline)
                        .dashboardCard(theme)
                        .accessibilityElement(children: .contain)
                        .accessibilityIdentifier("wash.timer")
                        if !demo {
                            DisclosureGroup {
                                estimate(fromServer: current.fromServer)
                                    .font(.subheadline).padding(.top, 8)
                            } label: {
                                Text("What is this based on?").frame(minHeight: 44)
                            }
                            .dashboardCard(theme)
                        }
                        Button {
                            requestHelp(HelpTopic(title: String(localized: "Wash tip"),
                                                  question: String(localized: "How do I use the wash tip?"),
                                                  status: nil, date: demo ? nil : tick.date))
                        } label: {
                            Label("Ask for an explanation", systemImage: "message")
                                .frame(minHeight: 44).padding(.horizontal, 16)
                                .emsControlSurface(theme, interactive: true)
                        }
                        .accessibilityIdentifier("wash.help")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .background(themeColor(theme.background).ignoresSafeArea())
        .emsDemoBanner()
        .navigationTitle("Wash tip")
        .navigationBarTitleDisplayMode(.inline)
        .task { await store.refreshWashAdvice() }
    }

    private func isLater(_ advice: WashAdvice?) -> Bool {
        if case .wait = advice { return true }
        return false
    }

    @ViewBuilder private func recommendation(_ advice: WashAdvice, fromServer: Bool) -> some View {
        switch advice {
        case .startNow:
            Text("Now is a fine time for the washing machine or dishwasher").font(.title2.bold())
            Text("It won't get noticeably cheaper in the next 24 hours.")
        case let .wait(start, end, saving):
            let time = Date.FormatStyle().hour().minute()
            let sameDay = Calendar.current.isDate(start, inSameDayAs: end)
            let from = start.formatted(time.weekday(.abbreviated))
            let to = end.formatted(sameDay ? time : time.weekday(.abbreviated))
            Text("\(from)–\(to)").font(.title2.bold()).monospacedDigit()
            LaundryReminder(start: start)
            if fromServer {
                Text("About \(euro(saving)) cheaper than an average time in the next 24 hours.")
            } else {
                Text("About \(euro(saving)) cheaper than starting now.")
            }
        case .flat:
            Text("Wash whenever suits you").font(.title2.bold())
            Text("Prices are close together.")
        }
        if fromServer && store.washAdviceAhead?.advice?.usesSolar == true {
            Label("Mostly on your own solar power.", systemImage: "sun.max").font(.subheadline)
        }
    }

    @ViewBuilder private func estimate(fromServer: Bool) -> some View {
        if fromServer {
            if store.washAdviceAhead?.advice?.respectsQuietHours == true {
                Text("Estimate for one washing machine and one dishwasher run together (2.2 kWh) over two hours. Your own solar power and quiet hours are included.")
            } else {
                Text("Estimate for one washing machine and one dishwasher run together (2.2 kWh) over two hours. Your own solar power is included.")
            }
        } else {
            Text("Estimate for one 1 kWh cycle over two hours, based on electricity prices. Your own solar power may lower the cost.")
        }
    }
}

private struct SystemDetailsView: View {
    @Environment(\.requestEMSHelp) private var requestHelp
    let snapshot: MobileDashboardSnapshot
    let theme: EMSTheme
    let lastContact: Date?
    let isOffline: Bool
    @State private var showsRaw = false

    var body: some View {
        DetailPanes {
            if isOffline {
                UnreachableFailureBanner(lastUpdatedAt: lastContact, theme: theme)
            } else {
                VStack(alignment: .leading, spacing: 16) {
                    readings
                    VStack(alignment: .leading, spacing: 10) {
                        LabeledContent("Battery mode", value: snapshot.battery.currentMode.map { translated(humanizeMode($0)) } ?? "—")
                        LabeledContent("Grid price now", value: price(snapshot.energyStory.currentPriceEurPerKwh))
                        if snapshot.status.pricesKind == "fixed_backup" {
                            Label("Using the fixed backup tariff", systemImage: "info.circle")
                        }
                    }
                    .dashboardCard(theme)
                    Button {
                        requestHelp(HelpTopic(title: String(localized: "System details"),
                                              question: String(localized: "How do I read the power flows?"),
                                              status: snapshot.alerts.dataQuality, date: snapshot.generatedAt))
                    } label: {
                        Label("Explain these readings", systemImage: "message")
                            .frame(minHeight: 44).padding(.horizontal, 16)
                            .emsControlSurface(theme, interactive: true)
                    }
                    .accessibilityIdentifier("system.help")
                }
            }
        } detail: {
            VStack(alignment: .leading, spacing: 16) {
                if !isOffline {
                    devices
                    strategy
                    diagnostics
                }
                VStack(alignment: .leading, spacing: 8) {
                    Label("Server", systemImage: "network").font(.headline)
                    Text(snapshot.serverName).textSelection(.enabled)
                    if let lastContact {
                        LabeledContent("Last contact", value: lastContact.formatted(date: .abbreviated, time: .shortened))
                    }
                }
                .dashboardCard(theme)
            }
        }
        .font(.subheadline)
        .background(themeColor(theme.background).ignoresSafeArea())
        .emsDemoBanner()
        .navigationTitle("System details")
        .navigationBarTitleDisplayMode(.inline)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("dashboard.system.detail")
    }

    private var readings: some View {
        let flow = EnergyFlow(status: snapshot.status, freshness: snapshot.freshness)
        return VStack(alignment: .leading, spacing: 14) {
            Text("Live readings").font(.headline).accessibilityAddTraits(.isHeader)
            reading(.solar, flow)
            Divider()
            reading(.home, flow)
            if flow.car != nil { reading(.car, flow) }
            reading(.battery, flow)
            reading(.grid, flow)
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .residentPanel(theme, prominent: true)
    }

    private func reading(_ channel: EnergyFlow.Channel, _ flow: EnergyFlow) -> some View {
        let value = flow[channel]
        let label = channel == .home && flow.car == nil ? String(localized: "Home and car combined") : channel.label(value)
        return LabeledContent {
            Text(value.map { watts(abs($0)) } ?? String(localized: "Unavailable"))
                .monospacedDigit().fontWeight(.semibold)
                .foregroundStyle(themeColor(value == nil ? theme.muted : theme.text))
        } label: {
            Label(label, systemImage: channel.symbol)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("system.flow." + channel.rawValue)
    }

    private var devices: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("Devices and data", systemImage: "externaldrive").font(.headline)
            if let quality = snapshot.alerts.dataQuality {
                LabeledContent("Data quality", value: translated(quality))
            }
            if let aggregate = snapshot.battery.aggregate {
                LabeledContent("Battery capacity", value: kwh(aggregate.capacityKwh))
            }
            ForEach(snapshot.battery.towers) { tower in
                Divider()
                Text(tower.role.map { translated($0.capitalized) } ?? String(localized: "Battery tower"))
                    .font(.headline)
                LabeledContent("Charge", value: EnergyFlow.batteryPercent(tower.socPct))
                if tower.online, let power = tower.powerW, power.isFinite {
                    let direction = power == 0 ? String(localized: "Power") : EnergyFlow.Channel.battery.label(-power)
                    LabeledContent(direction, value: watts(abs(power)))
                } else {
                    LabeledContent("Power", value: String(localized: "Unavailable"))
                }
                Label(tower.online ? LocalizedStringKey("Online") : "Offline",
                      systemImage: tower.online ? "checkmark.circle" : "wifi.slash")
                    .foregroundStyle(themeColor(tower.online ? theme.accent : theme.warningText))
            }
            ForEach(snapshot.freshness.values.sorted(by: { $0.key < $1.key }), id: \.key) { signal in
                LabeledContent(translated(signal.key.capitalized), value: translated(signal.value))
            }
        }
        .dashboardCard(theme)
    }

    private var diagnostics: some View {
        DisclosureGroup(isExpanded: $showsRaw) {
            VStack(spacing: 10) {
                LabeledContent("Home", value: watts(snapshot.status.houseLoadW))
                LabeledContent("Grid", value: watts(snapshot.status.gridPowerW))
                LabeledContent("Solar", value: watts(snapshot.status.solarPowerW))
                LabeledContent("Battery", value: watts(snapshot.status.batteryPowerW))
                ForEach(snapshot.battery.towers) { tower in
                    let name = tower.role.map { translated($0.capitalized) } ?? String(localized: "Battery tower")
                    LabeledContent(name, value: watts(tower.powerW))
                }
                if let mode = snapshot.battery.currentMode { LabeledContent("Battery mode", value: mode) }
                if let quality = snapshot.alerts.dataQuality { LabeledContent("Data quality", value: quality) }
                ForEach(snapshot.freshness.values.keys.sorted(), id: \.self) { key in
                    LabeledContent(key, value: snapshot.freshness.values[key] ?? "—")
                }
            }
            .padding(.top, 8)
            .monospacedDigit()
            .textSelection(.enabled)
        } label: {
            Text("Raw readings").frame(minHeight: 44)
        }
        .accessibilityIdentifier("system.raw")
        .dashboardCard(theme)
    }

    @ViewBuilder private var strategy: some View {
        if let strategy = snapshot.strategy {
            VStack(alignment: .leading, spacing: 10) {
                Label("Strategy", systemImage: "slider.horizontal.3").font(.headline)
                Text(translated(strategy.summary))
                if let reason = nonEmpty(strategy.reason) {
                    Text(translated(reason)).foregroundStyle(.secondary)
                }
                LabeledContent("Active strategy", value: translated(strategy.active))
                LabeledContent("Strategy mode", value: strategy.auto
                    ? String(localized: "Automatic") : String(localized: "Manual"))
                if strategy.nightlyFull == true {
                    LabeledContent("Full every night", value: "23:00–07:00")
                }
                LabeledContent("Grid top-up", value: strategy.gridTopup
                    ? String(localized: "Enabled") : String(localized: "Disabled"))
                if let limit = strategy.maxTopupPrice, strategy.gridTopup {
                    LabeledContent("Grid top-up price limit", value: price(limit))
                }
            }
            .dashboardCard(theme)
        }
    }

    private func translated(_ value: String) -> String {
        NSLocalizedString(value, comment: "EMS reading")
    }
}

private struct PlanTimeline: View {
    @Environment(\.requestEMSHelp) private var requestHelp
    let plan: BatteryPlanSnapshot
    let story: EnergyStorySnapshot
    let context: DayGlance?
    let fixedTariff: Bool
    let theme: EMSTheme
    let section: Section
    let referenceDate: Date
    var chartHeight: CGFloat = 126
    @Binding var selectedDate: Date?
    @State private var chartSelection: Date?
    @State private var showsReadout = false

    enum Section {
        case full, preview, chart, controls
    }

    private var actual: [BatteryPlanPoint] {
        plan.graph.actualSoc.isEmpty
            ? story.recent.map { BatteryPlanPoint(ts: $0.start, socPct: $0.socPct) }
            : plan.graph.actualSoc
    }

    private var forecast: [BatteryPlanPoint] {
        guard plan.status != "data_stale" else { return [] }
        let base = plan.graph.forecastSoc.isEmpty
            ? story.slots.map { BatteryPlanPoint(ts: $0.start, socPct: $0.socPct) }
            : plan.graph.forecastSoc
        guard let goal = plan.graph.chargeGoal, !goal.points.isEmpty, let due = goal.due else { return base }
        return goal.points + base.filter { (ISOTimestamp.parse($0.ts) ?? .distantPast) > due }
    }
    private var slots: [StorySlot] {
        plan.status == "data_stale" ? story.recent : story.recent + story.slots
    }
    private var solar: [BatteryPlanSolarPoint] {
        guard plan.status != "data_stale" else { return [] }
        return plan.graph.solar.isEmpty
            ? story.slots.map { BatteryPlanSolarPoint(ts: $0.start, forecastW: $0.solarW, actualW: nil) }
            : plan.graph.solar
    }
    private var actions: [BatteryPlanActionBlock] {
        plan.status == "data_stale" ? [] : plan.graph.plannedActions
    }
    private var window: ClosedRange<Date>? {
        guard let start = ISOTimestamp.parse(plan.windowStart), let end = ISOTimestamp.parse(plan.windowEnd),
              end > start else { return nil }
        return start...end
    }
    private var times: [Date] {
        guard let window else { return [] }
        let stamps = actual.map(\.ts) + forecast.map(\.ts) + slots.map(\.start)
            + solar.map(\.ts) + actions.map(\.start)
        return Array(Set(stamps.compactMap(ISOTimestamp.parse).filter(window.contains))).sorted()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if section != .controls {
                Text("Battery charge").font(.headline).accessibilityAddTraits(.isHeader)
            }
            if let window, !times.isEmpty {
                if section != .controls {
                    chargeChart(window)
                }
                if section == .preview, let date = focusedTime, let index = times.firstIndex(of: date) {
                    timePicker(date, index: index)
                    chargeReadings(at: date)
                }
                if section == .controls {
                    Text("Read timeline by time").font(.headline).accessibilityAddTraits(.isHeader)
                    timeDetails
                }
                if section == .full || section == .controls {
                    tracks(window)
                }
                if section == .full {
                    timeReadout
                }
            } else {
                Text("The timeline appears when planning data is available.").foregroundStyle(.secondary)
            }
        }
        .font(.subheadline)
        .onChange(of: chartSelection) { _, selected in
            guard let selected else { return }
            selectedDate = selected
            showsReadout = true
        }
    }

    @ViewBuilder private func chargeChart(_ window: ClosedRange<Date>) -> some View {
        if (actual + forecast).contains(where: { point in
            point.socPct != nil && ISOTimestamp.parse(point.ts).map(window.contains) == true
        }) {
            let cursor = focusedTime.map { time in
                Cursor(time: time, measured: actual.first { ISOTimestamp.parse($0.ts) == time }?.socPct,
                       estimate: forecast.first { ISOTimestamp.parse($0.ts) == time }?.socPct)
            }
            socChart(window, cursor: cursor)
            if let cursor { selectionCaption(cursor) }
            if let context {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 12) { DayPriceKey(glance: context, theme: theme) }
                    VStack(alignment: .leading) { DayPriceKey(glance: context, theme: theme) }
                }.font(.caption).foregroundStyle(themeColor(theme.muted))
            }
            if let goal = plan.graph.chargeGoal {
                GoalCaption(goal: goal)
            } else if let night = plan.graph.nightly, plan.currentAction != "paused" {
                NightlyCaption(night: night)
            }
            ViewThatFits(in: .horizontal) {
                HStack { legend }
                VStack(alignment: .leading) { legend }
            }
        } else {
            Text("Battery measurements and forecast unavailable").foregroundStyle(.secondary)
        }
    }

    private struct Cursor {
        let time: Date
        let measured, estimate: Double?
        var level: Double? { measured ?? estimate }
    }

    private func selectionCaption(_ cursor: Cursor) -> some View {
        let time = cursor.time
        let run = context?.runs.first { $0.start <= time && time < $0.end }
        return VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(time.formatted(.dateTime.weekday(.abbreviated).hour().minute()))
                if let level = cursor.level {
                    Text(EnergyFlow.batteryPercent(level)).bold()
                    Text(cursor.measured == nil ? "Forecast" : "Measured").foregroundStyle(.secondary)
                }
            }.monospacedDigit()
            if let run {
                Text(String(localized: "Planned") + " · " + DayGlance.label(run.action))
                    .foregroundStyle(themeColor(theme.accent))
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("dashboard.plan.reading")
    }

    private func tracks(_ window: ClosedRange<Date>) -> some View {
        DisclosureGroup {
            VStack(alignment: .leading, spacing: 12) {
                priceTrack(window)
                solarTrack(window)
                actionTrack(window)
            }
            .padding(.top, 8)
        } label: {
            Text("Prices, solar and actions").frame(minHeight: 44, alignment: .leading)
        }
    }

    @ViewBuilder private var legend: some View {
        if actual.contains(where: { $0.socPct != nil }) {
            legendLine(dashed: false, title: "Measured")
        }
        if forecast.contains(where: { $0.socPct != nil }) {
            legendLine(dashed: true, title: "Forecast")
        } else {
            Text("Forecast unavailable")
        }
    }

    private func legendLine(dashed: Bool, title: LocalizedStringKey) -> some View {
        HStack(spacing: 5) {
            Path { p in
                p.move(to: CGPoint(x: 0, y: 1))
                p.addLine(to: CGPoint(x: 22, y: 1))
            }
            .stroke(themeColor(theme.accent), style: StrokeStyle(lineWidth: 2, dash: dashed ? [5, 4] : []))
            .frame(width: 22, height: 2)
            Text(title)
        }.font(.caption)
    }

    private func socChart(_ window: ClosedRange<Date>, cursor: Cursor?) -> some View {
        Chart {
            if let context {
                DayBackdrop(glance: context, theme: theme)
                DayRibbon(glance: context, theme: theme)
            }
            ForEach(Array(socRuns(in: actual, window: window).enumerated()), id: \.offset) { run, points in
                ForEach(points) { point in
                    if points.count == 1 {
                        PointMark(x: .value("Time", point.date), y: .value("Charge", point.value))
                            .foregroundStyle(themeColor(theme.accent))
                    } else {
                        LineMark(x: .value("Time", point.date), y: .value("Charge", point.value),
                                 series: .value("Series", "actual-\(run)"))
                            .foregroundStyle(themeColor(theme.accent))
                    }
                }
            }
            ForEach(Array(socRuns(in: forecast, window: window).enumerated()), id: \.offset) { run, points in
                ForEach(points) { point in
                    if points.count == 1 {
                        PointMark(x: .value("Time", point.date), y: .value("Charge", point.value))
                            .symbol(.diamond)
                            .foregroundStyle(themeColor(theme.accent))
                    } else {
                        LineMark(x: .value("Time", point.date), y: .value("Charge", point.value),
                                 series: .value("Series", "forecast-\(run)"))
                            .lineStyle(StrokeStyle(lineWidth: 2, dash: [5, 4]))
                            .foregroundStyle(themeColor(theme.accent))
                    }
                }
            }
            RuleMark(y: .value("Reserve", plan.reserveSocPct))
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [2, 3])).foregroundStyle(.secondary)
            if let goal = plan.graph.chargeGoal {
                GoalMarks(goal: goal, range: window, tint: themeColor(theme.accent))
            } else if let target = plan.targetSocPct {
                RuleMark(y: .value("Target", target)).foregroundStyle(.secondary)
            }
            if let cursor {
                RuleMark(x: .value("Selected time", cursor.time)).foregroundStyle(themeColor(theme.text).opacity(0.65))
                if let level = cursor.level {
                    PointMark(x: .value("Time", cursor.time), y: .value("Charge", level))
                        .symbolSize(48)
                        .foregroundStyle(themeColor(theme.accent))
                }
            }
        }
        .chartXScale(domain: window)
        .chartYScale(domain: (context?.runs.isEmpty == false ? DayRibbon.ribbonLow - 4 : 0)...100)
        .chartYAxis {
            AxisMarks(position: .leading, values: [0, 50, 100]) { value in
                AxisGridLine()
                if let level = value.as(Int.self) {
                    AxisValueLabel { Text("\(level)%") }
                }
            }
        }
        .chartXAxis {
            AxisMarks(values: .automatic(desiredCount: 4)) {
                AxisGridLine()
                AxisValueLabel(format: .dateTime.hour().minute())
            }
        }
        .chartXSelection(value: $chartSelection)
        .frame(height: chartHeight)
        .accessibilityHidden(true)
    }

    private func priceTrack(_ window: ClosedRange<Date>) -> some View {
        let prices = slots.compactMap { slot -> Sample? in
            guard let date = ISOTimestamp.parse(slot.start), window.contains(date),
                  let value = slot.eurPerKwh else { return nil }
            return Sample(date: date, value: value)
        }
        return VStack(alignment: .leading, spacing: 4) {
            Text("Electricity price").font(.subheadline.weight(.semibold))
            if fixedTariff { Label("Using the fixed backup tariff", systemImage: "info.circle") }
            if prices.isEmpty, plan.graph.priceWindows.isEmpty || plan.status == "data_stale" {
                Text("Prices unavailable").foregroundStyle(.secondary)
            } else if !prices.isEmpty {
                Chart {
                    RuleMark(y: .value("Zero", 0)).foregroundStyle(.secondary)
                    ForEach(prices) { point in
                        // Neutral bars: blue is kept for "cheap" (dashboard redesign phase 3).
                        BarMark(x: .value("Time", point.date), y: .value("Price", point.value), width: .fixed(3))
                            .foregroundStyle(themeColor(theme.muted))
                    }
                }
                .planTrack(window)
            }
            if plan.status != "data_stale" {
                ForEach(plan.graph.priceWindows) { priceWindow in
                    if let start = ISOTimestamp.parse(priceWindow.start), let end = ISOTimestamp.parse(priceWindow.end) {
                        let time = "\(start.formatted(.dateTime.hour().minute())) – \(end.formatted(.dateTime.hour().minute()))"
                        LabeledContent(time, value: "\(price(priceWindow.minEurPerKwh)) – \(price(priceWindow.maxEurPerKwh))")
                            .font(.caption)
                    }
                }
            }
        }
    }

    private func solarTrack(_ window: ClosedRange<Date>) -> some View {
        let points = solar.compactMap { point -> Sample? in
            guard let date = ISOTimestamp.parse(point.ts), window.contains(date) else { return nil }
            return Sample(date: date, value: point.forecastW)
        }
        return VStack(alignment: .leading, spacing: 4) {
            Text("Solar forecast").font(.subheadline.weight(.semibold))
            if points.isEmpty {
                Text("Solar forecast unavailable").foregroundStyle(.secondary)
            } else {
                Chart(points) { point in
                    BarMark(x: .value("Time", point.date), y: .value("Solar", point.value), width: .fixed(3))
                        .foregroundStyle(themeColor(theme.amber))
                }
                .planTrack(window)
            }
        }
    }

    private func actionTrack(_ window: ClosedRange<Date>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Battery actions").font(.subheadline.weight(.semibold))
            if actions.isEmpty {
                Text("Action windows unavailable").foregroundStyle(.secondary)
            } else {
                Chart(actions) { action in
                    if let start = ISOTimestamp.parse(action.start), let end = ISOTimestamp.parse(action.end),
                       start < end, start < window.upperBound, end > window.lowerBound {
                        BarMark(xStart: .value("Start", max(start, window.lowerBound)),
                                xEnd: .value("End", min(end, window.upperBound)), y: .value("Actions", "Plan"))
                            .foregroundStyle(by: .value("Action", DecisionReasonFormatting.actionLabel(action.action)))
                    }
                }
                .chartLegend(.hidden)
                .planTrack(window, height: 28)
                Text("Choose a time below to read the planned action.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var timeReadout: some View {
        DisclosureGroup(isExpanded: $showsReadout) {
            timeDetails
        } label: {
            Text("Read timeline by time").frame(minHeight: 44, alignment: .leading)
        }
        .onAppear { showsReadout = selectedDate != nil }
    }

    @ViewBuilder private var timeDetails: some View {
        if let date = focusedTime, let index = times.firstIndex(of: date) {
            VStack(alignment: .leading, spacing: 6) {
                timePicker(date, index: index)
                chargeReadings(at: date)
                let slot = slots.first { ISOTimestamp.parse($0.start) == date }
                let action = actions.first { block in
                    guard let start = ISOTimestamp.parse(block.start), let end = ISOTimestamp.parse(block.end) else {
                        return false
                    }
                    return date >= start && date < end
                }
                if let action {
                    LabeledContent("Planned action", value: DecisionReasonFormatting.actionLabel(action.action))
                } else if let slot {
                    LabeledContent("Battery action", value: DecisionReasonFormatting.actionLabel(slot.action))
                }
                LabeledContent("Electricity price", value: price(slot?.eurPerKwh))
                let solarPoint = solar.first { ISOTimestamp.parse($0.ts) == date }
                LabeledContent("Solar forecast", value: watts(solarPoint?.forecastW))
                if let measuredSolar = solarPoint?.actualW {
                    LabeledContent("Measured solar", value: watts(measuredSolar))
                }
                Button("Ask about this time") {
                    requestHelp(HelpTopic(title: String(localized: "Battery plan"),
                                          question: String(localized: "What is the battery doing at this time?"),
                                          status: action?.action ?? slot?.action, date: date))
                }
            }
        }
    }

    private func timePicker(_ date: Date, index: Int) -> some View {
        HStack {
            Button {
                selectedDate = times[index - 1]
            } label: {
                Image(systemName: "chevron.left").frame(minWidth: 44, minHeight: 44)
            }
            .disabled(index == 0)
            .accessibilityLabel("Previous time")
            Spacer(minLength: 0)
            Text(date.formatted(.dateTime.weekday(.abbreviated).hour().minute()))
                .font(.subheadline.weight(.semibold))
                .accessibilityIdentifier("dashboard.plan.selectedTime")
            Spacer(minLength: 0)
            Button {
                selectedDate = times[index + 1]
            } label: {
                Image(systemName: "chevron.right").frame(minWidth: 44, minHeight: 44)
            }
            .disabled(index == times.count - 1)
            .accessibilityLabel("Next time")
        }
        .padding(.horizontal, 4)
        .emsControlSurface(theme)
    }

    private func chargeReadings(at date: Date) -> some View {
        Group {
            LabeledContent("Measured", value: EnergyFlow.batteryPercent(actual.first { ISOTimestamp.parse($0.ts) == date }?.socPct))
            LabeledContent("Forecast", value: EnergyFlow.batteryPercent(forecast.first { ISOTimestamp.parse($0.ts) == date }?.socPct))
        }
    }

    private var focusedTime: Date? {
        guard let window else { return nil }
        if let selectedDate, window.contains(selectedDate) {
            return times.min { abs($0.timeIntervalSince(selectedDate)) < abs($1.timeIntervalSince(selectedDate)) }
        }

        if let latestMeasurement = chargeTimes(actual, in: window).max() {
            return latestMeasurement
        }
        let forecastTimes = chargeTimes(forecast, in: window)
        return forecastTimes.filter { $0 >= referenceDate }.min() ?? forecastTimes.max() ?? times.first
    }

    private func chargeTimes(_ points: [BatteryPlanPoint], in window: ClosedRange<Date>) -> [Date] {
        points.compactMap { point in
            guard point.socPct != nil, let date = ISOTimestamp.parse(point.ts), window.contains(date) else {
                return nil
            }
            return date
        }
    }

    private struct Sample: Identifiable {
        let date: Date
        let value: Double
        var id: Date { date }
    }

    private func socRuns(in points: [BatteryPlanPoint], window: ClosedRange<Date>) -> [[Sample]] {
        var runs: [[Sample]] = []
        var run: [Sample] = []
        for point in points {
            if let date = ISOTimestamp.parse(point.ts), window.contains(date), let value = point.socPct {
                run.append(Sample(date: date, value: value))
            } else if !run.isEmpty {
                runs.append(run)
                run = []
            }
        }
        if !run.isEmpty { runs.append(run) }
        return runs
    }
}

private extension View {
    func planTrack(_ window: ClosedRange<Date>, height: CGFloat = 48) -> some View {
        chartXScale(domain: window)
            .chartXAxis(.hidden)
            .chartYAxis(.hidden)
            .frame(height: height)
            .clipped()
            .accessibilityHidden(true)
    }
}

// Advisory car-charging panel (GET /api/car/plan). Progressive: prompt for a SoC anchor, then a
// weekly schedule, then show the cheapest plug-in windows. Writes the SoC anchor via POST
// /api/car/soc and refreshes the dashboard on success.
struct CarPanel: View {
    @Environment(DashboardStore.self) private var dashboardStore
    let carPlan: CarPlanSnapshot
    let theme: EMSTheme
    @Binding var showBatteryEditorOnArrival: Bool

    @State private var sliderValue: Double = 50
    @State private var isSubmitting = false
    @State private var errorMessage: String?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showReanchor = false
    @State private var showCarSettings = false
    @State private var windowsExpanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            if let vehicle = carPlan.tibberVehicle {
                if vehicle.status != "current" || carPlan.departureState == .waiting {
                    TibberVehicleReading(value: vehicle)
                }
            } else if let issue = carPlan.vehicleIssue {
                Text(issue == "unavailable"
                     ? goalText("De accustand is niet beschikbaar. Controleer de koppeling of vul het percentage in.",
                                "Battery level unavailable. Check the connection or enter the percentage.")
                     : goalText("De laatste accustand is verouderd. Vul het huidige percentage in.",
                                "The last battery reading is out of date. Enter the current percentage."))
                    .font(.footnote).foregroundStyle(themeColor(theme.warningText))
            } else if carPlan.carMeterConfigured == false && carPlan.soc?.sourceLabel == nil {
                meterHint
            }

            if carPlan.pausedForAway == true {
                Text("away.carPaused").font(.footnote)
            } else if carPlan.skipToday?.active == true && carPlan.needsAnchor == true {
                Text(goalText("Laadadvies voor vandaag overgeslagen", "Charging advice skipped for today")).font(.footnote)
            } else if carPlan.needsAnchor == true || (carPlan.tibberVehicle != nil && carPlan.departureState == .waiting) {
                if carPlan.tibberVehicle != nil {
                    Text(goalText("Zonder actuele accustand kan EMS je vertrekdoel nog niet beoordelen.", "EMS needs a recent battery reading to check your departure target."))
                        .font(.subheadline)
                    Button {
                        showCarSettings = true
                    } label: {
                        Label(goalText("Tibber-koppeling bekijken", "View Tibber connection"),
                              systemImage: "link").frame(minHeight: 44)
                    }
                    .sheet(isPresented: $showCarSettings) { SettingsView(initialPage: .car) }
                    if carPlan.canOperate != false {
                        DisclosureGroup(goalText("Eenmalig zelf invullen", "Enter once manually")) {
                            Text(goalText("Een nieuwere stand van Tibber vervangt je invoer.",
                                          "A newer reading from Tibber replaces your entry.")).font(.footnote)
                            anchorPrompt(title: "What's the car's charge now?",
                                         subtitle: "Set the battery level so EMS can plan the cheapest time to charge.")
                        }
                    }
                } else if carPlan.canOperate == false {
                    Text("No car charge estimate is available.").font(.footnote)
                } else {
                    anchorPrompt(
                        title: "What's the car's charge now?",
                        subtitle: "Set the battery level so EMS can plan the cheapest time to charge."
                    )
                }
            } else if carPlan.needsSchedule == true {
                needsScheduleHint
            } else if let plan = carPlan.plan {
                fullPlan(plan)
            }
        }
        .padding(16)
        .residentPanel(theme)
        .onAppear {
            sliderValue = initialSlider
        }
        .onChange(of: showBatteryEditorOnArrival, initial: true) { _, show in
            guard show else { return }
            showReanchor = carPlan.tibberVehicle == nil
            showBatteryEditorOnArrival = false
        }
    }

    // MARK: sections

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Label("Car charging", systemImage: "bolt.car.fill")
                .font(.headline)
                .foregroundStyle(themeColor(theme.text))
            if let name = carName {
                Text(name)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(themeColor(theme.muted))
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var meterHint: some View {
        Label(
            "No EV meter is configured, so update the car level after driving or charging.",
            systemImage: "exclamationmark.triangle"
        )
        .font(.caption)
        .foregroundStyle(themeColor(theme.warningText))
        .fixedSize(horizontal: false, vertical: true)
    }

    private var needsScheduleHint: some View {
        VStack(alignment: .leading, spacing: 8) {
            socRow
            Label(
                "Set a weekly minimum under Charging schedule to get a charging plan.",
                systemImage: "calendar.badge.plus"
            )
            .font(.footnote)
            .foregroundStyle(themeColor(theme.muted))
            .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func fullPlan(_ plan: CarPlanBody) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if plan.deadlines.isEmpty || carPlan.soc?.stale == true || carPlan.soc?.socPct == nil {
                socRow
            }
            if carPlan.canOperate != false { reanchorControl }
            if plan.deadlines.isEmpty, carPlan.provisionalPrices == true {
                Label("Provisional charging advice", systemImage: "clock")
                    .font(.footnote)
            }

            if carPlan.journey == nil, let advice = plan.advice, !advice.isEmpty, carPlan.soc?.stale != true {
                Text(dashboardStore.demoSessionActive ? String(localized: "Demo charging advice") : advice)
                    .font(.footnote)
                    .foregroundStyle(themeColor(theme.text))
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let hint = plan.negativePriceHint, !hint.isEmpty, carPlan.soc?.stale != true {
                Label(hint, systemImage: "bolt.fill")
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.warningText))
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !plan.windows.isEmpty, carPlan.soc?.stale != true {
                DisclosureGroup(isExpanded: $windowsExpanded) {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(plan.windows) { window in
                            windowRow(window)
                        }
                        if let total = plan.totalPlannedKwh, total > 0 {
                            Text("Total \(kwh(total)) · ≈ \(euro(plan.totalEstCostEur))")
                                .font(.caption)
                                .foregroundStyle(themeColor(theme.muted))
                        }
                    }
                    .padding(.top, 8)
                } label: {
                    Label(carPlan.journey == nil ? "Charge windows" : "Weekly schedule without household use", systemImage: "clock.arrow.circlepath")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(themeColor(theme.text))
                }
                .tint(themeColor(theme.muted))
            }
        }
    }

    private var socRow: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(percent(carPlan.soc?.socPct))
                .font(.title2.weight(.bold))
                .foregroundStyle(themeColor(theme.accent))
            Text("charge")
                .font(.caption)
                .foregroundStyle(themeColor(theme.muted))
            if let age = carPlan.soc?.ageHours {
                Text("· \(carChargeAge(age, source: carPlan.soc?.sourceLabel))")
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.muted))
            }
            Spacer(minLength: 8)
            if carPlan.soc?.stale == true {
                StatusBadge(text: "Stale", color: theme.amber, theme: theme)
            }
        }
    }

    private func windowRow(_ window: CarWindow) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(windowRange(window))
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(themeColor(theme.text))
                Spacer(minLength: 8)
                Text("\(kwh(window.batteryKwh)) · ≈ \(euro(window.estCostEur))")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(themeColor(theme.muted))
            }
            if let sun = window.solarSharePct, sun > 0 {
                Label("\(Int(sun))% from expected solar", systemImage: "sun.max.fill")
                    .font(.caption2)
                    .foregroundStyle(themeColor(theme.warningText))
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(themeColor(theme.secondaryPanel))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }

    @ViewBuilder
    private var reanchorControl: some View {
        if showReanchor {
            anchorPrompt(title: "Update the car's charge level", subtitle: nil)
        } else {
            Button {
                sliderValue = initialSlider
                errorMessage = nil
                withAnimation(EMSMotion.disclosure(reduceMotion)) { showReanchor = true }
            } label: {
                Label("Update charge level", systemImage: "pencil")
                    .font(.subheadline.weight(.semibold))
                    .padding(.horizontal, 14)
                    .frame(minHeight: 44)
                    .emsControlSurface(theme, interactive: true)
                    .foregroundStyle(themeColor(theme.accent))
            }
            .buttonStyle(.plain)
        }
    }

    private func anchorPrompt(title: String, subtitle: String?) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(themeColor(theme.text))
            if let subtitle {
                Text(subtitle)
                    .font(.footnote)
                    .foregroundStyle(themeColor(theme.muted))
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack {
                Text("Charge level")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(themeColor(theme.muted))
                Spacer()
                Text("\(Int(sliderValue.rounded()))%")
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(themeColor(theme.accent))
            }
            Slider(value: $sliderValue, in: 0 ... 100, step: 5)
                .tint(themeColor(theme.accent))
                .disabled(isSubmitting)
                .accessibilityLabel("Car charge level")
                .accessibilityValue("\(Int(sliderValue.rounded())) percent")

            if let errorMessage {
                Label(errorMessage, systemImage: "exclamationmark.triangle")
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.error))
                    .fixedSize(horizontal: false, vertical: true)
            }

            Button {
                Task { await submit() }
            } label: {
                HStack(spacing: 8) {
                    if isSubmitting { ProgressView().controlSize(.small) }
                    Text(isSubmitting ? "Setting…" : "Set charge level")
                }
                .font(.footnote.weight(.semibold))
                .foregroundStyle(themeColor(theme.accent))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 10)
                .background(themeColor(theme.accent).opacity(0.16))
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
            .buttonStyle(.plain)
            .disabled(isSubmitting)
        }
    }

    // MARK: actions

    private func submit() async {
        errorMessage = nil
        guard let client = dashboardStore.client else {
            // Demo / disconnected: no server to write to, so just collapse the editor.
            withAnimation(EMSMotion.disclosure(reduceMotion)) { showReanchor = false }
            return
        }
        isSubmitting = true
        defer { isSubmitting = false }
        do {
            _ = try await client.setCarSoc(pct: Int(sliderValue.rounded()))
            withAnimation(EMSMotion.disclosure(reduceMotion)) { showReanchor = false }
            await dashboardStore.refresh()
        } catch {
            errorMessage = (error as? LocalizedError)?.errorDescription
                ?? "Couldn't set the car's charge level."
        }
    }

    // MARK: helpers

    private var carName: String? {
        var parts: [String] = []
        if let car = carPlan.car {
            let label = [car.brand, car.model].compactMap(\.self).joined(separator: " ")
            if !label.isEmpty { parts.append(label) }
        }
        if let kw = carPlan.effectiveKw, kw == 0 {
            parts.append(goalText("Controleer de fasen en laadgroep bij Mijn huis", "Check phases and circuit in My home"))
        } else if let kw = carPlan.effectiveKw {
            if let phases = carPlan.chargingPhases {
                parts.append(phases == 1 ? goalText("1 fase", "1 phase") : goalText("3 fasen", "3 phases"))
            }
            parts.append("\(kw.formatted(.number.precision(.fractionLength(0 ... 2)))) kW")
            if let minimum = carPlan.minimumKw {
                parts.append(goalText("Zonneladen vanaf", "Solar charging from") + " \(minimum.formatted()) kW")
            }
        }
        let joined = parts.joined(separator: " · ")
        return joined.isEmpty ? nil : joined
    }

    private var initialSlider: Double {
        let base = carPlan.soc?.anchorPct ?? carPlan.soc?.socPct ?? 50
        return (min(max(base, 0), 100) / 5).rounded() * 5
    }

    private var carClock: Date.FormatStyle {
        let zone = carPlan.timeZone.flatMap(TimeZone.init(identifier:)) ?? .current
        return Date.FormatStyle(timeZone: zone).hour().minute()
    }

    private func windowRange(_ window: CarWindow) -> String {
        guard let start = window.start.flatMap(ISOTimestamp.parse) else { return "Charge window" }
        let startLabel = start.formatted(carClock.weekday(.abbreviated))
        if let end = window.end.flatMap(ISOTimestamp.parse) {
            return "\(startLabel)–\(end.formatted(carClock))"
        }
        return startLabel
    }
}

private struct StatusBadge: View {
    let text: String
    let color: HexColor
    let theme: EMSTheme

    var body: some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .foregroundStyle(themeColor(theme.text))
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(themeColor(color).opacity(0.18))
            .clipShape(Capsule())
            .overlay {
                Capsule().stroke(themeColor(color), lineWidth: 1)
            }
    }
}

// Turn a raw battery-mode/intent code into a short homeowner word; empty/unknown → "Auto".
// Physical `discharge` (car cover / forced DISCHARGE) = Powering the house — not full-speed.
// Reserve "Full-speed discharge" for the API action `full_speed_discharge` (export path).
private func humanizeMode(_ raw: String?) -> String {
    guard let raw, !raw.isEmpty, raw != "--" else { return "Auto" }
    switch raw {
    case "self_consumption", "auto", "allow_self_consumption", "discharge_for_load", "self_consume":
        return "Self-consumption"
    case "grid_charge", "grid_charge_to_target", "charge": return "Grid charge"
    case "discharge": return "Powering the house"
    case "full_speed_discharge": return "Full-speed discharge"
    case "hold", "hold_reserve": return "Holding"
    case "idle": return "Idle"
    default: return raw.replacingOccurrences(of: "_", with: " ").capitalized
    }
}

private func percent(_ value: Double?) -> String {
    guard let value else { return "--" }
    return "\(value.formatted(.number.precision(.fractionLength(0...1))))%"
}

private func watts(_ value: Double?) -> String {
    guard let value else { return "--" }
    return "\(value.formatted(.number.precision(.fractionLength(0)))) W"
}

private func kwh(_ value: Double?) -> String {
    guard let value else { return "--" }
    return "\(value.formatted(.number.precision(.fractionLength(0...1)))) kWh"
}

private func euro(_ value: Double?) -> String {
    guard let value else { return "--" }
    return value.formatted(.currency(code: "EUR"))
}

private func price(_ value: Double?) -> String {
    guard let value else { return "--" }
    return "\(value.formatted(.currency(code: "EUR")))/kWh"
}


/// Homeowner review gap 2: hold full, charge now, back to automatic. At home with a LAN login;
/// away only when the admin allowed this phone (the server checks, the app explains a refusal).
struct BatteryControlSheet: View {
    let client: APIClient
    let watchOnly: Bool
    let onChange: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var override: BatteryOverrideState?
    @State private var mustCharge: MustChargeState?
    @State private var loadingControl = true
    @State private var holdHours = 4
    @State private var targetSoc = 80
    @State private var notifyRisk = true
    @State private var notifySuccess = false
    @State private var preview: GoalUpdate?
    @State private var selectedOption: ChargeOption?
    @State private var reviewChoice = false
    @State private var controlRevision = 0
    @State private var checking = false
    @State private var readyAt = Date().addingTimeInterval(2 * 3600)
    @State private var busy = false
    @State private var message: LocalizedStringKey?
    @State private var succeeded = 0
    @State private var failed = 0

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if override?.isHoldingFull == true, let until = override?.expiresAt.flatMap(Self.date) {
                        Label("battery.control.holdingUntil \(until.formatted(date: .omitted, time: .shortened))",
                              systemImage: "lock.fill")
                    }
                    if let goal = mustCharge, goal.hasRequest {
                        if let cap = goal.priceLimit {
                            Text(goalText("Prijsgrens voor dit doel", "Price limit for this goal") + " · " +
                                 cap.formatted(.currency(code: "EUR")) + "/kWh")
                        }
                        if let target = goal.targetSoc, let deadline = goal.deadline.flatMap(Self.date) {
                            Label("battery.control.goal \(Int(target)) \(deadline.formatted(date: .abbreviated, time: .shortened))",
                                  systemImage: "clock")
                        } else {
                            Label("battery.control.request", systemImage: "clock")
                        }
                        if goal.watchOnly ?? watchOnly {
                            Text("battery.control.saved")
                        } else if override?.active == true {
                            Text("battery.control.priority")
                        } else if goal.targetMet == true {
                            Text("battery.control.met")
                        }
                        if let warning = goal.planningWarning, override?.active != true {
                            Label(warning, systemImage: "exclamationmark.triangle")
                                .foregroundStyle(.orange)
                        }
                    } else if loadingControl {
                        ProgressView()
                    } else if mustCharge == nil || override == nil {
                        Text("battery.control.unknown")
                    } else if override?.active == false {
                        Label("battery.control.automatic", systemImage: "sparkles")
                    } else if override?.isHoldingFull != true {
                        Text("battery.control.priority")
                    }
                } header: {
                    Text("battery.control.now")
                }
                Section {
                    Stepper("battery.control.hours \(holdHours)", value: $holdHours,
                            in: 1...BatteryControl.maxHoldHours)
                    Button("battery.control.hold") { run { _ = try await client.holdBatteryFull(hours: holdHours) } }
                        .accessibilityIdentifier("batteryControl.hold")
                } header: {
                    Text("battery.control.holdTitle")
                } footer: {
                    Text("battery.control.holdHint")
                }
                Section {
                    Stepper("battery.control.target \(targetSoc)", value: $targetSoc, in: min(50, targetSoc)...100, step: 1)
                    DatePicker("battery.control.readyAt", selection: $readyAt, displayedComponents: .hourAndMinute)
                    VStack(alignment: .leading, spacing: 6) {
                        if checking {
                            ProgressView(goalText("Haalbaarheid berekenen…", "Checking feasibility…"))
                        } else if let preview {
                            Label(preview.caption, systemImage: preview.state == "risk"
                                  ? "exclamationmark.triangle" : "clock")
                            Text(preview.explanation).font(.subheadline).foregroundStyle(.secondary)
                            if let choices = preview.options, choices.count == 1, let first = choices.first {
                                LabeledContent(goalText("Geschatte netlaadkosten", "Estimated grid charging cost"),
                                               value: first.costEur.formatted(.currency(code: "EUR")))
                            }
                            if let choices = preview.options, choices.count > 1, preview.revision != nil {
                                ChargeChoices(options: choices, selected: $selectedOption)
                            }
                            if let later = preview.suggestedDeadline.flatMap(ISOTimestamp.parse) {
                                Button(goalText("Kies ", "Use ") + later.formatted(date: .abbreviated, time: .shortened)) {
                                    readyAt = later
                                }.buttonStyle(.borderless)
                            }
                            if let lower = preview.suggestedPct {
                                Button(goalText("Kies ", "Use ") + "\(lower)%") { targetSoc = lower }
                                    .buttonStyle(.borderless)
                            }
                        } else {
                            Text(goalLabel("pending")).foregroundStyle(.secondary)
                        }
                    }
                    .task(id: "\(targetSoc)-\(readyAt.timeIntervalSince1970)-\(loadingControl)-\(controlRevision)") {
                        guard !loadingControl else { return }
                        checking = true
                        selectedOption = nil
                        reviewChoice = false
                        preview = nil
                        try? await Task.sleep(for: .milliseconds(300))
                        guard !Task.isCancelled else { return }
                        let update = try? await client.previewCharge(
                            targetSoc: targetSoc, deadline: APIClient.nextOccurrence(of: readyAt))
                        guard !Task.isCancelled else { return }
                        preview = update
                        checking = false
                    }
                    if !(mustCharge?.watchOnly ?? watchOnly) {
                        Toggle(goalText("Waarschuw bij risico", "Warn if at risk"), isOn: $notifyRisk)
                        Toggle(goalText("Meld als het doel gehaald is", "Notify when reached"), isOn: $notifySuccess)
                    }
                    if let choice = selectedOption {
                        Button(goalText("Bekijk keuze", "Review choice")) { reviewChoice = true }
                            .confirmationDialog(goalText("Controleer je doel", "Review target"),
                                                isPresented: $reviewChoice, titleVisibility: .visible) {
                                Button(goalText("Bevestig laaddoel", "Confirm charge target")) { submitGoal(choice) }
                                Button(role: .cancel) { } label: { Text(goalText("Terug", "Back")) }
                            } message: { Text(choice.review(targetSoc)) }
                    } else {
                        Button("battery.control.charge") { submitGoal(nil) }
                            .accessibilityIdentifier("batteryControl.charge")
                    }
                } header: {
                    Text("battery.control.chargeTitle")
                } footer: {
                    Text("battery.control.chargeHint")
                }
                Section {
                    Button("battery.control.auto", role: .destructive) { run { try await client.returnToAutomatic() } }
                        .accessibilityIdentifier("batteryControl.auto")
                } footer: {
                    if let message { Text(message) }
                }
            }
            .disabled(busy || loadingControl)
            .refreshable { await load() }
            // A choice that went through feels like it; one that failed feels different.
            .sensoryFeedback(.success, trigger: succeeded)
            .sensoryFeedback(.warning, trigger: failed)
            .navigationTitle("battery.control.title")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
            .task {
                await load()
                if let goal = mustCharge, goal.hasRequest {
                    notifyRisk = goal.notifyRisk ?? true
                    notifySuccess = goal.notifySuccess ?? false
                    if let value = goal.targetSoc, (5...100).contains(value) {
                        targetSoc = Int(value)
                    }
                    if let date = goal.deadline.flatMap(Self.date) { readyAt = date }
                }
                loadingControl = false
            }
        }
    }

    private func load() async {
        override = try? await client.fetchOverride()
        mustCharge = try? await client.fetchMustCharge()
    }

    private func submitGoal(_ option: ChargeOption?) {
        let deadline = APIClient.nextOccurrence(of: readyAt)
        let revision = preview?.revision
        let target = targetSoc
        run(charge: true) {
            mustCharge = try await client.chargeNow(
                targetSoc: target, deadline: deadline, notifyRisk: notifyRisk,
                notifySuccess: notifySuccess, option: option, revision: revision)
        }
    }

    private func run(charge: Bool = false, _ action: @escaping () async throws -> Void) {
        busy = true
        message = "battery.control.sending"
        Task {
            defer { busy = false }
            var ok = false
            do {
                try await action()
                ok = true
                // Honest: in watch-only the choice is stored but the battery is not steered.
                if charge {
                    message = (mustCharge?.watchOnly ?? watchOnly)
                        ? "battery.control.saved" : "battery.control.request"
                } else {
                    message = watchOnly ? "battery.control.saved" : "battery.control.done"
                }
                if charge && (mustCharge?.planningWarning != nil || override?.active == true) {
                    failed += 1
                } else {
                    succeeded += 1
                }
                onChange()
            } catch BatteryControlFailure.notAllowedAway {
                message = "battery.control.notAllowed"
            } catch BatteryControlFailure.forbidden {
                message = "battery.control.forbidden"
            } catch BatteryControlFailure.refused {
                message = "battery.control.refused"
            } catch RemoteAccessFailure.notAvailableAway {
                message = "battery.control.notAllowed"
            } catch RemoteAccessFailure.homeLoginRequired {
                message = "battery.control.loginAtHome"
            } catch {
                message = "battery.control.failed"
            }
            if !ok { failed += 1 }
            await load()
            controlRevision += 1
        }
    }

    private static func date(_ iso: String) -> Date? {
        // Python isoformat may carry microseconds, which ISO8601DateFormatter does not take.
        let trimmed = iso.replacingOccurrences(of: #"\.\d+"#, with: "", options: .regularExpression)
        return ISO8601DateFormatter().date(from: trimmed)
    }

}

/// The battery ring on the status card (dashboard redesign phase 2): charge in the battery's teal,
/// a dashed tick at the reserve, and what the plan promises underneath.
private struct BatteryRingView: View {
    let soc: Double?
    let reserve: Double
    let caption: String?
    let liveCaption: String?
    let theme: EMSTheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let fraction = min(max((soc ?? 0) / 100, 0), 1)
        HStack(spacing: 10) {
            ZStack {
                Circle().stroke(themeColor(theme.muted).opacity(0.25), lineWidth: 5)
                Circle()
                    .trim(from: 0, to: fraction)
                    .stroke(themeColor(theme.accent), style: StrokeStyle(lineWidth: 5, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                    .animation(reduceMotion ? nil : .easeOut(duration: 0.32), value: fraction)
                Rectangle()
                    .fill(themeColor(theme.text))
                    .frame(width: 2, height: 10)
                    .offset(y: -25)
                    .rotationEffect(.degrees(min(max(reserve, 0), 100) * 3.6))
                    .opacity(0.8)
            }
            .frame(width: 54, height: 54)
            VStack(alignment: .leading, spacing: 2) {
                Text("Battery").font(.caption.weight(.semibold))
                Text(EnergyFlow.batteryPercent(soc))
                    .font(.headline)
                    .monospacedDigit()
                    .foregroundStyle(themeColor(theme.text))
                ZStack(alignment: .leading) {
                    Text(liveCaption ?? String(localized: "Forecast")).hidden()
                    if let caption { Text(caption) }
                }
                .font(.caption)
                .foregroundStyle(themeColor(theme.muted))
                .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Home battery")
        .accessibilityValue(soc.map { value in
            let reading = EnergyFlow.batteryPercent(value)
            return caption.map { reading + ", " + $0 } ?? reading
        } ?? String(localized: "Unavailable"))
        .accessibilityIdentifier("dashboard.metric.battery")
    }
}

/// The EMS server phrases a few status texts in one fixed language (mostly English, the
/// start-up reason in Dutch). The app follows the iPhone language, so these are translated
/// here from the stable cause key or the known server sentence. Unknown text, for example
/// from a newer EMS, is shown as the server sent it.
enum ServerCopy {
    static func watchReason(cause: String?, serverText: String) -> String {
        switch cause {
        case "observing": return String(localized: "server.watch.observing")
        case "mock": return String(localized: "server.watch.mock")
        case "config_dry_run": return String(localized: "server.watch.config")
        case "settings_dry_run":
            if serverText.hasPrefix("Apply & restart pending") {
                return String(localized: "server.watch.restartPending")
            }
            return String(localized: "server.watch.settings")
        case "unarmed": return String(localized: "server.watch.unarmed")
        case "no_live_prices": return String(localized: "server.watch.noLivePrices")
        case "no_live_devices": return String(localized: "server.watch.noLiveDevices")
        default: return serverText
        }
    }

    /// Headlines from `home_state` in ems/readiness.py.
    static func headline(_ text: String) -> String {
        switch text {
        case "Needs attention — battery or meter data is unavailable":
            return String(localized: "server.headline.attention")
        case "You're in manual control": return String(localized: "server.headline.manual")
        case "All good — the battery is running the house":
            return String(localized: "server.headline.allGood")
        case "Topping up the battery": return String(localized: "server.headline.toppingUp")
        case "Running the house on your battery": return String(localized: "server.headline.runningOnBattery")
        case "Holding the battery for later": return String(localized: "server.headline.holding")
        case "The battery is safe": return String(localized: "server.headline.safe")
        case "Watching — topping up the battery": return String(localized: "server.headline.watching.toppingUp")
        case "Watching — running the house on your battery":
            return String(localized: "server.headline.watching.runningOnBattery")
        case "Watching — holding the battery for later": return String(localized: "server.headline.watching.holding")
        case "Watching — the battery is running the house":
            return String(localized: "server.headline.watching.selfUse")
        case "Watching — the battery is safe": return String(localized: "server.headline.watching.safe")
        default: return text
        }
    }
}
