import Foundation
import CryptoKit

public protocol HTTPTransport: Sendable {
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

public struct URLSessionTransport: HTTPTransport, Sendable {
    public init() {}

    public func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw APIClientError.invalidResponse
        }
        return (data, http)
    }
}

public enum APIClientError: Error, Equatable {
    case invalidResponse
    case httpStatus(Int)
    case incompatibleServer(Int)
}

extension APIClientError: LocalizedError {
    public var errorDescription: String? {
        switch self {
        case .invalidResponse:
            "The server sent a response the app couldn't read."
        case let .httpStatus(code):
            switch code {
            case 401, 403:
                "Access denied (HTTP \(code)) — check your access token."
            default:
                "The server returned an error (HTTP \(code))."
            }
        case let .incompatibleServer(version):
            "This app isn't compatible with the EMS server (API v\(version)). Update the app or the server."
        }
    }
}

public struct APIClient: Sendable {
    private static let reminderPath = "api/push/reminder"
    private static let optionsPath = "api/battery-options"
    private static let preferencesPath = "api/plan-preferences"
    private static let relayPushPath = "api/remote/devices/self/push"
    private static let relayPushTestPath = "api/remote/devices/self/push/test"
    public let baseURL: URL
    public let token: String?
    private let transport: any HTTPTransport
    private let deviceAuthentication: DeviceRequestAuthentication?
    private let remoteFailures: RemoteFailureClassifier?

    public var usesDeviceAuthentication: Bool { deviceAuthentication != nil }
    public var isAway: Bool { remoteFailures != nil }
    // A display hint for this signed client only. The server verifies each request.
    public private(set) var phoneManagement = false
    public var restrictedPhone: Bool { usesDeviceAuthentication && !phoneManagement }
    public var restrictedAway: Bool { isAway && !phoneManagement }

    func refreshingPhoneAccess() async -> APIClient {
        guard usesDeviceAuthentication else { return self }
        var result = self
        // A temporary network error is not a permission change. The server still
        // checks every operation, and a successful response supersedes this hint.
        guard let status = try? await fetchAuthStatus() else { return self }
        result.phoneManagement = status.authenticated && status.user?.role == "admin"
            && status.phoneManagement == true
        return result
    }

    public init(baseURL: URL, token: String? = nil, transport: HTTPTransport = URLSessionTransport()) {
        self.baseURL = baseURL
        self.token = token
        self.transport = transport
        self.deviceAuthentication = nil
        self.remoteFailures = nil
    }

    init(baseURL: URL, transport: any HTTPTransport, authentication: DeviceRequestAuthentication,
         remoteFailures: RemoteFailureClassifier? = nil) {
        self.baseURL = baseURL
        self.token = nil
        self.transport = transport
        self.deviceAuthentication = authentication
        self.remoteFailures = remoteFailures
    }

    public func fetchDashboard() async throws -> MobileDashboardSnapshot {
        if isAway {
            _ = try await send(URLRequest(url: url("health/live")))
        }
        let atomic = try? await get("api/dashboard", as: DashboardEnvelope.self)
        async let statusResult = capture {
            if let status = atomic?.status { return status }
            return try await fetchStatus()
        }
        async let freshnessResult = capture {
            if let freshness = atomic?.freshness { return freshness }
            return try await fetchFreshness()
        }
        async let decisionResult = capture { try await fetchDecision() }
        async let alertsResult = capture {
            if let alerts = atomic?.alerts { return alerts }
            return try await fetchAlerts()
        }
        async let batteryResult = capture { try await fetchBattery() }
        async let chargeNeedResult = capture { try await fetchChargeNeed() }
        async let savingsResult = capture { try await fetchSavings() }
        async let storyResult = capture { try await fetchEnergyStory() }
        async let batteryPlanResult = capture { try await fetchBatteryPlan() }
        async let reportResult = capture { try await fetchReport() }
        async let financeResult = capture { try await fetchFinance() }
        async let strategyResult = capture { try await fetchStrategy() }
        async let carPlanResult = capture { try await fetchCarPlan() }

        return try await MobileDashboardSnapshot(
            generatedAt: Date(),
            serverName: baseURL.host(percentEncoded: false) ?? baseURL.host() ?? "EMS",
            cacheTTLSeconds: 10,
            status: statusResult.get(),
            freshness: freshnessResult.optional ?? .empty,
            decision: decisionResult.optional ?? .empty,
            alerts: alertsResult.optional ?? .empty,
            battery: batteryResult.optional ?? .empty,
            chargeNeed: chargeNeedResult.optional ?? .empty,
            savings: savingsResult.optional ?? .empty,
            energyStory: storyResult.optional ?? .empty,
            batteryPlan: batteryPlanResult.optional ?? .empty,
            report: reportResult.optional ?? .empty,
            finance: financeResult.optional ?? .empty,
            strategy: strategyResult.optional,
            carPlan: carPlanResult.optional ?? .empty,
            exportChange: atomic?.exportChange,
            appearance: atomic?.appearance, firstWeekDay: atomic?.firstWeekDay
        )
    }

    public func lastSourceReading(for signal: String) async throws -> Date? {
        struct Health: Decodable {
            struct Source: Decodable {
                let key: String
                let updatedAt: String?
            }
            let sources: [Source]
        }
        let health = try await get("api/device-health", as: Health.self)
        return health.sources.first { $0.key == signal }?.updatedAt.flatMap(ISOTimestamp.parse)
    }

    public func fetchWashAdvicePrices() async throws -> WashAdvicePrices {
        try await get("api/prices", as: WashAdvicePrices.self)
    }

    /// One `/api/prices` fetch for both the wash advice and the "Stroom nu" card.
    public func fetchPriceData() async throws -> (washAdvice: WashAdvicePrices, overview: PriceOverview) {
        var request = URLRequest(url: url("api/prices"))
        request.httpMethod = "GET"
        let data = try await send(request)
        let wash = try JSONDecoder.ems.decode(WashAdvicePrices.self, from: data)
        let overview = try JSONDecoder.ems.decode(PriceOverview.self, from: data)
        return (wash, overview)
    }

    /// The shared 24 h wash advice (web Home, app and push use the same scoring).
    public func fetchApplianceTipAhead() async throws -> ApplianceTipResponse {
        try await get("api/appliance-tip?horizon=24h", as: ApplianceTipResponse.self)
    }

    public func fetchApplianceTip() async throws -> ApplianceTip? {
        try await get("api/appliance-tip", as: ApplianceTipResponse.self).advice
    }

    public func previewCarNextTrip(_ trip: CarNextTrip) async throws -> CarPlanSnapshot {
        var query = URLComponents()
        query.queryItems = [.init(name: "ready_by", value: trip.readyBy),
                            .init(name: "min_pct", value: String(trip.minPct))]
        return try await get("api/car/next-trip?" + (query.percentEncodedQuery ?? ""), as: CarPlanSnapshot.self)
    }

    public func saveCarNextTrip(_ trip: CarNextTrip) async throws -> CarPlanSnapshot {
        try await jsonRequest("api/car/next-trip", method: "PUT", body: JSONEncoder.ems.encode(trip))
    }

    public func clearCarNextTrip(revision: Int? = nil) async throws -> CarPlanSnapshot {
        let query = revision.map { "?revision=\($0)" } ?? ""
        return try await jsonRequest("api/car/next-trip" + query, method: "DELETE")
    }

    public func fetchStatus() async throws -> StatusSnapshot {
        try await get("api/status", as: StatusSnapshot.self)
    }

    public func fetchFreshness() async throws -> FreshnessSnapshot {
        try await get("api/freshness", as: FreshnessSnapshot.self)
    }

    public func fetchDecision() async throws -> DecisionSnapshot {
        try await get("api/decision", as: DecisionSnapshot.self)
    }

    public func fetchAlerts() async throws -> AlertsSnapshot {
        try await get("api/alerts", as: AlertsSnapshot.self)
    }

    public func fetchBattery() async throws -> BatterySnapshot {
        try await get("api/battery", as: BatterySnapshot.self)
    }

    public func fetchChargeNeed() async throws -> ChargeNeedSnapshot {
        try await get("api/charge-need", as: ChargeNeedSnapshot.self)
    }

    public func fetchSavings() async throws -> SavingsSnapshot {
        try await get("api/savings", as: SavingsSnapshot.self)
    }

    public func fetchStrategy() async throws -> StrategySnapshot {
        try await get("api/strategy", as: StrategySnapshot.self)
    }

    public func previewCharging(sun: Int, away: [String], earlier: Int = 0) async throws -> CarJourney.Forecast {
        var query = URLComponents()
        query.queryItems = [.init(name: "sun_pct", value: String(sun)),
                            .init(name: "away", value: away.joined(separator: ","))]
        if earlier > 0 { query.queryItems?.append(.init(name: "earlier", value: String(earlier))) }
        return try await get("api/car/plan?" + (query.percentEncodedQuery ?? ""), as: CarJourney.Forecast.self)
    }

    public func fetchTrialArchive() async throws -> Data {
        guard !restrictedAway else { throw RemoteAccessFailure.notAvailableAway }
        let request = URLRequest(url: url("api/car/trial-export"), cachePolicy: .reloadIgnoringLocalCacheData)
        let data = try await send(request, expectedStatus: 200)
        guard data.starts(with: [0x50, 0x4b, 0x03, 0x04]) else { throw APIClientError.invalidResponse }
        return data
    }

    public func fetchCarPlan(review: Bool = false) async throws -> CarPlanSnapshot {
        var plan = try await get(review ? "api/car/plan?review=true" : "api/car/plan", as: CarPlanSnapshot.self)
        plan.charger?.receivedAt = Date()
        plan.installationCheck?.receivedAt = Date()
        return plan
    }

    public func fetchEnergyStory(window: String = "next") async throws -> EnergyStorySnapshot {
        try await get("api/energy-story?window=\(window)", as: EnergyStorySnapshot.self)
    }

    /// Sunrise and sunset for the status band's sky. Home network only: away, the app uses the clock.
    public func fetchSky() async throws -> SkyTimes {
        try await get("api/sky", as: SkyTimes.self)
    }

    /// Today's dashboard moment, or nil (also on an older server without the route).
    public func fetchMoment() async throws -> DailyMoment? {
        try await get("api/moment", as: DailyMomentResponse.self).moment
    }

    public func fetchBatteryDay(yesterday: Bool, dutch: Bool) async throws -> BatteryDay {
        let day = yesterday ? "yesterday" : "today"
        let language = dutch ? "nl" : "en"
        return try await get("api/battery-day?day=\(day)&language=\(language)", as: BatteryDay.self)
    }

    public func previewCharge(targetSoc: Int, deadline: Date) async throws -> GoalUpdate? {
        struct Response: Decodable { let preview: GoalUpdate? }
        let date = ISO8601DateFormatter().string(from: deadline)
        let path = "api/override/must-charge?target_soc=\(targetSoc)&deadline=\(date)"
        return try await get(path, as: Response.self).preview
    }

    public func fetchBatteryPlan() async throws -> BatteryPlanSnapshot {
        try await get("api/battery-plan", as: BatteryPlanSnapshot.self)
    }

    public func fetchReport(period: InsightsPeriod = .day, anchor: String? = nil) async throws -> ReportSnapshot {
        try await get(insightsPath("api/report", period: period, anchor: anchor), as: ReportSnapshot.self)
    }

    public func fetchBatteryCycles() async throws -> BatteryCyclesSnapshot {
        try await get("api/battery/cycles", as: BatteryCyclesSnapshot.self)
    }

    public func fetchSinceInstall() async throws -> SinceInstallSnapshot {
        try await get("api/savings/since-install", as: SinceInstallSnapshot.self)
    }

    public func recentWeek(ending: Date? = nil, calendar: Calendar = .current) async throws -> FinanceSnapshot {
        let anchor = ending.map { "&date=" + HomeWeek.dateKey($0, calendar: calendar) } ?? ""
        return try await get("api/finance?period=week&rolling=true" + anchor, as: FinanceSnapshot.self)
    }

    public func fetchFinance(period: InsightsPeriod = .day, anchor: String? = nil) async throws -> FinanceSnapshot {
        try await get(insightsPath("api/finance", period: period, anchor: anchor), as: FinanceSnapshot.self)
    }

    /// Tibber's billed totals for the same window; older servers answer 404 (caller ignores).
    public func fetchTibberBill(period: InsightsPeriod = .day, anchor: String? = nil) async throws -> TibberBillSnapshot {
        try await get(insightsPath("api/tibber/bill", period: period, anchor: anchor), as: TibberBillSnapshot.self)
    }

    /// Where the energy came from and went, from recorded history (no device reads). Today is asked
    /// without a period, as an older server knows it; only a newer server echoes `period`.
    public func fetchEnergyFlows(_ period: PlugPeriod) async throws -> EnergyFlows {
        try await get("api/energy-distribution" + (period == .day ? "" : "?period=\(period.rawValue)"), as: EnergyFlows.self)
    }

    public func fetchOpportunities() async throws -> OpportunitiesSnapshot {
        try await get("api/opportunities", as: OpportunitiesSnapshot.self)
    }

    public func fetchLiveHealth() async throws -> HealthStatus {
        try await get("health/live", as: HealthStatus.self)
    }

    public func fetchReadyHealth() async throws -> HealthStatus {
        try await get("health/ready", as: HealthStatus.self)
    }

    public func fetchAuthStatus() async throws -> AuthStatus {
        try await get("api/auth", as: AuthStatus.self)
    }

    public func fetchExplainer() async throws -> ExplainerStatus {
        try await get("api/explainer", as: ExplainerStatus.self)
    }

    // Username/password login (POST /api/auth/login). This endpoint is auth-exempt, so the request
    // carries NO Authorization header — a leftover/expired token must not interfere. A 401 (generic
    // "invalid credentials") surfaces as APIClientError.httpStatus(401); a transport failure throws
    // the underlying URLError so the caller can tell "wrong password" from "server unreachable".
    public func login(username: String, password: String) async throws -> LoginResponse {
        var request = URLRequest(url: baseURL.appending(path: "api/auth/login"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder.ems.encode(LoginRequest(username: username, password: password))
        let data = try await send(request, includeLANToken: false)
        return try JSONDecoder.ems.decode(LoginResponse.self, from: data)
    }

    // Mint (or, with replace:true, atomically revoke-and-remint by name) the dedicated per-device
    // ACCESS token the home-screen widget rides (POST /api/auth/tokens). MUST be called with a
    // SESSION bearer (this APIClient's token). The raw value is returned exactly once — persist it
    // immediately; a lost copy is recovered by re-minting on the next login (that is why the widget
    // token is provisioned with replace:true). See spec §7.
    public func provisionWidgetToken(name: String, tier: String = "view") async throws -> TokenProvisionResponse {
        var request = URLRequest(url: baseURL.appending(path: "api/auth/tokens"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder.ems.encode(
            TokenProvisionRequest(name: name, replace: true, tier: tier))
        let data = try await send(request)
        return try JSONDecoder.ems.decode(TokenProvisionResponse.self, from: data)
    }

    public func fetchFAQ() async throws -> FAQResponse {
        try await get("api/faq", as: FAQResponse.self)
    }

    public func fetchActivity() async throws -> AuditResponse {
        try await get("api/audit?limit=200&timeline=true", as: AuditResponse.self)
    }

    public func recentBatteryDecisions() async throws -> [AuditEntry] {
        try await get("api/audit?category=battery_decision&limit=5", as: AuditResponse.self)
            .entries.filter { $0.category == "battery_decision" }
    }

    public func fetchAudit(limit: Int = 100) async throws -> [AuditEntry] {
        try await get("api/audit?limit=\(limit)", as: AuditResponse.self).entries
    }

    public func sendChat(question: String) async throws -> ChatResponse {
        var request = URLRequest(url: baseURL.appending(path: "api/chat"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder.ems.encode(ChatRequest(question: question))
        let data = try await send(request)
        return try JSONDecoder.ems.decode(ChatResponse.self, from: data)
    }

    // Set the manual car-SoC anchor. POSTs {"pct": n} exactly like sendChat and returns the fresh
    // SoC estimate the server echoes back ({"soc": ...}); auth (401) surfaces as APIClientError.
    public func setCarSoc(pct: Int) async throws -> CarSoc? {
        var request = URLRequest(url: baseURL.appending(path: "api/car/soc"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder.ems.encode(CarSocRequest(pct: pct))
        let data = try await send(request)
        return try JSONDecoder.ems.decode(CarSocResponse.self, from: data).soc
    }

    // Detected EV charging sessions (GET /api/car/sessions), newest-first, for the Car tab's
    // history table. Read-only: the server returns an empty list (never an error) when there is no
    // history or no charging in the window.
    public func fetchCarSessions(days: Int = 14) async throws -> CarSessionsResponse {
        try await get("api/car/sessions?days=\(days)", as: CarSessionsResponse.self)
    }

    // Static car database (GET /api/cars) for the picker — read-only and cacheable.
    public func fetchCars() async throws -> CarsResponse {
        try await get("api/cars", as: CarsResponse.self)
    }

    // The notification-outbox feed (GET /api/notifications, B-20 — the web header bell): most
    // recent notifications newest-first plus the unread count. Read-only.
    public func fetchNotifications(limit: Int = 50) async throws -> NotificationsResponse {
        try await get("api/notifications?limit=\(limit)", as: NotificationsResponse.self)
    }

    // Mark outbox notifications read (POST /api/notifications/read — the web bell's "Mark all
    // read"). `ids == nil` marks everything unread ({"all": true}); otherwise exactly those ids.
    // Returns the server's fresh unread count. Follows the setCarSoc POST pattern; auth (401)
    // surfaces as APIClientError like every other write.
    public func markNotificationsRead(ids: [Int]? = nil) async throws -> Int {
        var request = URLRequest(url: baseURL.appending(path: "api/notifications/read"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        // JSONSerialization keeps the ids as plain integers (a JSONValue round-trip via Double
        // could re-encode them as floats), matching the endpoint's `[int(i) for i in raw_ids]`.
        let payload: [String: Any] = ids.map { ["ids": $0] } ?? ["all": true]
        request.httpBody = try JSONSerialization.data(withJSONObject: payload)
        let data = try await send(request)
        return try JSONDecoder.ems.decode(UnreadResponse.self, from: data).unread
    }

    // The weekly digest (GET /api/digest, B-58 "the Sunday read"). `week` (YYYY-MM-DD, any date
    // inside the desired week) anchors a specific week; nil = the server's default, the last
    // COMPLETED Mon-Sun week. Read-only.
    public func fetchDigest(week: String? = nil) async throws -> WeekDigest {
        if let week, !week.isEmpty {
            return try await get("api/digest?week=\(week)", as: WeekDigest.self)
        }
        return try await get("api/digest", as: WeekDigest.self)
    }

    // Effective settings (GET /api/settings) — the `values` map only (the Car tab renders fixed
    // native controls, not the schema-driven form). Decoded with a PLAIN decoder (not `.ems`) so
    // the dotted, snake_case setting keys ("control.car_charging_battery_mode", "ev.schedule") are
    // preserved verbatim — `.convertFromSnakeCase` would mangle them into camelCase and break
    // key lookups. Auth (401) surfaces as APIClientError like every other request.
    public func fetchSettings() async throws -> [String: JSONValue] {
        let request = URLRequest(url: url("api/settings"))
        let data = try await send(request)
        return try JSONDecoder().decode(SettingsEnvelope.self, from: data).values
    }

    public func plugReport(_ period: PlugPeriod, anchor: String? = nil) async throws -> PlugReport {
        let path = InsightsPeriod(rawValue: period.rawValue).map {
            insightsPath("api/plugs", period: $0, anchor: anchor)
        } ?? "api/plugs?period=now"
        return try await get(path, as: PlugReport.self)
    }

    public func updatePlug(_ draft: PlugDraft) async throws -> PlugReply {
        guard !restrictedAway, !restrictedPhone else { throw RemoteAccessFailure.homeLoginRequired }
        return try await jsonRequest("api/settings/plugs", method: "POST",
                                     body: JSONEncoder().encode(draft))
    }

    public func deviceOverview() async throws -> DeviceOverview {
        try await get("api/devices", as: DeviceOverview.self)
    }

    public func runPlug(_ command: PlugCommand) async throws {
        guard !restrictedAway, !restrictedPhone else { throw RemoteAccessFailure.homeLoginRequired }
        struct Done: Decodable { let ok: Bool }
        let _: Done = try await jsonRequest("api/settings/plugs/command", method: "POST",
                                            body: JSONEncoder().encode(command))
    }

    public func houseLayout(_ action: HouseAction? = nil, current: HouseSnapshot? = nil,
                            layout: HouseLayout? = nil) async throws -> HouseSnapshot {
        guard !restrictedAway else { throw RemoteAccessFailure.notAvailableAway }
        var request = URLRequest(url: url("api/settings/house"))
        if let action {
            guard !restrictedPhone, let current, current.editable, let layout else {
                throw RemoteAccessFailure.homeLoginRequired
            }
            struct Change: Encodable {
                let action: HouseAction
                let revision: Int
                let layout: HouseLayout
            }
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(Change(action: action, revision: current.revision, layout: layout))
        }
        let bytes = try await send(request)
        // Meter IDs are opaque and may contain underscores.
        return try JSONDecoder().decode(HouseSnapshot.self, from: bytes)
    }

    private func localSetup(_ home: HouseSnapshot) throws {
        guard !restrictedAway else { throw RemoteAccessFailure.notAvailableAway }
        guard !restrictedPhone, home.editable else { throw RemoteAccessFailure.homeLoginRequired }
    }

    public func tibberVehicle(_ action: String, revision: String? = nil, flow: String? = nil,
                              clientID: String? = nil, callback: String? = nil,
                              choice: String? = nil, via: String? = nil) async throws -> TibberVehicleStatus {
        guard !restrictedAway else { throw RemoteAccessFailure.notAvailableAway }
        guard !restrictedPhone else { throw RemoteAccessFailure.homeLoginRequired }
        let fields = ["action": action, "revision": revision, "flow": flow, "client_id": clientID,
                      "callback": callback, "choice": choice, "via": via].compactMapValues { $0 }
        return try await jsonRequest("api/settings/tibber-vehicle", method: "POST",
                                     body: JSONEncoder().encode(fields))
    }

    public func shareAppearance(_ home: HouseSnapshot, code: String, revision: Int) async throws -> HouseAppearance {
        try localSetup(home)
        struct Update: Encodable {
            let action = "appearance"
            let code: String
            let revision: Int
        }
        let update = Update(code: code, revision: revision)
        return try await jsonRequest("api/settings/house", method: "POST", body: JSONEncoder().encode(update))
    }

    public func saveJourney(_ home: HouseSnapshot, progress: InstallationJourney) async throws -> InstallationJourney {
        try localSetup(home)
        struct Update: Encodable {
            let action = "journey"
            let step: String
            let kinds: [String]
            let revision: Int
        }
        let update = Update(step: progress.step, kinds: progress.kinds, revision: progress.revision)
        return try await jsonRequest("api/settings/house", method: "POST", body: JSONEncoder().encode(update))
    }

    public func discoverHome(_ home: HouseSnapshot) async throws -> HomeDiscovery {
        try localSetup(home)
        return try await jsonRequest("api/setup/discover?house=true", method: "POST")
    }

    public func reviewBattery(_ home: HouseSnapshot, addresses: [String]? = nil) async throws -> BatteryReview {
        try localSetup(home)
        struct Preview: Encodable {
            let action = "battery_preview"
            let addresses: [String]?
        }
        return try await jsonRequest("api/settings/house", method: "POST",
            body: JSONEncoder().encode(Preview(addresses: addresses)))
    }

    public func checkMeter(_ home: HouseSnapshot, ip: String, review: MeterReview? = nil,
                           name: String = "", parent: String = "grid") async throws -> MeterReview? {
        try localSetup(home)
        struct Change: Encodable {
            let action, ip, name, parent: String
            let revision: Int
            let source: String?
        }
        let change = Change(action: review == nil ? "meter_preview" : "meter_pair", ip: ip,
                            name: name, parent: parent, revision: home.revision, source: review?.source)
        var request = URLRequest(url: url("api/settings/house"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(change)
        let bytes = try await send(request)
        return review == nil ? try JSONDecoder.ems.decode(MeterReview.self, from: bytes) : nil
    }

    @discardableResult
    public func changePeblar(home: HouseSnapshot, disconnect: Bool = false,
                             ip: String = "", token: String = "", observe: Bool = false,
                             inspect: Bool = false, review: ChargerReview? = nil,
                             balance: Bool = false, sameMeter: Bool = false) async throws -> ChargerReview? {
        guard !restrictedAway else { throw RemoteAccessFailure.notAvailableAway }
        guard !restrictedPhone, home.editable, home.peblar?.source == "local",
              let revision = home.peblar?.revision else { throw RemoteAccessFailure.homeLoginRequired }
        struct Change: Encodable {
            let action: String
            let revision: Int
            let ip, token: String?
            let observe: Bool?
            let house_revision: Int?
            let proof: String?
            let same_meter, balance: Bool?
        }
        let action = disconnect ? "disconnect" : review != nil ? "pair" : inspect ? "inspect" : "connect"
        let change = Change(action: action, revision: revision,
                            ip: disconnect ? nil : ip, token: disconnect ? nil : token,
                            observe: disconnect ? nil : observe,
                            house_revision: inspect || review != nil ? home.revision : nil,
                            proof: review?.proof, same_meter: review == nil ? nil : sameMeter, balance: review == nil ? nil : balance)
        var request = URLRequest(url: url("api/settings/house/peblar"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(change)
        let data = try await send(request)
        return action == "inspect" ? try JSONDecoder.ems.decode(ChargerReview.self, from: data) : nil
    }

    public func batteryOptions(_ draft: BatteryChoice? = nil) async throws -> BatteryOptions {
        var path = Self.optionsPath
        if let draft { path += "?mode=\(draft.mode.rawValue)&value=\(draft.value)" }
        return try await get(path, as: BatteryOptions.self)
    }

    public func saveBatteryChoice(_ draft: BatteryChoice, revision: String) async throws {
        struct Reply: Decodable { let saved: BatteryChoice }
        struct Update: Encodable {
            let mode: BatteryProgram
            let value: Int
            let reserve: Double
            let advice: Bool
            let revision: String
        }
        let body = Update(mode: draft.mode, value: draft.value, reserve: draft.reserve,
                          advice: draft.advice, revision: revision)
        let reply: Reply = try await jsonRequest(Self.optionsPath, method: "POST",
                                                 body: JSONEncoder().encode(body))
        guard reply.saved == draft else { throw APIClientError.invalidResponse }
    }

    public func fetchPlanPreferences() async throws -> InstallationSettings {
        guard usesDeviceAuthentication else { throw RemoteAccessFailure.pairAgainAtHome }
        let data = try await send(URLRequest(url: url(Self.preferencesPath)))
        let response = try JSONDecoder().decode(InstallationEnvelope.self, from: data)
        let values = response.values.filter { InstallationSettings.planKeys.contains($0.key) }
        return InstallationSettings(values: values, defaults: [:], access: .readOnly,
                                    editablePlanKeys: response.editable ?? [])
    }

    public func fetchInstallation() async throws -> InstallationSettings {
        guard !restrictedAway else { throw RemoteAccessFailure.notAvailableAway }
        let access: InstallationSettings.Access
        if restrictedPhone {
            // A paired device has VIEW on the LAN, even when its owner is an admin.
            // The signed settings GET authenticates it. /api/auth reports the owner's role.
            access = .readOnly
        } else {
            let auth = try await fetchAuthStatus()
            guard auth.authenticated else { throw APIClientError.httpStatus(401) }
            access = switch auth.user?.role {
            case "admin": .admin
            case "user": .operate
            default: .readOnly
            }
        }
        let data = try await send(URLRequest(url: url("api/settings")))
        let response = try JSONDecoder().decode(InstallationEnvelope.self, from: data)
        var defaults = [String: JSONValue]()
        for field in response.schema ?? [] {
            if field.key == "site.lat" || field.key == "site.lon" {
                defaults[field.key] = field.default
            }
        }
        let disabled = response.schema?.first { $0.key == InstallationChoice.export.rawValue }?.disabledOptions
        return InstallationSettings(values: response.values, defaults: defaults,
                                    access: access == .admin && response.installation_admin == false
                                        ? (response.installation_operate == true ? .operate : .readOnly) : access,
                                    disabledExports: disabled ?? [],
                                    editablePlanKeys: restrictedPhone ? (response.editable ?? []) : [],
                                    configuredLimits: response.configured_limits)
    }

    public func fetchInstallationDiagnostics() async throws -> InstallationDiagnostics {
        guard !restrictedAway else { throw RemoteAccessFailure.notAvailableAway }
        do {
            return try await get("api/settings/diagnostics", as: InstallationDiagnostics.self)
        } catch APIClientError.httpStatus(404) {
            let freshness = try await fetchFreshness()
            return InstallationDiagnostics(states: freshness.values)
        }
    }

    public func saveInstallation(_ settings: InstallationSettings, page: InstallationPage,
                                 winter: Bool, confirmedControl: Bool = false) async throws -> [String: JSONValue] {
        if restrictedPhone {
            guard let changes = settings.changes(for: page, winter: winter), !changes.isEmpty,
                  Set(changes.keys).isSubset(of: settings.editablePlanKeys) else {
                throw RemoteAccessFailure.homeLoginRequired
            }
            var request = URLRequest(url: url(Self.preferencesPath))
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(changes)
            let data = try await send(request)
            let saved = try JSONDecoder().decode(SettingsEnvelope.self, from: data)
            guard saved.values == changes else { throw APIClientError.invalidResponse }
            return saved.values
        }
        guard !restrictedAway else { throw RemoteAccessFailure.homeLoginRequired }
        guard page != .battery || !settings.controlChanged || confirmedControl,
              let changes = settings.changes(for: page, winter: winter), !changes.isEmpty else {
            throw APIClientError.invalidResponse
        }
        var payload = changes
        if phoneManagement && page == .battery && settings.controlChanged && confirmedControl {
            payload["_confirm_control"] = .bool(true)
        }
        let data = try await sendSettings(payload, baseline: settings.limitBaseline(for: page))
        let values = try JSONDecoder().decode(SettingsEnvelope.self, from: data).values
        guard changes.allSatisfy({ values[$0.key] == $0.value }) else { throw APIClientError.invalidResponse }
        // A fuse preset also changes the server's watt limit.
        return values.filter { changes[$0.key] != nil ||
            ($0.key == InstallationField.gridLimit.rawValue && changes[InstallationChoice.gridFuse.rawValue] != nil)
        }
    }

    // Save only the changed setting keys (POST /api/settings) — the app's first settings write,
    // following setCarSoc's POST pattern (bearer token rides automatically; audit-logged
    // server-side). Encoded with a PLAIN encoder so the literal keys are sent verbatim (no
    // snake-case conversion). Non-2xx (401 unauthorised, 422 rejected) surfaces as APIClientError.
    public func postSettings(_ changes: [String: JSONValue]) async throws {
        _ = try await sendSettings(changes)
    }

    private func sendSettings(_ changes: [String: JSONValue],
                              baseline: [String: JSONValue]? = nil) async throws -> Data {
        var request = URLRequest(url: baseURL.appending(path: "api/settings"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if phoneManagement, let baseline {
            var signed = changes
            signed["_expected_limits"] = .object(baseline)
            request.httpBody = try JSONEncoder().encode(signed)
            return try await send(request)
        }
        if let baseline {
            let header = String(decoding: try JSONEncoder().encode(baseline), as: UTF8.self)
            request.setValue(header, forHTTPHeaderField: "X-EMS-Expected-Limits")
        }
        request.httpBody = try JSONEncoder().encode(changes)
        return try await send(request)
    }

    public func registerPushDevice(
        token: String, env: String, topic: String, alerts: Bool? = nil, tips: Bool? = nil,
        extra: PushExtraChoices? = nil
    ) async throws -> PushDeviceRegistration {
        struct Registration: Encodable {
            let token: String
            let env: String
            let topic: String
            let alerts: Bool?
            let tips: Bool?
            let extra: PushExtraChoices?

            enum CodingKeys: String, CodingKey {
                case token, env, topic, alerts, tips, car, weekly
                case quietStart = "quiet_start"
                case quietEnd = "quiet_end"
            }

            func encode(to encoder: Encoder) throws {
                var c = encoder.container(keyedBy: CodingKeys.self)
                try c.encode(token, forKey: .token)
                try c.encode(env, forKey: .env)
                try c.encode(topic, forKey: .topic)
                try c.encodeIfPresent(alerts, forKey: .alerts)
                try c.encodeIfPresent(tips, forKey: .tips)
                // Homeowner review gap 4. Servers before it ignore these keys. Quiet hours are
                // always sent (null clears them).
                if let extra {
                    try c.encode(extra.car, forKey: .car)
                    try c.encode(extra.weekly, forKey: .weekly)
                    try c.encode(extra.quietStart, forKey: .quietStart)
                    try c.encode(extra.quietEnd, forKey: .quietEnd)
                }
            }
        }
        let body = Registration(token: token, env: env, topic: topic, alerts: alerts, tips: tips,
                                extra: extra)
        return try await jsonRequest("api/push/devices", method: "POST", body: JSONEncoder().encode(body))
    }

    public func unregisterPushDevice(token: String) async throws -> PushDeviceRemoval {
        try await jsonRequest("api/push/devices", method: "DELETE", body: JSONEncoder().encode(["token": token]))
    }

    func registerRelayPush(_ registration: RelayPushRegistration, publicKey: Data) async throws {
        guard usesDeviceAuthentication else { throw RemoteAccessFailure.pairAgainAtHome }
        struct Registration: Encodable {
            let apnsToken: String
            let env: String
            let topic: String
            let pushKey: String
            let alerts: Bool
            let tips: Bool
        }
        let body = try JSONEncoder.ems.encode(Registration(
            apnsToken: registration.token, env: registration.environment.rawValue, topic: registration.topic,
            pushKey: publicKey.base64EncodedString(), alerts: registration.alerts, tips: registration.tips
        ))
        guard body.count <= 2_048 else { throw RemotePairingError.invalidRequest }
        var request = URLRequest(url: url(Self.relayPushPath))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        _ = try await send(request, expectedStatus: 204)
    }

    /// #502: ask the Mini for one encrypted test push to this phone through the relay.
    func testRelayPush() async throws {
        guard usesDeviceAuthentication, !restrictedAway else {
            throw isAway ? RemoteAccessFailure.notAvailableAway : RemoteAccessFailure.pairAgainAtHome
        }
        var request = URLRequest(url: url(Self.relayPushTestPath), timeoutInterval: 30)
        request.httpMethod = "POST"
        _ = try await send(request, expectedStatus: 200)
    }

    func unregisterRelayPush() async throws {
        guard usesDeviceAuthentication, !restrictedAway else {
            throw isAway ? RemoteAccessFailure.notAvailableAway : RemoteAccessFailure.pairAgainAtHome
        }
        var request = URLRequest(url: url(Self.relayPushPath), timeoutInterval: 5)
        request.httpMethod = "DELETE"
        _ = try await send(request, expectedStatus: 204)
    }

    public func pushStatus() async throws -> PushStatus {
        try await get("api/push/status", as: PushStatus.self)
    }

    public func setCableReminder(_ handle: String, cancel: Bool, token: String) async throws -> Bool {
        struct Request: Encodable { let handle: String; let cancel: Bool; let binding: String }
        struct Reply: Decodable { let scheduled: Bool }
        let binding = SHA256.hash(data: Data((handle + "|" + token.lowercased()).utf8))
            .map { String(format: "%02x", $0) }.joined()
        let data = try JSONEncoder().encode(Request(handle: handle, cancel: cancel, binding: binding))
        let reply: Reply = try await jsonRequest(Self.reminderPath, method: "POST", body: data)
        return reply.scheduled
    }

    public func sendTestPush(testID: UUID? = nil) async throws -> PushTestResult {
        let body = try testID.map { try JSONEncoder().encode(["test_id": $0.uuidString]) }
        return try await jsonRequest("api/push/test", method: "POST", body: body)
    }

    /// Battery control (BatteryControl.swift): signed with the body when sent from a paired phone
    /// away from home; the server decides whether this phone may.
    func sendControl<T: Decodable>(_ path: String, method: String, body: Data?) async throws -> T {
        try await jsonRequest(path, method: method, body: body)
    }

    public func fetchSoftware() async throws -> SoftwareStatus {
        try await get("api/system/software", as: SoftwareStatus.self)
    }

    public func submitSoftware(_ approval: SoftwareApproval) async throws -> String {
        guard !isAway else { throw RemoteAccessFailure.notAvailableAway }
        struct Response: Decodable { let ticket: String }
        let reply: Response = try await jsonRequest("api/system/software/approval", method: "POST",
                                                   body: JSONEncoder().encode(approval))
        return reply.ticket
    }

    private static let managementPosts = [
        "api/system/software/approval",
        "api/settings", "api/settings/house", "api/settings/house/peblar",
        "api/settings/tibber-vehicle", "api/settings/plugs", "api/settings/plugs/command",
        "api/notifications/read", "api/car/soc", "api/chat", relayPushPath,
        "api/push/devices", "api/push/test"
    ]
    static let remoteControlPaths: Set<String> = ["api/override", "api/override/must-charge"]

    private func jsonRequest<T: Decodable>(
        _ path: String, method: String, body: Data? = nil
    ) async throws -> T {
        var request = URLRequest(url: url(path))
        request.httpMethod = method
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        let data = try await send(request)
        return try JSONDecoder.ems.decode(T.self, from: data)
    }

    private func get<T: Decodable>(_ path: String, as type: T.Type) async throws -> T {
        var request = URLRequest(url: url(path))
        request.httpMethod = "GET"
        let data = try await send(request)
        return try JSONDecoder.ems.decode(type, from: data)
    }

    private func send(
        _ original: URLRequest, includeLANToken: Bool = true, expectedStatus: Int? = nil
    ) async throws -> Data {
        var request = original
        if let deviceAuthentication {
            let isLANRelayRegistration = !isAway && request.httpMethod == "POST"
                && request.url == url(Self.relayPushPath)
            // Away from home the signature covers the body of the battery control routes.
            let isRemoteControl = (isAway || phoneManagement) && request.httpMethod == "POST"
                && Self.remoteControlPaths.contains { request.url == url($0) }
            let isPreference = request.httpMethod == "POST"
                && (request.url == url(Self.preferencesPath) || request.url == url(Self.optionsPath)
                    || request.url == url(Self.reminderPath))
            let managementWrite = phoneManagement && (
                (request.httpMethod == "POST" && Self.managementPosts.contains { request.url == url($0) })
                || (request.httpMethod == "PUT" && request.url == url("api/car/next-trip"))
                || (request.httpMethod == "DELETE" && request.url == url("api/push/devices"))
            )
            guard request.httpBodyStream == nil,
                  request.httpBody?.isEmpty != false || isLANRelayRegistration || isRemoteControl || isPreference || managementWrite else {
                throw isAway ? RemoteAccessFailure.notAvailableAway : RemoteAccessFailure.homeLoginRequired
            }
            do {
                try deviceAuthentication.sign(&request)
            } catch {
                throw RemoteAccessFailure.pairAgainAtHome
            }
        } else if includeLANToken, let token, !token.isEmpty {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }

        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await transport.data(for: request)
        } catch {
            if let remoteFailures { throw await remoteFailures.failure(for: error) }
            throw error
        }
        if response.statusCode == 401, let deviceAuthentication {
            throw RemoteErrorResponse.deviceFailure(data: data, now: deviceAuthentication.now(),
                                                    route: isAway ? .away : .home)
        }
        if response.statusCode == 404, isAway {
            throw request.url == url("health/live") ? RemoteAccessFailure.remoteAccessOff
                : RemoteAccessFailure.notAvailableAway
        }
        guard (200 ..< 300).contains(response.statusCode),
              expectedStatus == nil || response.statusCode == expectedStatus else {
            if request.url == url("api/settings/tibber-vehicle"),
               let issue = try? JSONDecoder().decode(VehicleLinkError.self, from: data) {
                throw issue
            }
            if request.url == url("api/settings/plugs/command"),
               let refusal = try? JSONDecoder().decode(PlugRefusal.self, from: data) {
                throw refusal
            }
            throw APIClientError.httpStatus(response.statusCode)
        }
        return data
    }

    private func url(_ path: String) -> URL {
        guard let question = path.firstIndex(of: "?") else {
            return baseURL.appending(path: path)
        }
        let endpoint = String(path[..<question])
        var components = URLComponents(url: baseURL.appending(path: endpoint), resolvingAgainstBaseURL: false)!
        components.percentEncodedQuery = String(path[path.index(after: question)...])
        return components.url!
    }

    private func insightsPath(_ endpoint: String, period: InsightsPeriod, anchor: String?) -> String {
        var query = "period=\(period.rawValue)"
        if let anchor, !anchor.isEmpty {
            query += "&date=\(anchor)"
        }
        return "\(endpoint)?\(query)"
    }

    private func capture<T: Sendable>(_ operation: @Sendable () async throws -> T) async -> Result<T, Error> {
        do {
            return .success(try await operation())
        } catch {
            return .failure(error)
        }
    }
}

private struct DashboardEnvelope: Decodable, Sendable {
    let status: StatusSnapshot
    let freshness: FreshnessSnapshot?
    let alerts: AlertsSnapshot?
    let appearance: HouseAppearance?
    let firstWeekDay: Int?
    let exportChange: ExportChangeSnapshot?

    enum CodingKeys: String, CodingKey { case status, freshness, alerts, exportChange, appearance, firstWeekDay }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decode(StatusSnapshot.self, forKey: .status)
        freshness = try c.decodeIfPresent(FreshnessSnapshot.self, forKey: .freshness)
        alerts = try c.decodeIfPresent(AlertsSnapshot.self, forKey: .alerts)
        // Additive and never allowed to break the atomic read.
        appearance = try? c.decodeIfPresent(HouseAppearance.self, forKey: .appearance)
        firstWeekDay = try? c.decodeIfPresent(Int.self, forKey: .firstWeekDay)
        exportChange = try? c.decodeIfPresent(ExportChangeSnapshot.self, forKey: .exportChange)
    }
}

private extension Result {
    var optional: Success? {
        if case let .success(value) = self { return value }
        return nil
    }
}

private struct LoginRequest: Encodable {
    let username: String
    let password: String
}

private struct TokenProvisionRequest: Encodable {
    let name: String
    let replace: Bool
    let tier: String
}

private struct CarSocRequest: Encodable {
    let pct: Int
}

private struct CarSocResponse: Decodable {
    let soc: CarSoc?
}

// POST /api/notifications/read echoes the fresh unread count back ({"unread": n}).
private struct UnreadResponse: Decodable {
    let unread: Int
}

// GET /api/settings returns {schema, values}; the Car tab only needs `values`. Decoded with a
// plain decoder so the dictionary keys stay verbatim (see fetchSettings).
private struct SettingsEnvelope: Decodable {
    let values: [String: JSONValue]
}

private struct InstallationEnvelope: Decodable {
    struct Field: Decodable {
        let key: String
        let `default`: JSONValue?
        let disabledOptions: [String]?
        enum CodingKeys: String, CodingKey {
            case key, `default`
            case disabledOptions = "disabled_options"
        }
    }
    let configured_limits: [String]?
    let installation_admin: Bool?
    let installation_operate: Bool?
    let editable: [String]?
    let schema: [Field]?
    let values: [String: JSONValue]
}
