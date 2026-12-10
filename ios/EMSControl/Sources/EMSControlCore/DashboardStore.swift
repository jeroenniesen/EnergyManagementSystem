import Foundation
import Observation

@MainActor
@Observable
public final class DashboardStore {
    public var client: APIClient?
    public private(set) var snapshot: MobileDashboardSnapshot?
    public private(set) var monthlyFinance: FinanceSnapshot?
    public private(set) var washAdvicePrices: WashAdvicePrices?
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
            lastUpdatedAt: lastUpdatedAt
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

    public func refresh() async {
        guard let client else { return }
        // A live client means we left offline demo (login/restore/tests that reattach a client).
        // Clear the flag before fetch so failure/success can update stale state; in-flight races
        // after `useDemo()` are still dropped via `sessionGeneration`.
        if demoSessionActive {
            demoSessionActive = false
        }

        isLoading = true
        refreshGeneration += 1
        let refresh = refreshGeneration
        defer { if refresh == refreshGeneration { isLoading = false } }

        let generation = sessionGeneration
        do {
            let response = try await client.fetchDashboard()
            guard generation == sessionGeneration, refresh == refreshGeneration, !Task.isCancelled else { return }
            snapshot = response
            nextRefreshAt = response.generatedAt.addingTimeInterval(TimeInterval(response.cacheTTLSeconds))
            isStale = false
            lastUpdatedAt = Date()
            lastError = nil
        } catch APIClientError.httpStatus(401) {
            guard generation == sessionGeneration, refresh == refreshGeneration, !Task.isCancelled else { return }
            // The session/token is no longer valid. Bounce back to the login screen rather than
            // showing stale data behind a dead token. Keep the saved server URL (do NOT forget it)
            // so re-login can prefill it; drop the live client + snapshot so AppShellView shows
            // ConnectionView with the expiry prompt. Also clear the now-dead interactive-slot token:
            // it's expired anyway, and leaving it there is exactly the fuel the token-paste fallback
            // (ConnectionView.connectWithToken) could otherwise read and mis-treat as an access token.
            authFailed = true
            try? credentialStore.deleteToken(for: client.baseURL)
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
            lastError = String(describing: error)
            nextRefreshAt = Date().addingTimeInterval(refreshFailureRetryDelay)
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

    public func shouldRefresh(now: Date = Date()) -> Bool {
        guard let nextRefreshAt else { return snapshot == nil && client != nil }
        return now >= nextRefreshAt
    }

    public func refreshWhenDue(now: Date = Date()) async {
        guard shouldRefresh(now: now) else { return }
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

    public func noteInteractiveConnection() { interactiveConnection = true }

    public func refreshWashAdvice() async {
        guard let client else { return }
        let session = sessionGeneration
        washAdviceGeneration &+= 1
        let request = washAdviceGeneration
        guard let prices = try? await client.fetchWashAdvicePrices(),
              !Task.isCancelled, session == sessionGeneration, request == washAdviceGeneration,
              self.client?.baseURL == client.baseURL, self.client?.token == client.token else { return }
        washAdvicePrices = prices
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
        guard client == nil,
              let baseURL = try? credentialStore.lastBaseURL()
        else { return }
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
        if let snapshot {
            nextRefreshAt = nil
            publishDemoWidget(from: snapshot)
        }
        isStale = false
        lastUpdatedAt = Date()
        lastError = nil
    }

    private func publishDemoWidget(from snapshot: MobileDashboardSnapshot) {
        widgetConfig.clear()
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
        washAdvicePrices = nil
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
        invalidateLiveSession()
        if let client {
            try? credentialStore.deleteToken(for: client.baseURL)
            try? credentialStore.deleteWidgetToken(for: client.baseURL)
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
        requestWidgetTimelineReload()
    }
}
