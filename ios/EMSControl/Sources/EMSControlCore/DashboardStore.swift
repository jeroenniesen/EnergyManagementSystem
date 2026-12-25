import Foundation
import Network
import Observation

@MainActor
@Observable
public final class DashboardStore {
    public var client: APIClient?
    public private(set) var snapshot: MobileDashboardSnapshot?
    public private(set) var monthlyFinance: FinanceSnapshot?
    /// "Vandaag verbruikt" (dashboard alignment), refreshed on the 5-minute dashboard task.
    public private(set) var usageToday: UsageToday?
    public private(set) var usageTodayFetchedAt: Date?
    public private(set) var washAdvicePrices: WashAdvicePrices?
    /// "Stroom nu" (dashboard alignment) — same fetch as `washAdvicePrices`.
    public private(set) var priceOverview: PriceOverview?
    /// Shared 24 h wash advice from the server; `nil` (or no `horizonHours`) → local estimate.
    public private(set) var washAdviceAhead: ApplianceTipResponse?
    public private(set) var interactiveConnection = false
    public private(set) var isLoading = false
    public private(set) var isStale = false
    /// Wall-clock of the last successful dashboard fetch — drives B-09 "Laatst bekend" (#129).
    /// Nil until a successful contact (cold fail → "Laatst bekend —", never a fabricated time).
    public private(set) var lastUpdatedAt: Date?
    public private(set) var lastError: String?
    public private(set) var nextRefreshAt: Date?
    /// Set when an API call is rejected with 401 (the session token expired or was revoked). Drives
    /// the "your session expired — log in again" prompt on the connection screen. Cleared on any
    /// successful login / demo / forget.
    public private(set) var authFailed = false
    /// True while the reviewer offline demo session is active (`useDemo()`). Not derived from
    /// the snapshot host name — a live host containing "demo" must not look like offline demo.
    public private(set) var demoSessionActive = false
    public private(set) var connectionRoute: ConnectionRoute?
    public private(set) var remotePairingError: RemotePairingError?
    public private(set) var connectionRevision = 0
    public var isRemotelyPaired: Bool { remoteAccess.credentials != nil }
    public var isChangingRemotePairing: Bool { remoteAccess.isChanging }
    public var remotePairingID: UUID? { remoteAccess.credentials?.keyID }
    public var refreshAddress: URL? { remoteAccess.credentials?.lanURL ?? client?.baseURL }
    public var lanClient: APIClient? {
        guard let client, !client.usesDeviceAuthentication else { return nil }
        return client
    }

    /// Only installation reads may also use the paired phone's signed local client.
    public var installationReadClient: APIClient? {
        guard !demoSessionActive, let client, !client.isAway else { return nil }
        if client.usesDeviceAuthentication && connectionRoute != .home { return nil }
        return client
    }

    /// Do not wait for a cached away result to expire after rejoining the home network.
    public func recheckHomeConnection() async {
        guard !demoSessionActive, let pairing = remotePairingID, !isChangingRemotePairing else { return }
        await remoteAccess.invalidateRoute()
        guard await remoteAccess.route() == .home, !Task.isCancelled,
              remotePairingID == pairing, !isChangingRemotePairing, !demoSessionActive else { return }
        await refresh()
    }

    var remoteAccess = RemoteAccessSession()
    private var remoteFailure: RemoteAccessFailure?

    /// Bumped when leaving a live session (demo / forget / 401) so in-flight fetches cannot apply.
    private var sessionGeneration = 0
    private var refreshGeneration = 0
    private var washAdviceGeneration = 0

    /// B-09 presentation flags — hide live status card / alerts under the outage banner; cold fail
    /// (saved client, no snapshot) surfaces the same banner with `Laatst bekend —`.
    public var failureState: DashboardFailureState {
        DashboardFailureState.evaluate(
            isStale: isStale,
            hasSnapshot: snapshot != nil,
            hasClient: client != nil,
            authFailed: authFailed,
            lastError: lastError,
            lastUpdatedAt: lastUpdatedAt,
            remoteFailure: remoteFailure
        )
    }

    private let demoData: DemoDataStore
    private let credentialStore: CredentialStore
    private let widgetConfig: AppGroupConfigStore
    private let widgetSnapshotCache: WidgetSnapshotCache
    private let transport: any HTTPTransport
    private let refreshFailureRetryDelay: TimeInterval = 15

    public init(
        client: APIClient?,
        demoData: DemoDataStore = DemoDataStore(),
        credentialStore: CredentialStore = KeychainCredentialStore(),
        widgetConfig: AppGroupConfigStore = AppGroupConfigStore(),
        widgetSnapshotCache: WidgetSnapshotCache = WidgetSnapshotCache(),
        transport: HTTPTransport = URLSessionTransport()
    ) {
        self.client = client
        self.demoData = demoData
        self.credentialStore = credentialStore
        self.widgetConfig = widgetConfig
        self.widgetSnapshotCache = widgetSnapshotCache
        self.transport = transport
    }

    public func receiveAppearance(_ value: HouseAppearance?, authoritative: Bool = false) {
        guard authoritative || (value?.revision ?? 0) > (snapshot?.appearance?.revision ?? 0) else { return }
        snapshot?.appearance = value
    }

    public func refresh() async {
        guard client != nil || (isRemotelyPaired && !demoSessionActive) else { return }
        // A live client means we left offline demo (login/restore/tests that reattach a client).
        // Clear the flag before fetch so failure/success can update stale state; in-flight races
        // after `useDemo()` are still dropped via `sessionGeneration`.
        if demoSessionActive {
            demoSessionActive = false
        }

        isLoading = true
        refreshGeneration += 1
        let refresh = refreshGeneration
        let priorAppearance = snapshot?.appearance
        defer { if refresh == refreshGeneration { isLoading = false } }

        let generation = sessionGeneration
        var route: ConnectionRoute?
        do {
            route = isRemotelyPaired ? await remoteAccess.route() : nil
            guard generation == sessionGeneration, refresh == refreshGeneration, !Task.isCancelled else { return }
            if let route, let lanURL = remoteAccess.credentials?.lanURL {
                let lanToken = try? credentialStore.token(for: lanURL)
                connectionRoute = route
                try updateRoutedClient(route: route, lanToken: lanToken)
            }
            guard let client else { return }
            var response: MobileDashboardSnapshot
            do {
                response = try await client.fetchDashboard()
            } catch APIClientError.httpStatus(401) where route == .home && client.token?.isEmpty == false {
                guard generation == sessionGeneration, refresh == refreshGeneration, !Task.isCancelled else { return }
                try? credentialStore.deleteToken(for: client.baseURL)
                try updateRoutedClient(route: .home, lanToken: nil)
                guard let deviceClient = self.client else { return }
                response = try await deviceClient.fetchDashboard()
            }
            guard generation == sessionGeneration, refresh == refreshGeneration, !Task.isCancelled else { return }
            // Upgrade an existing installation on its first authenticated refresh.
            if widgetConfig.goalScope == nil { widgetConfig.newGoalScope() }
            // A house edit may finish while this dashboard request is in flight.
            if let current = snapshot?.appearance, current != priorAppearance,
               current.revision > (response.appearance?.revision ?? 0) {
                response.appearance = current
            }
            snapshot = response
            nextRefreshAt = response.generatedAt.addingTimeInterval(TimeInterval(response.cacheTTLSeconds))
            isStale = false
            lastUpdatedAt = Date()
            lastError = nil
            remoteFailure = nil
        } catch APIClientError.httpStatus(401) where self.client?.usesDeviceAuthentication != true {
            guard generation == sessionGeneration, refresh == refreshGeneration, !Task.isCancelled else { return }
            // The session/token is no longer valid. Bounce back to the login screen rather than
            // showing stale data behind a dead token. Keep the saved server URL (do NOT forget it)
            // so re-login can prefill it; drop the live client + snapshot so AppShellView shows
            // ConnectionView with the expiry prompt. Also clear the now-dead interactive-slot token:
            // it's expired anyway, and leaving it there is exactly the fuel the token-paste fallback
            // (ConnectionView.connectWithToken) could otherwise read and mis-treat as an access token.
            authFailed = true
            widgetConfig.clear()
            widgetSnapshotCache.clear()
            requestWidgetTimelineReload()
            if let client, client.token?.isEmpty == false { try? credentialStore.deleteToken(for: client.baseURL) }
            self.client = nil
            snapshot = nil
            nextRefreshAt = nil
            isStale = false
            lastUpdatedAt = nil
            lastError = nil
            invalidateLiveSession()
        } catch {
            guard generation == sessionGeneration, refresh == refreshGeneration, !Task.isCancelled else { return }
            // Keep lastUpdatedAt from the prior success so "Laatst bekend hh:mm" stays honest.
            isStale = snapshot != nil
            remoteFailure = error as? RemoteAccessFailure
            lastError = emsFailureMessage(error)
            nextRefreshAt = Date().addingTimeInterval(refreshFailureRetryDelay)
        }
        if route == .home, !Task.isCancelled {
            isLoading = false
            await remoteAccess.renewIfDue(route: .home)
        }
    }

    /// Primary auth flow (spec §7): username/password login, then provision the dedicated per-device
    /// widget ACCESS token from the fresh session and route THAT (never the session token) to the
    /// widget. On success the app rides the session token; the widget rides the access token.
    ///
    /// - Throws: the underlying error when *login itself* fails (401 → `APIClientError.httpStatus(401)`,
    ///   or a transport `URLError`) so the caller can distinguish bad credentials from an unreachable
    ///   server. A failure to provision the widget token is non-fatal — the session login still
    ///   completes and the next login re-mints the widget token (that is why it is `replace:true`).
    public func login(baseURL: URL, username: String, password: String, deviceName: String) async throws {
        let generation = sessionGeneration
        let session = try await APIClient(baseURL: baseURL, token: nil, transport: transport)
            .login(username: username, password: password)
        let liveClient = APIClient(baseURL: baseURL, token: session.token, transport: transport)

        var accessToken: String?
        do {
            let name = WidgetTokenName.make(deviceName: deviceName)
            accessToken = try await liveClient.provisionWidgetToken(name: name, tier: "view").token
        } catch {
            // Non-fatal: keep whatever widget token we already had (never the session token).
            accessToken = nil
        }

        // Interactive/session token → its own Keychain slot (the app rides it). Access token → the
        // separate widget slot + the app-group the widget reads. The session token is NEVER written
        // to the widget's app-group (spec §7 invariant).
        guard generation == sessionGeneration, !remoteAccess.isChanging else { throw CancellationError() }
        try credentialStore.saveLastBaseURL(baseURL)
        try credentialStore.saveToken(session.token, for: baseURL)
        if let accessToken {
            try? credentialStore.saveWidgetToken(accessToken, for: baseURL)
        }
        let widgetToken = accessToken ?? ((try? credentialStore.widgetToken(for: baseURL)) ?? nil)
        clearWidgetDemoState()
        widgetConfig.save(WidgetServerConfig(baseURL: baseURL, token: widgetToken))
        requestWidgetTimelineReload()

        authFailed = false
        demoSessionActive = false
        lastUpdatedAt = nil
        client = liveClient
        await refresh()
    }

    private func updateRoutedClient(route: ConnectionRoute, lanToken: String?) throws {
        let routed: APIClient
        do {
            routed = try remoteAccess.client(for: route, lanToken: lanToken)
        } catch {
            client = nil
            connectionRevision &+= 1
            throw error
        }
        if routed.baseURL != client?.baseURL || routed.token != client?.token
            || routed.usesDeviceAuthentication != client?.usesDeviceAuthentication {
            client = routed
            connectionRevision &+= 1
        }
    }

    public func prepareRemotePairing(_ raw: String) -> RemotePairingRequest? {
        guard !isChangingRemotePairing else { return nil }
        remotePairingError = nil
        do {
            return try remoteAccess.preparePairing(raw)
        } catch {
            remotePairingError = (error as? RemotePairingError) ?? .credentialStoreFailed
            return nil
        }
    }

    public func pairRemote(_ request: RemotePairingRequest, deviceName: String) async {
        guard !isChangingRemotePairing else { return }
        remotePairingError = nil
        do {
            try await remoteAccess.claim(request, name: deviceName)
        } catch {
            remotePairingError = (error as? RemotePairingError)
                ?? (error is URLError ? .connectionFailed : .credentialStoreFailed)
            return
        }
        resetForRemoteChange()
        if widgetConfig.isDemoModeActive {
            clearWidgetDemoState()
            requestWidgetTimelineReload()
        }
        await refresh()
    }

    public func unpairRemote() async {
        guard isRemotelyPaired, !isChangingRemotePairing else { return }
        remotePairingError = nil
        resetForRemoteChange()
        do {
            try await remoteAccess.unpair()
        } catch {
            remotePairingError = .credentialStoreFailed
        }
        restoreSavedServer()
        await refresh()
    }

    public func clearRemotePairingError() { remotePairingError = nil }

    public func sendRelayPushTest() async -> RelayPushTestOutcome {
        guard !demoSessionActive else { return .failed }
        return await remoteAccess.sendRelayPushTest()
    }

    public func syncRelayPush(_ registration: RelayPushRegistration?, pairingID: UUID) async {
        guard !demoSessionActive else { return }
        await remoteAccess.syncRelayPush(registration, pairingID: pairingID)
    }

    public func monitorNetworkChanges() async {
        let monitor = NWPathMonitor()
        let (changes, continuation) = AsyncStream<Void>.makeStream(bufferingPolicy: .bufferingNewest(1))
        monitor.pathUpdateHandler = { _ in continuation.yield(()) }
        continuation.onTermination = { _ in monitor.cancel() }
        monitor.start(queue: DispatchQueue(label: "EMSControl.network-path"))
        var pending: Task<Void, Never>?
        defer { pending?.cancel() }
        for await _ in changes {
            guard isRemotelyPaired, !demoSessionActive else { continue }
            pending?.cancel()
            refreshGeneration &+= 1
            await remoteAccess.invalidateRoute()
            pending = Task { await refresh() }
        }
    }

    public var goalScope: String { widgetConfig.goalScope ?? "" }

    private func resetForRemoteChange() {
        widgetConfig.newGoalScope()
        invalidateLiveSession()
        connectionRevision &+= 1
        client = nil
        snapshot = nil
        nextRefreshAt = nil
        authFailed = false
        demoSessionActive = false
        lastError = nil
        lastUpdatedAt = nil
        isStale = false
        remoteFailure = nil
        connectionRoute = nil
    }

    public func shouldRefresh(now: Date = Date()) -> Bool {
        guard let nextRefreshAt else {
            return snapshot == nil && (client != nil || (isRemotelyPaired && !demoSessionActive))
        }
        return now >= nextRefreshAt
    }

    public func refreshWhenDue(now: Date = Date()) async {
        guard !isLoading, shouldRefresh(now: now) else { return }
        await refresh()
    }

    public func refreshMonthlyFinance() async {
        guard let client else { return }
        let generation = sessionGeneration
        let finance = try? await client.fetchFinance(period: .month)
        guard !Task.isCancelled, generation == sessionGeneration,
              self.client?.baseURL == client.baseURL, self.client?.token == client.token else { return }
        monthlyFinance = finance
    }

    public func refreshUsageToday() async {
        guard let client else { return }
        let generation = sessionGeneration
        guard let usage = try? await client.fetchUsageToday(),
              !Task.isCancelled, generation == sessionGeneration,
              self.client?.baseURL == client.baseURL, self.client?.token == client.token else { return }
        usageToday = usage
        usageTodayFetchedAt = Date()
    }

    /// Today's usage, or `nil` once the local day has turned since it was fetched (yesterday's
    /// total must not sit under "today" until the next refresh).
    public func usageTodayIfCurrent(at now: Date, calendar: Calendar = .current) -> UsageToday? {
        guard let usage = usageToday, let fetched = usageTodayFetchedAt,
              calendar.isDate(fetched, inSameDayAs: now) else { return nil }
        return usage
    }

    public func noteInteractiveConnection() { interactiveConnection = true }

    public func refreshWashAdvice() async {
        guard let client else { return }
        let session = sessionGeneration
        washAdviceGeneration &+= 1
        let request = washAdviceGeneration
        async let priceData = try? client.fetchPriceData()
        async let aheadTip = try? client.fetchApplianceTipAhead()
        let (prices, ahead) = await (priceData, aheadTip)
        guard !Task.isCancelled, session == sessionGeneration, request == washAdviceGeneration,
              self.client?.baseURL == client.baseURL, self.client?.token == client.token else { return }
        if let prices {
            washAdvicePrices = prices.washAdvice
            priceOverview = prices.overview
        }
        if let ahead { washAdviceAhead = ahead }
    }

    /// The wash advice the card shows: the server's shared 24 h advice when this server offers
    /// it, otherwise the app's own price-only estimate (older servers).
    public func washAdvice(at now: Date) -> (advice: WashAdvice?, fromServer: Bool) {
        if let ahead = washAdviceAhead, ahead.horizonHours != nil {
            return (ahead.advice?.washAdvice(at: now), true)
        }
        return (washAdvicePrices?.advice(at: now), false)
    }

    /// Fallback connect path for a MANUALLY-PASTED access token (machine-token users), not the
    /// primary password login. `client` carries whatever token the app itself should ride to
    /// connect (this may be a fallback token read from the interactive/session Keychain slot when
    /// the paste field was empty — see `ConnectionView.connectWithToken`). `widgetAccessToken` is
    /// SEPARATE and must be a token the caller can prove is a dedicated access token — in practice
    /// only the literal, trimmed contents of the paste field, never anything read from the
    /// interactive/session slot. The signature enforces the spec §7 invariant at the call site
    /// rather than assuming it: pass `nil` and the widget's Keychain slot + app-group config are
    /// left completely untouched (no mirroring, no clearing); only a non-nil `widgetAccessToken` is
    /// written there. The password-login path uses `login(...)` instead, which provisions a
    /// dedicated widget access token itself and never leaks the session token to the widget.
    public func saveConnectedServer(client: APIClient, widgetAccessToken: String?) throws {
        authFailed = false
        try credentialStore.saveLastBaseURL(client.baseURL)
        if let token = client.token, !token.isEmpty {
            try credentialStore.saveToken(token, for: client.baseURL)
        }
        guard let widgetAccessToken, !widgetAccessToken.isEmpty else {
            if widgetConfig.load()?.baseURL != client.baseURL { widgetConfig.clear() }
            widgetConfig.newGoalScope()
            // No token here is known to be a dedicated access token — never mirror an
            // interactive/session token to the widget. Still clear leftover demo widget state so
            // a live reconnect does not keep a DEMO badge (#256 / Grok Medium 1).
            clearWidgetDemoState()
            requestWidgetTimelineReload()
            demoSessionActive = false
            return
        }
        try? credentialStore.saveWidgetToken(widgetAccessToken, for: client.baseURL)
        // Mirror {baseURL, token} into the shared app group so the home-screen widget can reach the
        // same server without its own onboarding (B-59). Best-effort: never fail a connect over it.
        clearWidgetDemoState()
        widgetConfig.save(WidgetServerConfig(baseURL: client.baseURL, token: widgetAccessToken))
        requestWidgetTimelineReload()
        demoSessionActive = false
    }

    public func restoreSavedServer() {
        guard client == nil, !remoteAccess.isChanging else { return }
        do {
            try remoteAccess.restore()
        } catch {
            remotePairingError = .credentialStoreFailed
        }
        guard !isRemotelyPaired, let baseURL = try? credentialStore.lastBaseURL() else { return }
        let token = try? credentialStore.token(for: baseURL)
        // Live client is back — drop any widget demo flag left after a force-quit in demo.
        clearWidgetDemoState()
        requestWidgetTimelineReload()
        demoSessionActive = false
        client = APIClient(baseURL: baseURL, token: token ?? nil)
    }

    public func useDemo() throws {
        invalidateLiveSession()
        client = nil
        authFailed = false
        demoSessionActive = true
        snapshot = try demoData.dashboardSnapshot()
        #if DEBUG && targetEnvironment(simulator)
        if let fixture = ProcessInfo.processInfo.environment["EMS_UI_CHARGER"] {
            snapshot?.carPlan.charger = try JSONDecoder.ems.decode(ChargerReading.self, from: Data(fixture.utf8))
        }
        #endif
        if let snapshot {
            nextRefreshAt = nil
            publishDemoWidget(from: snapshot)
        }
        isStale = false
        lastUpdatedAt = Date()
        lastError = nil
        remoteFailure = nil
        connectionRoute = nil
    }

    private func publishDemoWidget(from snapshot: MobileDashboardSnapshot) {
        widgetConfig.clear()
        widgetConfig.newGoalScope()
        widgetConfig.setDemoModeActive(true)
        widgetSnapshotCache.save(WidgetRenderData.make(from: snapshot, demo: true))
        requestWidgetTimelineReload()
    }

    private func clearWidgetDemoState() {
        widgetConfig.setDemoModeActive(false)
        widgetSnapshotCache.clear()
    }

    private func invalidateLiveSession() {
        sessionGeneration &+= 1
        isLoading = false
        monthlyFinance = nil
        usageToday = nil
        usageTodayFetchedAt = nil
        washAdvicePrices = nil
        priceOverview = nil
        washAdviceAhead = nil
        interactiveConnection = false
    }

    /// Clears widget demo state left after a force-quit while the in-memory demo session is gone.
    public func clearOrphanedWidgetDemoStateIfDisconnected() {
        guard client == nil, snapshot == nil else { return }
        guard widgetConfig.isDemoModeActive else { return }
        widgetConfig.setDemoModeActive(false)
        widgetSnapshotCache.clear()
        requestWidgetTimelineReload()
    }

    private func requestWidgetTimelineReload() {
        NotificationCenter.default.post(name: .emsWidgetTimelinesShouldReload, object: nil)
    }

    public func loadDemo() {
        do {
            try useDemo()
        } catch {
            client = nil
            snapshot = nil
            nextRefreshAt = nil
            isStale = false
            lastUpdatedAt = nil
            lastError = String(describing: error)
        }
    }

    public func forgetServer() {
        guard !isChangingRemotePairing else { return }
        let lanURL = remoteAccess.credentials?.lanURL ?? client?.baseURL
        do {
            try remoteAccess.forget()
        } catch {
            if isRemotelyPaired {
                remotePairingError = .credentialStoreFailed
                return
            }
        }
        invalidateLiveSession()
        if let lanURL {
            try? credentialStore.deleteToken(for: lanURL)
            try? credentialStore.deleteWidgetToken(for: lanURL)
        }
        try? credentialStore.deleteLastBaseURL()
        // Drop the widget's shared config + cached render too, so it returns to "Open EMS to connect".
        widgetConfig.clear()
        clearWidgetDemoState()
        client = nil
        snapshot = nil
        nextRefreshAt = nil
        isStale = false
        lastUpdatedAt = nil
        lastError = nil
        authFailed = false
        demoSessionActive = false
        remoteFailure = nil
        connectionRoute = nil
        remotePairingError = nil
        requestWidgetTimelineReload()
    }
}
