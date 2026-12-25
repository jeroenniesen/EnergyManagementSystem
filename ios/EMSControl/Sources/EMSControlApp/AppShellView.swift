import SwiftUI
import UIKit
import EMSControlCore

/// Custom controls only. Navigation, sheets and glass controls keep their native motion.
enum EMSMotion {
    static func feedback(_ reduced: Bool) -> Animation? {
        reduced ? nil : .easeOut(duration: 0.16)
    }

    static func disclosure(_ reduced: Bool) -> Animation? {
        reduced ? nil : .smooth(duration: 0.24, extraBounce: 0)
    }
}

struct EMSPressStyle: ButtonStyle {
    @Environment(\.accessibilityReduceMotion) private var reduced

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed && !reduced ? 0.98 : 1)
            .opacity(configuration.isPressed ? 0.84 : 1)
            .animation(reduced ? nil : .easeOut(duration: configuration.isPressed ? 0.08 : 0.16),
                       value: configuration.isPressed)
    }
}

struct AppShellView: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(NotificationRouter.self) private var notificationRouter
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @State private var chatStore = ChatStore(client: nil)
    @State private var insightsStore = InsightsStore(client: nil)
    @State private var activityStore = ActivityStore(client: nil)
    @State private var carStore = CarStore(client: nil)
    @State private var notificationsStore = NotificationsStore(client: nil)
    @State private var selectedTab: AppTab = .dashboard
    @State private var resumeTab: AppTab?
    @State private var savingsRequest = 0
    @State private var showsActivity = false
    @State private var showsWelcome = false
    @State private var showsPairingError = false
    @State private var pendingRemotePairing: RemotePairingRequest?
    @State private var helpTopic: HelpTopic?
    @AppStorage("introducedServerAddress") private var introducedServerAddress = ""
    @State private var carDestination: CarDashboardDestination?

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    var body: some View {
        ZStack {
            themeColor(theme.background)
                .ignoresSafeArea()

            if dashboardStore.snapshot == nil {
                ConnectionView()
            } else {
                TabView(selection: $selectedTab) {
                    DashboardView(
                        notificationsStore: notificationsStore,
                        openSavings: { period in
                            Task {
                                selectedTab = .insights
                                savingsRequest += 1
                                await insightsStore.openCurrentPeriod(period)
                            }
                        },
                        openCar: { destination in
                            carDestination = destination
                            selectedTab = .car
                        }
                    )
                        .tabItem { Label("Today", systemImage: "house.fill") }
                        .tag(AppTab.dashboard)
                    BatteryDaySheet(theme: theme, openActivity: { showsActivity = true })
                        .tabItem { Label("My day", systemImage: "calendar") }
                        .tag(AppTab.day)
                    CarView(store: carStore, dashboardDestination: $carDestination)
                        .tabItem { Label("Car", systemImage: "car.fill") }
                        .tag(AppTab.car)
                    InsightsView(store: insightsStore, notificationsStore: notificationsStore,
                                 savingsRequest: savingsRequest, openActivity: { showsActivity = true })
                        .tabItem { Label("Insights", systemImage: "chart.bar.fill") }
                        .tag(AppTab.insights)
                    ChatView(store: chatStore)
                        .tabItem { Label(goalText("Assistent", "Assistant"), systemImage: "message.fill") }
                        .tag(AppTab.chat)
                }
            }
        }
        // #483: a tapped push opens its tab, and closes an open car detail. Also on a cold start,
        // where the tap arrives before this view exists. (An open Settings sheet stays open.)
        .onChange(of: notificationRouter.navigationRevision) { _, _ in
            showsActivity = false
            carDestination = nil
            selectedTab = notificationRouter.selectedTab
        }
        .onAppear {
            if notificationRouter.hasOpenedNotification { selectedTab = notificationRouter.selectedTab }
        }
        .onChange(of: welcomeAddress, initial: true) { _, address in
            guard let address, address != introducedServerAddress else { return }
            showsWelcome = true
        }
        .sheet(isPresented: $showsWelcome, onDismiss: {
            if let address = welcomeAddress { introducedServerAddress = address }
        }) {
            if let snapshot = dashboardStore.snapshot {
                NavigationStack {
                    List {
                        Section {
                            LabeledContent("Connected server", value: snapshot.serverName)
                            if let charge = snapshot.status.socPct ?? snapshot.battery.aggregate?.socPct {
                                LabeledContent("Home battery", value: (charge / 100).formatted(.percent.precision(.fractionLength(0))))
                            } else {
                                Label("Waiting for battery readings", systemImage: "clock")
                            }
                            if snapshot.status.gridPowerW == nil {
                                Label("Waiting for grid readings", systemImage: "clock")
                            } else {
                                Label("Grid readings received", systemImage: "checkmark.circle")
                            }
                        }
                        Section {
                            switch snapshot.status.writingState {
                            case .live: Label("Live control", systemImage: "checkmark.circle")
                            case .watching: Label("Watch-only", systemImage: "eye")
                            case .starting: Label("Starting", systemImage: "clock")
                            }
                        }
                    }
                    .navigationTitle("Your EMS is connected")
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button("Done") { showsWelcome = false }
                        }
                    }
                }
            }
        }
        .environment(\.requestEMSHelp, { helpTopic = $0 })
        .sheet(item: $helpTopic) { topic in
            ChatView(store: chatStore, topic: topic)
        }
        .tint(themeColor(theme.accent))
        .onChange(of: dashboardStore.snapshot == nil) { _, disconnected in
            if disconnected {
                resumeTab = dashboardStore.authFailed ? selectedTab : nil
                helpTopic = nil
                showsWelcome = false
                notificationRouter.resetAfterDisconnect()
                Task { await LiveGoals.sync(dashboardStore) }
                selectedTab = .dashboard
                savingsRequest = 0
                carDestination = nil
            } else if let tab = resumeTab {
                selectedTab = tab
                resumeTab = nil
            }
        }
        .fullScreenCover(item: Binding(get: {
            dashboardStore.snapshot != nil && !showsWelcome ? notificationRouter.goalRequest : nil
        }, set: { notificationRouter.goalRequest = $0 })) { request in
            GoalDestination(request: request)
        }
        .onChange(of: dashboardStore.lastUpdatedAt) { _, _ in
            if let request = notificationRouter.goalRequest,
               let expected = request.link?.scope ?? request.scope,
               expected != dashboardStore.goalScope {
                notificationRouter.goalRequest = nil
            }
            Task { await LiveGoals.sync(dashboardStore) }
        }
        .onChange(of: dashboardStore.isStale) { _, _ in
            Task { await LiveGoals.sync(dashboardStore) }
        }
        .onOpenURL { url in
            if let link = GoalLink(url: url, scheme: Bundle.main.bundleIdentifier ?? "") {
                notificationRouter.openGoal(GoalRequest(subject: link.subject, link: link))
                return
            }
            if url.scheme?.lowercased() == RemotePairingLink.scheme {
                guard pendingRemotePairing == nil, !dashboardStore.isChangingRemotePairing else { return }
                pendingRemotePairing = dashboardStore.prepareRemotePairing(url.absoluteString)
                showsPairingError = dashboardStore.remotePairingError != nil
                return
            }
            guard url.scheme == Bundle.main.bundleIdentifier, url.host == "home" else { return }
            notificationRouter.openHome()
        }
        .sheet(item: $pendingRemotePairing) { request in
            NavigationStack {
                RemotePairingConfirmation(request: request) {
                    pendingRemotePairing = nil
                } confirm: {
                    pendingRemotePairing = nil
                    Task {
                        await dashboardStore.pairRemote(request, deviceName: UIDevice.current.model)
                        showsPairingError = dashboardStore.remotePairingError != nil
                    }
                }
            }
        }
        .alert("Remote access", isPresented: $showsPairingError) {
            Button("Done") { dashboardStore.clearRemotePairingError() }
        } message: {
            if let error = dashboardStore.remotePairingError {
                Text(LocalizedStringKey(error.messageKey))
            }
        }
        .task { await dashboardStore.monitorNetworkChanges() }
        .task {
            // UI-screenshot / preview hook: land straight on the demo dashboard when launched
            // with EMS_UI_DEMO=1 in the environment. Never fires on a normal launch.
            if ProcessInfo.processInfo.arguments.contains("-UITestingReset") {
                dashboardStore.forgetServer()
            }
            if ProcessInfo.processInfo.environment["EMS_UI_DEMO"] == "1" {
                dashboardStore.loadDemo()
                return
            }
            dashboardStore.restoreSavedServer()
            if dashboardStore.snapshot == nil, dashboardStore.client == nil {
                dashboardStore.clearOrphanedWidgetDemoStateIfDisconnected()
            }
            await dashboardStore.refresh()
        }
        .task(id: refreshLoopKey) {
            await runRefreshLoop()
        }
        .task(id: chatSessionKey) {
            await syncChatSession()
        }
        .task(id: insightsSessionKey) {
            await syncInsightsSession()
        }
        .task(id: activitySessionKey) {
            await syncActivitySession()
        }
        .task(id: carSessionKey) {
            await syncCarSession()
        }
        .task(id: notificationsSessionKey) {
            await syncNotificationsSession()
        }
        .sheet(isPresented: $showsActivity) {
            ActivityView(store: activityStore, recoveryItems: notificationsStore.items.filter {
                IncidentIdentity.recovered($0.key)
            })
            .task {
                if activityStore.client != nil {
                    async let activity: Void = activityStore.refresh()
                    async let notices: Void = notificationsStore.refresh()
                    _ = await (activity, notices)
                }
            }
        }
        .task(id: selectedTab) {
            if selectedTab == .insights, insightsStore.client != nil, insightsStore.report == nil, !insightsStore.isLoading {
                await insightsStore.refresh()
            }
            if selectedTab == .car, carStore.client != nil, !carStore.loaded {
                await carStore.refresh()
            }
        }
    }

    private var welcomeAddress: String? {
        guard dashboardStore.interactiveConnection, dashboardStore.snapshot != nil else { return nil }
        return dashboardStore.client?.baseURL.absoluteString
    }

    private var refreshLoopKey: String {
        "\(scenePhase)-\(dashboardStore.refreshAddress?.absoluteString ?? "none")"
    }

    private var chatSessionKey: String {
        let mode = dashboardStore.demoSessionActive ? "demo" : (dashboardStore.client == nil ? "disconnected" : "live")
        return "\(mode)-\(dashboardStore.connectionRevision)-\(dashboardStore.client?.baseURL.absoluteString ?? "none")"
    }

    private var insightsSessionKey: String {
        let mode = dashboardStore.demoSessionActive ? "demo" : (dashboardStore.client == nil ? "disconnected" : "live")
        return "\(mode)-\(dashboardStore.connectionRevision)-\(dashboardStore.client?.baseURL.absoluteString ?? "none")-\(dashboardStore.snapshot?.generatedAt.timeIntervalSince1970 ?? 0)"
    }

    private var activitySessionKey: String {
        let mode = dashboardStore.demoSessionActive ? "demo" : (dashboardStore.client == nil ? "disconnected" : "live")
        return "\(mode)-\(dashboardStore.connectionRevision)-\(dashboardStore.client?.baseURL.absoluteString ?? "none")-\(dashboardStore.snapshot?.generatedAt.timeIntervalSince1970 ?? 0)"
    }

    private var carSessionKey: String {
        let mode = dashboardStore.demoSessionActive ? "demo" : (dashboardStore.client == nil ? "disconnected" : "live")
        return "\(mode)-\(dashboardStore.connectionRevision)-\(dashboardStore.client?.baseURL.absoluteString ?? "none")"
    }

    private var notificationsSessionKey: String {
        let mode = dashboardStore.demoSessionActive ? "demo" : (dashboardStore.client == nil ? "disconnected" : "live")
        return "\(mode)-\(dashboardStore.connectionRevision)-\(dashboardStore.client?.baseURL.absoluteString ?? "none")"
    }

    private func syncChatSession() async {
        if dashboardStore.demoSessionActive {
            await chatStore.updateSession(client: nil, mode: .demo)
        } else if let client = dashboardStore.client {
            await chatStore.updateSession(client: client, mode: .live)
        } else {
            await chatStore.updateSession(client: nil, mode: .disconnected)
        }
    }

    private func syncInsightsSession() async {
        if dashboardStore.demoSessionActive, let snapshot = dashboardStore.snapshot {
            insightsStore.setDemo(report: snapshot.report, finance: snapshot.finance)
        } else if let client = dashboardStore.client {
            insightsStore.setClient(client)
        } else {
            insightsStore.setClient(nil)
        }
    }

    private func syncActivitySession() async {
        if dashboardStore.demoSessionActive {
            activityStore.setDemo()
        } else if let client = dashboardStore.client {
            activityStore.setClient(client)
        } else {
            activityStore.setClient(nil)
        }
    }

    private func syncCarSession() async {
        if dashboardStore.demoSessionActive {
            carStore.setDemo()
        } else if let client = dashboardStore.client {
            carStore.setClient(client)
        } else {
            carStore.setClient(nil)
        }
    }

    private func syncNotificationsSession() async {
        if dashboardStore.demoSessionActive {
            notificationsStore.setDemo()
        } else if let client = dashboardStore.client {
            notificationsStore.setClient(client)
            // Dashboard-resident content with no tab-select hook: load once per connection here
            // (pull-to-refresh and opening the list keep it fresh afterwards).
            if !notificationsStore.loaded {
                await notificationsStore.refresh()
            }
        } else {
            notificationsStore.setClient(nil)
        }
    }

    private func runRefreshLoop() async {
        guard scenePhase == .active else { return }
        while !Task.isCancelled {
            await dashboardStore.refreshWhenDue()
            let seconds = dashboardStore.nextRefreshAt.map { max(1, $0.timeIntervalSinceNow) } ?? 5
            let cappedSeconds = min(max(seconds, 1), 60)
            try? await Task.sleep(for: .seconds(cappedSeconds))
        }
    }
}

enum AppTab {
    case dashboard
    case insights
    case car
    case day
    case chat
}

extension View {
    func emsDemoBanner() -> some View {
        modifier(DemoModeBanner())
    }
}

private struct DemoModeBanner: ViewModifier {
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(\.colorScheme) private var colorScheme

    func body(content: Content) -> some View {
        let theme = colorScheme == .dark ? EMSTheme.dark : EMSTheme.light
        content.safeAreaInset(edge: .top, spacing: 0) {
            if dashboardStore.demoSessionActive,
               !ProcessInfo.processInfo.arguments.contains("-UITestingScreenshots") {
                banner(theme)
            }
        }
    }

    private func banner(_ theme: EMSTheme) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "play.rectangle.on.rectangle")
            Text(typeSize.isAccessibilitySize ? LocalizedStringKey("Demo") : "Demo mode · Sample data")
                .font(.subheadline.weight(.medium))
        }
        .foregroundStyle(themeColor(theme.text))
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 16)
        .padding(.vertical, 6)
        .background(themeColor(theme.secondaryPanel))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("demo.mode.banner")
        .accessibilityLabel("Demo mode active")
    }
}

func themeColor(_ color: HexColor) -> Color {
    Color(hex: color.hex)
}

private extension Color {
    init(hex: String) {
        let hex = hex.trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
        var value: UInt64 = 0
        Scanner(string: hex).scanHexInt64(&value)

        let red = Double((value >> 16) & 0xFF) / 255.0
        let green = Double((value >> 8) & 0xFF) / 255.0
        let blue = Double(value & 0xFF) / 255.0

        self.init(.sRGB, red: red, green: green, blue: blue, opacity: 1)
    }
}

// Keep navigation and toolbar material under system control. Apply native
// glass only to custom controls, never to the readings, charts or data cards.
extension View {
    @ViewBuilder
    func emsControlSurface<S: InsettableShape>(_ theme: EMSTheme, interactive: Bool = false,
                                               emphasized: Bool = false, in shape: S = Capsule()) -> some View {
        #if compiler(>=6.2)
        if #available(iOS 26, *) {
            glassEffect(interactive ? .regular.interactive() : .regular, in: shape)
        } else {
            legacyControlSurface(theme, emphasized: emphasized, shape: shape)
        }
        #else
        legacyControlSurface(theme, emphasized: emphasized, shape: shape)
        #endif
    }

    private func legacyControlSurface(_ theme: EMSTheme, emphasized: Bool, shape: some InsettableShape) -> some View {
        background(themeColor(theme.panel), in: shape)
            .overlay(shape.strokeBorder(themeColor(emphasized ? theme.text : theme.line),
                                            lineWidth: emphasized ? 2 : 1))
    }
}

extension View {
    /// Keep readings opaque. Only controls use the system glass material.
    func residentPanel(_ theme: EMSTheme, prominent: Bool = false) -> some View {
        labeledContentStyle(ResidentReadingStyle(theme: theme))
            .background(
                LinearGradient(colors: [themeColor(prominent ? theme.secondaryPanel : theme.panel),
                                        themeColor(theme.panel)], startPoint: .top, endPoint: .bottom),
                in: RoundedRectangle(cornerRadius: prominent ? 20 : 16, style: .continuous)
            )
    }
}

/// Keep the unit with its value. A narrow pane or larger type can move the
/// complete reading to a new line without shrinking either label.
struct ResidentReadingStyle: LabeledContentStyle {
    let theme: EMSTheme

    func makeBody(configuration: Configuration) -> some View {
        let value = configuration.content
            .monospacedDigit()
            .foregroundStyle(themeColor(theme.text))
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                configuration.label.fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 0)
                value.fixedSize(horizontal: true, vertical: false)
            }
            VStack(alignment: .leading, spacing: 4) {
                configuration.label.foregroundStyle(themeColor(theme.muted))
                value.fontWeight(.semibold)
            }
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .accessibilityElement(children: .combine)
    }
}

/// Segments and native picker labels have limited room for accessibility sizes.
/// The expanded menu label may wrap while retaining the same Picker binding.
struct ResidentPicker<Value: Hashable>: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let title: String
    @Binding var selection: Value
    let options: [Value]
    let theme: EMSTheme
    var useMenu = false
    let name: (Value) -> String

    private var picker: some View {
        Picker(title, selection: $selection) {
            ForEach(options, id: \.self) { option in
                Text(name(option)).tag(option)
            }
        }
    }

    var body: some View {
        if typeSize.isAccessibilitySize {
            Menu {
                picker.pickerStyle(.inline)
            } label: {
                HStack(spacing: 10) {
                    Text(name(selection))
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                    Image(systemName: "chevron.up.chevron.down")
                        .font(.footnote).accessibilityHidden(true)
                }
                .font(.subheadline.weight(.medium))
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .frame(minHeight: 44)
                .emsControlSurface(theme, interactive: true, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
            }
            .buttonStyle(.plain)
            .accessibilityLabel(title)
            .accessibilityValue(name(selection))
        } else if useMenu {
            picker.pickerStyle(.menu)
                .padding(.horizontal, 8)
                .frame(minHeight: 44)
                .emsControlSurface(theme, interactive: true)
        } else {
            picker.pickerStyle(.segmented)
        }
    }
}
