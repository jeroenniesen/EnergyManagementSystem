import Foundation
import Observation

@MainActor
@Observable
public final class InsightsStore {
    public var client: APIClient?
    public private(set) var period: InsightsPeriod
    public private(set) var anchor: String
    public private(set) var report: ReportSnapshot?
    public private(set) var finance: FinanceSnapshot?
    /// The same period one step back — for "€ x less than last week" and the score trends.
    /// Best effort: nil when it can't be loaded, and the comparison is simply not shown.
    public private(set) var previousReport: ReportSnapshot?
    public private(set) var previousFinance: FinanceSnapshot?
    /// Battery cycles from history; nil on older servers (best effort).
    public private(set) var batteryCycles: BatteryCyclesSnapshot?
    /// Saved since install + payback range; nil on older servers (best effort).
    public private(set) var sinceInstall: SinceInstallSnapshot?
    /// Tibber's own billed totals for this period; nil when not on Tibber or on older servers.
    public private(set) var tibberBill: TibberBillSnapshot?
    public private(set) var isLoading = false
    public private(set) var errorMessage: String?
    /// When the last successful load completed. Drives the "last updated" / stale label.
    public private(set) var lastUpdatedAt: Date?
    /// True when a refresh failed but previously-loaded data is still on screen.
    public private(set) var isStale = false

    private let today: () -> String
    private let now: () -> Date
    /// Identity of the server whose data is currently cached, so a switch to a *different* server
    /// (or token) wipes the previous server's data immediately — never show server A's numbers
    /// under server B. Mirrors ChatStore.sessionKey.
    private var serverKey: String
    private var requestID = 0
    private var usesServerDate = false

    public init(
        client: APIClient?,
        period: InsightsPeriod = .day,
        anchor: String? = nil,
        today: @escaping () -> String = { InsightsPeriod.today() },
        now: @escaping () -> Date = { Date() }
    ) {
        self.client = client
        self.period = period
        self.today = today
        self.now = now
        self.anchor = anchor ?? today()
        self.serverKey = Self.serverKey(client)
    }

    public func refresh() async {
        guard let client else { return }

        requestID += 1
        let id = requestID
        let period = self.period
        let anchor = usesServerDate ? nil : self.anchor
        isLoading = true
        defer { if id == requestID { isLoading = false } }

        // Not tied to the period: load independently of the report, keep across period changes.
        let key = serverKey
        Task { [weak self] in
            let cycles = try? await client.fetchBatteryCycles()
            guard let self, self.serverKey == key else { return }
            if let cycles { self.batteryCycles = cycles }
        }

        do {
            async let report = client.fetchReport(period: period, anchor: anchor)
            async let finance = client.fetchFinance(period: period, anchor: anchor)
            let (newReport, newFinance) = try await (report, finance)
            guard id == requestID, !Task.isCancelled else { return }
            self.report = newReport
            self.finance = newFinance
            self.tibberBill = nil
            errorMessage = nil
            lastUpdatedAt = now()
            isStale = false
        } catch {
            guard id == requestID, !Task.isCancelled else { return }
            // The comparison must never pair an old "previous" with whatever is still on screen.
            self.previousReport = nil
            self.previousFinance = nil
            errorMessage = emsFailureMessage(error)
            // Old data stays visible; flag it stale so the UI can warn instead of lying.
            isStale = report != nil || finance != nil
            return
        }

        let previousAnchor = period.shiftedAnchor(self.anchor, direction: -1)
        async let previousReport = try? client.fetchReport(period: period, anchor: previousAnchor)
        async let previousFinance = try? client.fetchFinance(period: period, anchor: previousAnchor)
        async let sinceInstall = try? client.fetchSinceInstall()
        async let tibber = try? client.fetchTibberBill(period: period, anchor: anchor)
        let (prevReport, prevFinance, since, bill) = await (previousReport, previousFinance, sinceInstall, tibber)
        guard id == requestID, !Task.isCancelled else { return }
        self.previousReport = prevReport
        self.previousFinance = prevFinance
        self.sinceInstall = since
        self.tibberBill = bill
    }

    public func setClient(_ client: APIClient?) {
        let nextKey = Self.serverKey(client)
        let changed = nextKey != serverKey
        self.client = client
        serverKey = nextKey
        // Wipe cached data whenever the server identity changes (incl. → nil / demo → live).
        if changed {
            clearReport()
            batteryCycles = nil
        }
    }

    public func setDemo(report: ReportSnapshot, finance: FinanceSnapshot) {
        clearReport()
        batteryCycles = nil
        client = nil
        serverKey = "demo"
        if ProcessInfo.processInfo.environment["EMS_UI_TIBBER_BILL"] == "1" {
            let bill = """
            {"available":true,"days_with_data":3,"through":"2027-01-03","net_eur":6.24,"import_kwh":30,"export_kwh":4,"cost_eur":6.64,"profit_eur":0.4,
            "comparison":{"matched":2,"excluded":{"coverage":1},"difference_eur":-0.18,"export_days":1,
            "ems":{"import_kwh":20,"export_kwh":2,"cost_eur":4.02,"profit_eur":0.2,"net_eur":3.82},
            "tibber":{"import_kwh":21,"export_kwh":2,"cost_eur":4.2,"profit_eur":0.2,"net_eur":4}}}
            """
            tibberBill = try? JSONDecoder.ems.decode(TibberBillSnapshot.self, from: Data(bill.utf8))
        }
        self.report = report
        self.finance = finance
        period = InsightsPeriod(rawValue: report.period ?? "") ?? .day
        anchor = today()
    }

    public func setPeriod(_ period: InsightsPeriod) async {
        guard client != nil, self.period != period else { return }
        clearReport()
        usesServerDate = false
        self.period = period
        anchor = today()
        await refresh()
    }

    /// The dashboard's savings use the current period in the server's time zone.
    public func openCurrentPeriod(_ period: InsightsPeriod) async {
        guard client != nil else { return }
        clearReport()
        usesServerDate = true
        self.period = period
        anchor = today()
        await refresh()
    }

    public func movePeriod(direction: Int) async {
        guard client != nil else { return }
        let newAnchor = min(period.shiftedAnchor(anchor, direction: direction), today())
        guard newAnchor != anchor else { return }
        clearReport()
        usesServerDate = false
        anchor = newAnchor
        await refresh()
    }

    public var canMoveForward: Bool {
        client != nil && report?.partial != true && anchor < today()
    }

    private func clearReport() {
        requestID += 1
        report = nil
        finance = nil
        previousReport = nil
        previousFinance = nil
        sinceInstall = nil
        tibberBill = nil
        errorMessage = nil
        lastUpdatedAt = nil
        isStale = false
        isLoading = false
    }

    private static func serverKey(_ client: APIClient?) -> String {
        guard let client else { return "none" }
        return "\(client.baseURL.absoluteString)|\(client.token ?? "")"
    }
}
