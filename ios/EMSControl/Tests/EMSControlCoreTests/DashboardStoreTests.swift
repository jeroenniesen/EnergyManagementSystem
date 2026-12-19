import Foundation
import XCTest
@testable import EMSControlCore

@MainActor
final class DashboardStoreTests: XCTestCase {
    func testNightlyForecastIsIndependentOfManualGoals() async throws {
        let data = Data(#"""
        {"nightly":{"deadline":"2026-01-16T06:00:00+00:00","watch_only":true,
          "state":"planned","projected_pct":100,
          "windows":[{"start":"2026-01-16T03:45:00Z","end":"2026-01-16T05:00:00Z"}]}}
        """#.utf8)
        let graph = try JSONDecoder.ems.decode(BatteryPlanGraph.self, from: data)
        XCTAssertEqual(graph.nightly?.projectedPct, 100)
        XCTAssertEqual(graph.nightly?.windows?.first?.start, "2026-01-16T03:45:00Z")
        XCTAssertTrue(graph.nightly?.watchOnly == true)
        XCTAssertNil(graph.chargeGoal)
        for json in ["{}", #"{"nightly":false}"#] {
            let legacy = try JSONDecoder.ems.decode(BatteryPlanGraph.self, from: Data(json.utf8))
            XCTAssertNil(legacy.nightly)
        }
    }

    func testRefreshKeepsStaleSnapshotAfterFailure() async throws {
        let good = DemoDataStore(bundle: .module)
        let store = DashboardStore(client: nil, demoData: good)
        try store.useDemo()
        let first = store.snapshot
        let lastGood = store.lastUpdatedAt

        store.client = APIClient(baseURL: URL(string: "http://127.0.0.1:1")!, transport: FailingTransport())
        await store.refresh()

        XCTAssertEqual(store.snapshot, first)
        XCTAssertTrue(store.isStale)
        // B-09 / #129: prior success time is preserved for "Laatst bekend hh:mm".
        XCTAssertEqual(store.lastUpdatedAt, lastGood)
        XCTAssertNotNil(store.lastUpdatedAt)
        XCTAssertTrue(store.failureState.showUnreachableBanner)
        XCTAssertTrue(store.failureState.hideLiveStatusCard)
        XCTAssertTrue(store.failureState.hideServerAlerts)
        XCTAssertEqual(store.failureState.lastContactAt, lastGood)
    }

    func testColdRefreshFailureLeavesNoStaleFlagAndNilLastUpdated() async throws {
        let store = DashboardStore(
            client: APIClient(
                baseURL: URL(string: "http://ems.local:8080")!,
                transport: FailingTransport()
            )
        )

        await store.refresh()

        XCTAssertNil(store.snapshot)
        XCTAssertFalse(store.isStale)
        XCTAssertNil(store.lastUpdatedAt)
        XCTAssertNotNil(store.lastError)
        XCTAssertTrue(store.failureState.showUnreachableBanner)
        XCTAssertNil(store.failureState.lastContactAt)
        XCTAssertEqual(formatLaatstBekend(store.failureState.lastContactAt), "Laatst bekend —")
    }

    func testSuccessfulRefreshSetsLastUpdatedAtAndClearsStale() async throws {
        let store = DashboardStore(
            client: APIClient(
                baseURL: URL(string: "http://ems.local:8080")!,
                transport: RoutingDashboardTransport()
            )
        )

        await store.refresh()

        XCTAssertNotNil(store.snapshot)
        XCTAssertFalse(store.isStale)
        XCTAssertNotNil(store.lastUpdatedAt)
        XCTAssertFalse(store.failureState.showUnreachableBanner)
        XCTAssertFalse(store.failureState.hideLiveStatusCard)
    }

    func testForgetServerClearsLastUpdatedAt() throws {
        let store = DashboardStore(client: nil, demoData: DemoDataStore(bundle: .module))
        try store.useDemo()
        XCTAssertNotNil(store.lastUpdatedAt)
        store.forgetServer()
        XCTAssertNil(store.snapshot)
        XCTAssertNil(store.nextRefreshAt)
        XCTAssertNil(store.lastUpdatedAt)
        XCTAssertFalse(store.failureState.showUnreachableBanner)
    }

    func testRefreshFailureSetsRetryDeadline() async throws {
        let store = DashboardStore(
            client: APIClient(
                baseURL: URL(string: "http://ems.local:8080")!,
                transport: FailingTransport()
            )
        )

        await store.refresh()

        XCTAssertFalse(store.shouldRefresh())
        XCTAssertNotNil(store.nextRefreshAt)
    }

    func testForgetServerClearsSnapshot() throws {
        let store = DashboardStore(client: nil, demoData: DemoDataStore(bundle: .module))
        try store.useDemo()
        store.forgetServer()
        XCTAssertNil(store.snapshot)
        XCTAssertNil(store.nextRefreshAt)
    }

    func testRefreshRecordsNextRefreshFromServerTTL() async throws {
        let before = Date()
        let store = DashboardStore(
            client: APIClient(
                baseURL: URL(string: "http://ems.local:8080")!,
                transport: RoutingDashboardTransport()
            )
        )

        await store.refresh()

        XCTAssertEqual(store.snapshot?.decision.homeState?.headline, "Watching - the battery is running the house")
        XCTAssertEqual(store.snapshot?.status.socPct, 55.0)
        XCTAssertEqual(store.snapshot?.report.scores.count, 3)
        XCTAssertEqual(store.snapshot?.finance.totals.savedEur, 0.01)
        XCTAssertGreaterThanOrEqual(store.nextRefreshAt ?? .distantPast, before.addingTimeInterval(10))
    }

    func testForgetServerDeletesStoredTokenForLiveClient() throws {
        let credentials = RecordingCredentialStore()
        let url = URL(string: "http://ems.local:8080")!
        let store = DashboardStore(
            client: APIClient(baseURL: url, token: "secret"),
            credentialStore: credentials
        )

        store.forgetServer()

        XCTAssertEqual(credentials.deletedURLs, [url])
        XCTAssertTrue(credentials.deletedLastBaseURL)
        XCTAssertNil(store.client)
        XCTAssertNil(store.snapshot)
    }

    func testForgetServerClearsWidgetKeychainAndAppGroup() throws {
        // #257: sign-out must wipe widget Keychain slot + App Group config.
        let credentials = RecordingCredentialStore()
        let url = URL(string: "http://ems.local:8080")!
        credentials.savedWidgetTokens[url] = "widget-access"
        let suite = "test.forget.widget.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        widgetConfig.save(WidgetServerConfig(baseURL: url, token: "widget-access"))
        XCTAssertNotNil(widgetConfig.load())
        let store = DashboardStore(
            client: APIClient(baseURL: url, token: "session"),
            credentialStore: credentials,
            widgetConfig: widgetConfig
        )

        store.forgetServer()

        XCTAssertEqual(credentials.deletedURLs, [url])
        XCTAssertEqual(credentials.deletedWidgetURLs, [url])
        XCTAssertTrue(credentials.deletedLastBaseURL)
        XCTAssertNil(widgetConfig.load())
        XCTAssertNil(store.client)
        XCTAssertNil(store.snapshot)
        XCTAssertFalse(store.authFailed)
    }

    func testSaveAndRestoreConnectedServerUsesCredentialStore() throws {
        let credentials = RecordingCredentialStore()
        let url = URL(string: "http://ems.local:8080")!
        let client = APIClient(baseURL: url, token: "secret")
        let store = DashboardStore(client: client, credentialStore: credentials)

        // "secret" here stands in for a literally-pasted token, so it is legitimately mirrored to
        // the widget too.
        try store.saveConnectedServer(client: client, widgetAccessToken: "secret")
        store.forgetServer()
        credentials.deletedURLs.removeAll()
        credentials.deletedLastBaseURL = false
        store.restoreSavedServer()

        XCTAssertEqual(credentials.savedBaseURL, url)
        XCTAssertEqual(credentials.savedTokens[url], "secret")
        XCTAssertEqual(credentials.savedWidgetTokens[url], "secret")
        XCTAssertEqual(store.client?.baseURL, url)
        XCTAssertEqual(store.client?.token, "secret")
    }

    // MARK: - CRITICAL fix: never mirror a session token to the widget via the token-paste fallback

    // Pins ConnectionView.connectWithToken's fallback path: the paste field is empty, so the app
    // connects using whatever is already saved in the interactive/SESSION Keychain slot for this
    // server — but that resolved token must NEVER be treated as an access token. The caller (mirrors
    // ConnectionView) passes `widgetAccessToken: nil`, and both the widget Keychain slot and the
    // app-group config must come out untouched (a pre-existing widget access token, from an earlier
    // successful password login, must be preserved exactly — not overwritten with the session token,
    // and not wiped either).
    func testSaveConnectedServerFallbackNeverMirrorsSessionTokenToWidget() throws {
        let credentials = RecordingCredentialStore()
        let url = URL(string: "http://ems.local:8080")!
        try credentials.saveToken("session-xyz", for: url) // interactive slot, e.g. from password login
        try credentials.saveWidgetToken("previous-access-token", for: url) // earlier widget provision

        let suite = "test.fallback.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        widgetConfig.save(WidgetServerConfig(baseURL: url, token: "previous-access-token"))

        let store = DashboardStore(client: nil, credentialStore: credentials, widgetConfig: widgetConfig)

        // Mirrors ConnectionView.connectWithToken: paste field empty → fall back to the saved
        // (session) token to connect the app.
        let fallbackToken = try credentials.token(for: url)
        let client = APIClient(baseURL: url, token: fallbackToken)

        try store.saveConnectedServer(client: client, widgetAccessToken: nil)

        // The app connects with the session token...
        XCTAssertEqual(credentials.savedTokens[url], "session-xyz")
        // ...but the widget Keychain slot and app-group config are untouched: still the OLD access
        // token, never the session token.
        XCTAssertEqual(credentials.savedWidgetTokens[url], "previous-access-token")
        XCTAssertEqual(widgetConfig.load()?.token, "previous-access-token")
        XCTAssertNotEqual(widgetConfig.load()?.token, "session-xyz")
    }

    func testRefreshWhenDueSkipsBeforeDeadlineAndRefreshesAfter() async throws {
        let transport = RoutingDashboardTransport()
        let store = DashboardStore(
            client: APIClient(
                baseURL: URL(string: "http://ems.local:8080")!,
                transport: transport
            )
        )

        await store.refresh()
        await store.refreshWhenDue(now: Date())
        XCTAssertEqual(transport.dashboardRefreshCount, 1)

        await store.refreshWhenDue(now: Date().addingTimeInterval(11))
        XCTAssertEqual(transport.dashboardRefreshCount, 2)
    }

    func testUseDemoClearsLiveClient() throws {
        let store = DashboardStore(
            client: APIClient(baseURL: URL(string: "http://ems.local:8080")!),
            demoData: DemoDataStore(bundle: .module)
        )

        try store.useDemo()

        XCTAssertNil(store.client)
        XCTAssertTrue(store.demoSessionActive)
        XCTAssertTrue(store.snapshot?.isDemo == true)
    }

    func testInFlightRefreshDoesNotClobberDemoSession() async throws {
        let transport = RoutingDashboardTransport()
        var openGate: AsyncStream<Void>.Continuation?
        transport.statusGate = AsyncStream { openGate = $0 }
        let arrived = expectation(description: "status GET reached the transport")
        transport.onStatusArrived = { arrived.fulfill() }

        let store = DashboardStore(
            client: APIClient(
                baseURL: URL(string: "http://ems.local:8080")!,
                transport: transport
            ),
            demoData: DemoDataStore(bundle: .module)
        )

        let refreshTask = Task { await store.refresh() }
        await fulfillment(of: [arrived], timeout: 2)
        try store.useDemo()
        let demoSoc = store.snapshot?.status.socPct
        openGate?.yield()
        openGate?.finish()
        await refreshTask.value

        XCTAssertTrue(store.demoSessionActive)
        XCTAssertNil(store.client)
        XCTAssertEqual(store.snapshot?.status.socPct, demoSoc)
        XCTAssertFalse(store.isStale)
        XCTAssertFalse(store.authFailed)
    }

    func testOlderFailureDoesNotReplaceSuccessfulRetry() async {
        let transport = RoutingDashboardTransport()
        let (gate, continuation) = AsyncStream<Void>.makeStream()
        transport.statusGate = gate
        transport.failFirstStatus = true
        let arrived = expectation(description: "the first status request is waiting")
        transport.onStatusArrived = { arrived.fulfill() }
        let client = APIClient(baseURL: URL(string: "http://ems.local:8080")!, transport: transport)
        let store = DashboardStore(client: client)

        let initialRefresh = Task { await store.refresh() }
        await fulfillment(of: [arrived], timeout: 2)
        await store.refresh()
        XCTAssertNotNil(store.snapshot)
        continuation.yield()
        continuation.finish()
        await initialRefresh.value

        XCTAssertNotNil(store.snapshot)
        XCTAssertNil(store.lastError)
        XCTAssertFalse(store.isStale)
        XCTAssertFalse(store.isLoading)
    }

    func testRestoreSavedServerClearsWidgetDemoFlag() throws {
        let suite = "test.restore.clears.demo.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        let widgetCache = WidgetSnapshotCache(defaults: defaults)
        let credentials = RecordingCredentialStore()
        let baseURL = URL(string: "http://ems.local:8080")!
        try credentials.saveLastBaseURL(baseURL)
        try credentials.saveToken("session-token", for: baseURL)
        widgetConfig.setDemoModeActive(true)
        widgetCache.save(.demoSample)

        let store = DashboardStore(
            client: nil,
            demoData: DemoDataStore(bundle: .module),
            credentialStore: credentials,
            widgetConfig: widgetConfig,
            widgetSnapshotCache: widgetCache
        )
        store.restoreSavedServer()

        XCTAssertNotNil(store.client)
        XCTAssertFalse(store.demoSessionActive)
        XCTAssertFalse(widgetConfig.isDemoModeActive)
        XCTAssertNil(widgetCache.load())
    }

    func testUseDemoPublishesWidgetDemoCacheAndFlag() throws {
        let suite = "test.demo.widget.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        let widgetCache = WidgetSnapshotCache(defaults: defaults)
        let store = DashboardStore(
            client: nil,
            demoData: DemoDataStore(bundle: .module),
            widgetConfig: widgetConfig,
            widgetSnapshotCache: widgetCache
        )

        try store.useDemo()

        XCTAssertTrue(widgetConfig.isDemoModeActive)
        XCTAssertNil(widgetConfig.load())
        let cached = try XCTUnwrap(widgetCache.load())
        XCTAssertEqual(cached.socPct, store.snapshot?.status.socPct)
        XCTAssertFalse(cached.verdict.live)
        XCTAssertTrue(cached.isDemo)
    }

    func testUseDemoDoesNotArmHotRefreshLoop() throws {
        let store = DashboardStore(
            client: nil,
            demoData: DemoDataStore(bundle: .module)
        )
        try store.useDemo()
        XCTAssertNil(store.nextRefreshAt)
    }

    func testClearOrphanedWidgetDemoStateWhenDisconnected() throws {
        let suite = "test.orphan.widget.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        let widgetCache = WidgetSnapshotCache(defaults: defaults)
        let store = DashboardStore(
            client: nil,
            widgetConfig: widgetConfig,
            widgetSnapshotCache: widgetCache
        )
        try store.useDemo()
        store.forgetServer()
        widgetConfig.setDemoModeActive(true)
        widgetCache.save(WidgetRenderData.sample)

        store.clearOrphanedWidgetDemoStateIfDisconnected()

        XCTAssertFalse(widgetConfig.isDemoModeActive)
        XCTAssertNil(widgetCache.load())
    }

    func testLoginClearsWidgetDemoCacheAfterDemoSession() async throws {
        let suite = "test.login.clears.demo.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        let widgetCache = WidgetSnapshotCache(defaults: defaults)
        let transport = LoginFlowTransport()
        let store = DashboardStore(
            client: nil,
            demoData: DemoDataStore(bundle: .module),
            credentialStore: RecordingCredentialStore(),
            widgetConfig: widgetConfig,
            widgetSnapshotCache: widgetCache,
            transport: transport
        )
        try store.useDemo()
        XCTAssertTrue(widgetConfig.isDemoModeActive)
        XCTAssertNotNil(widgetCache.load())

        let url = URL(string: "http://ems.local:8080")!
        try await store.login(baseURL: url, username: "jeroen", password: "hunter2000", deviceName: "iPhone")

        XCTAssertFalse(widgetConfig.isDemoModeActive)
        XCTAssertNil(widgetCache.load())
        XCTAssertNotNil(widgetConfig.load()?.baseURL)
    }

    func testLoadDemoRecordsErrorWhenDemoDataIsMissing() {
        let store = DashboardStore(
            client: APIClient(baseURL: URL(string: "http://ems.local:8080")!),
            demoData: DemoDataStore(bundle: Bundle(for: MissingBundleMarker.self))
        )

        store.loadDemo()

        XCTAssertNil(store.snapshot)
        XCTAssertNotNil(store.lastError)
        XCTAssertNil(store.client)
    }

    // MARK: - Username/password login + per-device widget token (spec §7)

    func testLoginStoresSessionTokenAndProvisionsWidgetAccessToken() async throws {
        let credentials = RecordingCredentialStore()
        let suite = "test.login.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        let transport = LoginFlowTransport()
        let store = DashboardStore(
            client: nil,
            credentialStore: credentials,
            widgetConfig: widgetConfig,
            transport: transport
        )
        let url = URL(string: "http://ems.local:8080")!

        try await store.login(baseURL: url, username: "jeroen", password: "hunter2000", deviceName: "Jeroen's iPhone")

        // Session token rides the interactive client + its own Keychain slot.
        XCTAssertEqual(store.client?.token, "session-xyz")
        XCTAssertEqual(credentials.savedTokens[url], "session-xyz")
        XCTAssertEqual(credentials.savedBaseURL, url)
        XCTAssertFalse(store.authFailed)
        XCTAssertNotNil(store.snapshot) // refresh() after login loaded /api/status

        // Access token rides the widget slot + app-group.
        XCTAssertEqual(credentials.savedWidgetTokens[url], "access-abc")
        XCTAssertEqual(widgetConfig.load()?.token, "access-abc")
        XCTAssertEqual(widgetConfig.load()?.baseURL, url)

        // Provisioning was replace:true under the sanitized per-device name.
        let tokenBody = try XCTUnwrap(transport.body(forPath: "/api/auth/tokens"))
        let tokenJSON = try JSONSerialization.jsonObject(with: tokenBody) as? [String: Any]
        XCTAssertEqual(tokenJSON?["replace"] as? Bool, true)
        XCTAssertEqual(tokenJSON?["name"] as? String, "iOS widget · Jeroen's iPhone")

        let loginBody = try XCTUnwrap(transport.body(forPath: "/api/auth/login"))
        let loginJSON = try JSONSerialization.jsonObject(with: loginBody) as? [String: Any]
        XCTAssertEqual(loginJSON?["username"] as? String, "jeroen")
        XCTAssertEqual(loginJSON?["password"] as? String, "hunter2000")
    }

    func testWidgetConfigCarriesAccessTokenNotSessionToken() async throws {
        let suite = "test.login.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        let store = DashboardStore(
            client: nil,
            credentialStore: RecordingCredentialStore(),
            widgetConfig: widgetConfig,
            transport: LoginFlowTransport()
        )

        try await store.login(
            baseURL: URL(string: "http://ems.local:8080")!,
            username: "jeroen",
            password: "hunter2000",
            deviceName: "iPhone"
        )

        XCTAssertEqual(widgetConfig.load()?.token, "access-abc")
        XCTAssertNotEqual(widgetConfig.load()?.token, "session-xyz")
    }

    // IMPORTANT fix pin: widget-token provisioning (`/api/auth/tokens`) fails, but login itself must
    // still succeed (session stored, app connected) — and, per the review's Minor, a pre-existing
    // app-group/widget access token must be PRESERVED rather than wiped or replaced with the session
    // token.
    func testLoginSucceedsWhenProvisioningFailsAndPreservesExistingWidgetToken() async throws {
        let credentials = RecordingCredentialStore()
        let url = URL(string: "http://ems.local:8080")!
        try credentials.saveWidgetToken("previous-access-token", for: url) // earlier successful provision

        let suite = "test.login.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        widgetConfig.save(WidgetServerConfig(baseURL: url, token: "previous-access-token"))

        let store = DashboardStore(
            client: nil,
            credentialStore: credentials,
            widgetConfig: widgetConfig,
            transport: LoginFlowTransport(tokenStatus: 500)
        )

        try await store.login(baseURL: url, username: "jeroen", password: "hunter2000", deviceName: "iPhone")

        // Login still succeeds even though provisioning the widget token failed.
        XCTAssertEqual(store.client?.token, "session-xyz")
        XCTAssertEqual(credentials.savedTokens[url], "session-xyz")
        XCTAssertFalse(store.authFailed)

        // The app-group token is NOT the session token...
        XCTAssertNotEqual(widgetConfig.load()?.token, "session-xyz")
        // ...and the pre-existing widget access token is preserved rather than removed.
        XCTAssertEqual(widgetConfig.load()?.token, "previous-access-token")
        XCTAssertEqual(credentials.savedWidgetTokens[url], "previous-access-token")
    }

    func testLoginFailureThrowsAndStoresNothing() async throws {
        let credentials = RecordingCredentialStore()
        let suite = "test.login.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let widgetConfig = AppGroupConfigStore(defaults: defaults)
        let store = DashboardStore(
            client: nil,
            credentialStore: credentials,
            widgetConfig: widgetConfig,
            transport: LoginFlowTransport(loginStatus: 401)
        )

        do {
            try await store.login(
                baseURL: URL(string: "http://ems.local:8080")!,
                username: "jeroen",
                password: "wrong",
                deviceName: "iPhone"
            )
            XCTFail("Expected login to throw on 401")
        } catch let error as APIClientError {
            XCTAssertEqual(error, .httpStatus(401))
        }

        XCTAssertTrue(credentials.savedTokens.isEmpty)
        XCTAssertTrue(credentials.savedWidgetTokens.isEmpty)
        XCTAssertNil(credentials.savedBaseURL)
        XCTAssertNil(widgetConfig.load())
        XCTAssertNil(store.client)
        XCTAssertNil(store.snapshot)
    }

    func testUnauthorizedRefreshBouncesToLoginAndKeepsSavedServer() async throws {
        let credentials = RecordingCredentialStore()
        let url = URL(string: "http://ems.local:8080")!
        try credentials.saveLastBaseURL(url)
        try credentials.saveToken("stale-session", for: url)
        let store = DashboardStore(
            client: APIClient(baseURL: url, token: "stale-session", transport: AllUnauthorizedTransport()),
            credentialStore: credentials
        )

        await store.refresh()

        XCTAssertTrue(store.authFailed)
        XCTAssertNil(store.client)
        XCTAssertNil(store.snapshot)
        XCTAssertFalse(store.isStale)
        // The saved server URL is NOT forgotten, so re-login can prefill it.
        XCTAssertFalse(credentials.deletedLastBaseURL)
        XCTAssertEqual(try credentials.lastBaseURL(), url)
        // Minor hardening: the now-dead interactive-slot token is cleared on the 401 bounce (it's
        // dead anyway), so it can't later be picked up by the token-paste fallback and
        // mis-mirrored to the widget.
        XCTAssertEqual(credentials.deletedURLs, [url])
    }
}

private struct FailingTransport: HTTPTransport {
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        throw URLError(.notConnectedToInternet)
    }
}

private final class RoutingDashboardTransport: HTTPTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var requestedPaths: [String] = []
    var statusGate: AsyncStream<Void>?
    var onStatusArrived: (@Sendable () -> Void)?
    var failFirstStatus = false
    var dashboardRefreshCount: Int {
        lock.withLock {
            requestedPaths.filter { $0 == "/api/status" }.count
        }
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let path = request.url?.path ?? ""
        let firstStatus = lock.withLock {
            let firstStatus = path == "/api/status" && !requestedPaths.contains(path)
            requestedPaths.append(path)
            return firstStatus
        }
        let data: Data
        switch path {
        case "/api/status":
            if firstStatus, let gate = statusGate {
                onStatusArrived?()
                for await _ in gate { break }
            }
            if firstStatus, failFirstStatus {
                throw URLError(.notConnectedToInternet)
            }
            data = statusJSON()
        case "/api/freshness":
            data = #"{"battery":"fresh","ev":"fresh","grid":"fresh","soc":"fresh","solar":"fresh"}"#.data(using: .utf8)!
        case "/api/decision":
            data = decisionJSON()
        case "/api/alerts":
            data = #"{"data_quality":"complete","alerts":[]}"#.data(using: .utf8)!
        case "/api/battery":
            data = #"{"current_mode":"auto","capabilities":null,"towers":[],"aggregate":null}"#.data(using: .utf8)!
        case "/api/charge-need":
            data = #"{"usable_kwh":10.8,"current_soc_pct":55.0,"current_kwh":5.94,"reserve_kwh":1.08,"target_kwh":9.51,"target_soc_pct":88.1,"deficit_kwh":3.57,"on_track":false,"reason":"Need more charge."}"#.data(using: .utf8)!
        case "/api/savings":
            data = #"{"today_eur":0.0}"#.data(using: .utf8)!
        case "/api/energy-story":
            data = energyStoryJSON()
        case "/api/report":
            data = reportJSON()
        case "/api/finance":
            data = financeJSON()
        default:
            data = #"{"detail":"unexpected path"}"#.data(using: .utf8)!
            return (data, HTTPURLResponse(url: request.url!, statusCode: 404, httpVersion: nil, headerFields: nil)!)
        }
        return (data, HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!)
    }
}

// Routes the login flow: /api/auth/login → session, /api/auth/tokens → access token, /api/status →
// a valid dashboard core (so the post-login refresh() populates a snapshot); everything else 404s
// (fetchDashboard tolerates those via its optional fallbacks). Records request bodies per path.
private final class LoginFlowTransport: HTTPTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var bodies: [String: Data] = [:]
    private let loginStatus: Int
    private let tokenStatus: Int

    init(loginStatus: Int = 200, tokenStatus: Int = 200) {
        self.loginStatus = loginStatus
        self.tokenStatus = tokenStatus
    }

    func body(forPath path: String) -> Data? {
        lock.withLock { bodies[path] }
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let path = request.url?.path ?? ""
        if let body = request.httpBody {
            lock.withLock { bodies[path] = body }
        }
        func respond(_ data: Data, _ status: Int) -> (Data, HTTPURLResponse) {
            (data, HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
        }
        switch path {
        case "/api/auth/login":
            if loginStatus != 200 {
                return respond(Data(#"{"detail":"invalid credentials"}"#.utf8), loginStatus)
            }
            return respond(#"{"token":"session-xyz","user":{"username":"jeroen","role":"admin"}}"#.data(using: .utf8)!, 200)
        case "/api/auth/tokens":
            if tokenStatus != 200 {
                return respond(Data(#"{"detail":"provisioning failed"}"#.utf8), tokenStatus)
            }
            return respond(#"{"token":"access-abc","name":"iOS widget"}"#.data(using: .utf8)!, 200)
        case "/api/status":
            return respond(statusJSON(), 200)
        default:
            return respond(#"{"detail":"unused in login flow"}"#.data(using: .utf8)!, 404)
        }
    }
}

// Rejects every request with 401 — models an expired/revoked session token.
private struct AllUnauthorizedTransport: HTTPTransport {
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        (Data(#"{"detail":"unauthorized"}"#.utf8),
         HTTPURLResponse(url: request.url!, statusCode: 401, httpVersion: nil, headerFields: nil)!)
    }
}

private final class RecordingCredentialStore: CredentialStore {
    var deletedURLs: [URL] = []
    var deletedWidgetURLs: [URL] = []
    var deletedLastBaseURL = false
    var savedBaseURL: URL?
    var savedTokens: [URL: String] = [:]
    var savedWidgetTokens: [URL: String] = [:]

    func saveToken(_ token: String, for baseURL: URL) throws {
        savedTokens[baseURL] = token
    }

    func token(for baseURL: URL) throws -> String? {
        savedTokens[baseURL]
    }

    func deleteToken(for baseURL: URL) throws {
        deletedURLs.append(baseURL)
    }

    func saveWidgetToken(_ token: String, for baseURL: URL) throws {
        savedWidgetTokens[baseURL] = token
    }

    func widgetToken(for baseURL: URL) throws -> String? {
        savedWidgetTokens[baseURL]
    }

    func deleteWidgetToken(for baseURL: URL) throws {
        deletedWidgetURLs.append(baseURL)
    }

    func saveLastBaseURL(_ baseURL: URL) throws {
        savedBaseURL = baseURL
    }

    func lastBaseURL() throws -> URL? {
        savedBaseURL
    }

    func deleteLastBaseURL() throws {
        deletedLastBaseURL = true
    }
}

private func statusJSON() -> Data {
    """
    {
      "dry_run": true,
      "dev_mode": "mock",
      "soc_pct": 55.0,
      "grid_power_w": 200.0,
      "solar_power_w": 0.0,
      "battery_power_w": 800.0,
      "house_load_w": 1000.0,
      "non_ev_load_w": 1000.0
    }
    """.data(using: .utf8)!
}

private func decisionJSON() -> Data {
    """
    {
      "intent": "allow_self_consumption",
      "desired_mode": "auto",
      "applied": false,
      "outcome": "dry_run",
      "reason": "dry-run: would set auto",
      "plan_reason": "running the house on the battery",
      "plan_reason_explained": "running the house on the battery",
      "override_active": false,
      "car_charging": false,
      "target_soc": null,
      "home_state": {
        "headline": "Watching - the battery is running the house",
        "tone": "watching",
        "simulated": true
      }
    }
    """.data(using: .utf8)!
}

private func energyStoryJSON() -> Data {
    """
    {
      "window": "next",
      "current_soc_pct": 55.0,
      "reserve_soc_pct": 10.0,
      "target_soc_pct": 88.1,
      "target_kwh": 9.5,
      "target_deadline": "2026-07-04T20:45:00+02:00",
      "current_price_eur_per_kwh": 0.12,
      "slots": [],
      "totals": {"import_kwh":0.0,"export_kwh":3.26,"solar_kwh":17.97,"charge_kwh":8.72,"grid_charge_kwh":0.0,"solar_charge_kwh":8.71,"discharge_kwh":5.16,"load_kwh":11.15,"grid_cost_eur":-0.62,"self_sufficiency_pct":100.0,"soc_start_pct":52.8,"soc_end_pct":81.2,"soc_min_pct":23.4,"soc_max_pct":100.0},
      "headline": "Next 24h - your solar fills the battery.",
      "trust_markers": ["Reserve respected"],
      "on_track": {"status":"ahead","actual_soc_pct":55.0,"target_soc_pct":88.1,"deficit_kwh":3.6,"message":"On track."},
      "recent_review": {"hours":3,"solar_actual_kwh":0.0,"solar_forecast_kwh":0.0,"solar_pct_of_forecast":null,"battery_charged_kwh":0.0,"battery_discharged_kwh":0.2,"message":"Last 3h: battery -0.2 kWh."}
    }
    """.data(using: .utf8)!
}

private func reportJSON() -> Data {
    """
    {
      "period": "day",
      "label": "2026-07-03",
      "partial": true,
      "flows": {"has_data": true, "self_sufficiency_pct": 80.0},
      "scores": [
        {"key": "self_consumption", "label": "Self-consumption", "value": 80.0, "raw": 80.0, "unit": "%", "explanation": "No solar this period."},
        {"key": "co2", "label": "CO2", "value": 80.0, "raw": 0.0, "unit": "kg", "explanation": "Avoided CO2."},
        {"key": "best_price", "label": "Best price", "value": 100.0, "raw": 0.12, "unit": "EUR/kWh", "explanation": "Prices were flat."}
      ],
      "series": []
    }
    """.data(using: .utf8)!
}

private func financeJSON() -> Data {
    """
    {
      "period": "day",
      "label": "2026-07-03",
      "partial": true,
      "days": [],
      "totals": {
        "grid_cost_eur": 0.01,
        "battery_cost_eur": 0.01,
        "saved_eur": 0.01,
        "grid_import_kwh": 0.05,
        "grid_export_kwh": 0.0,
        "days_with_prices": 1,
        "days_with_data": 1
      }
    }
    """.data(using: .utf8)!
}

private final class MissingBundleMarker {}
