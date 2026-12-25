import Foundation

extension Notification.Name {
    /// Posted when widget timelines should reload (handled in the app target via WidgetKit).
    public static let emsWidgetTimelinesShouldReload = Notification.Name("ems.widget.reloadTimelines")
}

// Shared, Foundation-only support for the home-screen widget (BACKLOG B-59). Everything here is
// deliberately UI-framework-free so it (a) links cleanly into the WidgetKit app extension and
// (b) stays unit-testable in EMSControlCoreTests without WidgetKit/SwiftUI. The widget target
// reuses APIClient + the API models directly; this file only adds the app-group bridge and the
// pure render-derivation helpers.
//
// Live Activities are started by a resident in the foreground.

// MARK: - App-group bridge

/// The minimal server config the widget needs to reach the EMS: base URL + optional bearer token.
///
/// The token is mirrored into app-group UserDefaults (not the Keychain). The app writes it on a
/// successful connect; the widget only ever reads it. As of auth slice 5 the widget token is
/// minted READ-ONLY (tier "view"), so an app-group default — on a trusted LAN, over plain
/// http:// — is an acceptable tradeoff; a shared keychain-access-group entitlement is
/// deliberately not required. (Keychain *sharing* would need that entitlement on both targets;
/// scoping the token to read-only removes the reason to add it.)
public struct WidgetServerConfig: Codable, Equatable, Sendable {
    public let baseURL: URL
    public let token: String?

    public init(baseURL: URL, token: String?) {
        self.baseURL = baseURL
        self.token = token
    }
}

/// Read/write access to the shared app-group config. Not `Sendable` (wraps `UserDefaults`), so
/// callers construct it locally where they use it rather than passing it across actors.
public struct AppGroupConfigStore {
    /// Must match the App Group entitlement on both the app and widget targets (project.yml).
    public static let appGroupID = "group.com.jeroenniesen.emscontrol"

    private static var prefix: String {
        (Bundle.main.bundleIdentifier ?? "").contains(".dev") ? "widget.dev." : "widget."
    }
    private static var baseURLKey: String { prefix + "base_url" }
    private static var tokenKey: String { prefix + "token" }
    private static var demoModeKey: String { prefix + "demo_mode" }

    private let defaults: UserDefaults

    public init(appGroupID: String = AppGroupConfigStore.appGroupID) {
        // A valid suite name never collides with the app's own domain; fall back defensively so a
        // misconfigured group id degrades to "no shared config" instead of trapping.
        self.defaults = UserDefaults(suiteName: appGroupID) ?? .standard
    }

    /// Test seam: inject a throwaway suite so tests never touch the real shared container.
    init(defaults: UserDefaults) {
        self.defaults = defaults
    }

    // Rotated on login, pairing changes and disconnect. Only the app creates a scope.
    private var scopeKey: String {
        let bundle = Bundle.main.bundleIdentifier ?? ""
        return bundle.contains(".dev") ? "apple.goals.dev" : "apple.goals.release"
    }
    public var goalScope: String? { defaults.string(forKey: scopeKey) }

    @discardableResult
    public func newGoalScope() -> String {
        let id = UUID().uuidString
        defaults.set(id, forKey: scopeKey)
        return id
    }

    public func save(_ config: WidgetServerConfig) {
        defaults.removeObject(forKey: scopeKey)
        defaults.removeObject(forKey: Self.tokenKey)
        defaults.set(config.baseURL.absoluteString, forKey: Self.baseURLKey)
        if let token = config.token, !token.isEmpty {
            defaults.set(token, forKey: Self.tokenKey)
        }
        newGoalScope()
    }

    public func load() -> WidgetServerConfig? {
        guard let raw = defaults.string(forKey: Self.baseURLKey),
              let url = URL(string: raw)
        else { return nil }
        let token = defaults.string(forKey: Self.tokenKey)
        return WidgetServerConfig(baseURL: url, token: token?.isEmpty == true ? nil : token)
    }

    public func clear() {
        defaults.removeObject(forKey: scopeKey)
        defaults.removeObject(forKey: Self.baseURLKey)
        defaults.removeObject(forKey: Self.tokenKey)
    }

    /// When true, the widget reads bundled demo render data from `WidgetSnapshotCache` (no network).
    public var isDemoModeActive: Bool {
        defaults.bool(forKey: Self.demoModeKey)
    }

    public func setDemoModeActive(_ active: Bool) {
        if active {
            defaults.set(true, forKey: Self.demoModeKey)
        } else {
            defaults.removeObject(forKey: Self.demoModeKey)
        }
    }
}

// MARK: - Widget access-token name

/// Builds the `name` under which the per-device widget access token is minted/replaced
/// (`POST /api/auth/tokens {name, replace:true}`, spec §7). The name is the server-side identity of
/// the token, so it must be **stable per device** — every login re-mints under the same name,
/// atomically revoking the previous one. Foundation-only + pure so it is unit-testable without
/// UIKit; the app passes in `UIDevice.current.name`.
public enum WidgetTokenName {
    public static let prefix = "iOS widget"

    /// `"iOS widget · <sanitized device name>"`. The device name is trimmed, has control characters
    /// and interior whitespace collapsed to single spaces, and is capped so a pathological name
    /// can't bloat the token label. Falls back to "iPhone" when the platform yields nothing usable.
    public static func make(deviceName: String) -> String {
        "\(prefix) · \(sanitize(deviceName))"
    }

    static func sanitize(_ raw: String, maxLength: Int = 40) -> String {
        let collapsed = raw
            .components(separatedBy: .whitespacesAndNewlines.union(.controlCharacters))
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        let trimmed = collapsed.isEmpty ? "iPhone" : collapsed
        guard trimmed.count > maxLength else { return trimmed }
        return String(trimmed.prefix(maxLength)).trimmingCharacters(in: .whitespaces)
    }
}

// MARK: - Render model

/// Verdict shown on the widget: a short homeowner word plus whether the EMS is armed (`live`) or
/// only watching (dry-run). `live == false` renders as the "WATCHING" state; `true` as "LIVE".
public struct WidgetVerdict: Codable, Equatable, Sendable {
    public let word: String
    public let live: Bool

    public init(word: String, live: Bool) {
        self.word = word
        self.live = live
    }
}

public enum WidgetVerdictBuilder {
    /// Map a battery mode / planner intent code to the homeowner-facing verdict word. Prefers the
    /// physical `mode` (from /api/battery, available to every widget size) and falls back to the
    /// planner `intent` (only fetched for the medium size). Mirrors the app's `humanizeMode`.
    /// Physical `discharge` = Powering the house (car cover / forced DISCHARGE); only the API
    /// action `full_speed_discharge` is labelled Full-speed discharge (export path).
    public static func word(mode: String?, intent: String? = nil) -> String {
        let raw = firstNonEmpty(mode, intent)
        guard let raw, raw != "--" else { return "Auto" }
        switch raw {
        case "charge", "grid_charge", "grid_charge_to_target", "solar_charge":
            return "Charging"
        case "self_consumption", "auto", "allow_self_consumption", "self_consume", "discharge_for_load":
            return "Self-consumption"
        case "hold", "hold_reserve":
            return "Holding"
        case "discharge":
            return "Powering the house"
        case "full_speed_discharge":
            return "Full-speed discharge"
        case "idle":
            return "Idle"
        default:
            return raw.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    public static func make(dryRun: Bool, mode: String?, intent: String? = nil) -> WidgetVerdict {
        WidgetVerdict(word: word(mode: mode, intent: intent), live: !dryRun)
    }

    private static func firstNonEmpty(_ values: String?...) -> String? {
        for value in values {
            if let value, !value.isEmpty { return value }
        }
        return nil
    }
}

public enum WidgetCarLine {
    /// One-line summary of the next planned car-charge window, e.g. "Car: Mon 23:00 · 9.5 kWh".
    /// Returns `nil` when the EV feature is off or no window is planned, so the medium widget can
    /// simply omit the row. Timezone/locale are injectable for deterministic tests.
    public static func text(
        from carPlan: CarPlanSnapshot,
        timeZone: TimeZone = .current,
        locale: Locale = Locale(identifier: "en_US")
    ) -> String? {
        guard carPlan.enabled,
              let window = carPlan.plan?.windows.first,
              let start = window.start,
              let date = ISOTimestamp.parse(start)
        else { return nil }

        let formatter = DateFormatter()
        formatter.locale = locale
        formatter.timeZone = timeZone
        formatter.dateFormat = "EEE HH:mm"
        let when = formatter.string(from: date)

        let kwh = window.batteryKwh ?? carPlan.plan?.totalPlannedKwh
        if let kwh {
            let value = kwh.formatted(.number.precision(.fractionLength(0 ... 1)).locale(locale))
            return "Car: \(when) · \(value) kWh"
        }
        return "Car: \(when)"
    }
}

/// Render-ready snapshot the widget draws from. It is also the shape cached in the app group so a
/// failed refresh can fall back to the last good data (shown "as of HH:mm").
public struct WidgetRenderData: Codable, Equatable, Sendable {
    public let socPct: Double?
    public let verdict: WidgetVerdict
    public let headline: String?
    public let carLine: String?
    public let asOf: Date
    /// True when this render payload is sample/demo data (not live EMS telemetry).
    public let isDemo: Bool

    public init(
        socPct: Double?,
        verdict: WidgetVerdict,
        headline: String?,
        carLine: String?,
        asOf: Date,
        isDemo: Bool = false
    ) {
        self.socPct = socPct
        self.verdict = verdict
        self.headline = headline
        self.carLine = carLine
        self.asOf = asOf
        self.isDemo = isDemo
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        socPct = try container.decodeIfPresent(Double.self, forKey: .socPct)
        verdict = try container.decode(WidgetVerdict.self, forKey: .verdict)
        headline = try container.decodeIfPresent(String.self, forKey: .headline)
        carLine = try container.decodeIfPresent(String.self, forKey: .carLine)
        asOf = try container.decode(Date.self, forKey: .asOf)
        isDemo = try container.decodeIfPresent(Bool.self, forKey: .isDemo) ?? false
    }

    /// Gallery / placeholder sample so Xcode previews and the widget picker have plausible content.
    public static let sample = WidgetRenderData(
        socPct: 63,
        verdict: WidgetVerdict(word: "Self-consumption", live: true),
        headline: "Running the house on your own sun — saving the battery for the evening peak.",
        carLine: "Car: Mon 23:00 · 9.5 kWh",
        asOf: Date(timeIntervalSince1970: 1_783_000_000)
    )

    /// Offline demo fallback when the demo flag is on but the cache is empty (#256).
    public static let demoSample = WidgetRenderData(
        socPct: 63,
        verdict: WidgetVerdict(word: "Self-consumption", live: false),
        headline: "Running the house on your own sun — saving the battery for the evening peak.",
        carLine: "Car: Mon 23:00 · 9.5 kWh",
        asOf: Date(timeIntervalSince1970: 1_783_000_000),
        isDemo: true
    )

    /// Offline demo render payload for the home-screen widget (App Store review / demo mode).
    public static func make(
        from snapshot: MobileDashboardSnapshot,
        asOf: Date = Date(),
        demo: Bool = false
    ) -> WidgetRenderData {
        let mode = snapshot.battery.currentMode ?? snapshot.decision.desiredMode
        let verdictWord = WidgetVerdictBuilder.word(
            mode: mode,
            intent: snapshot.decision.intent
        )
        let verdict = WidgetVerdict(word: verdictWord, live: false)
        let soc = snapshot.battery.aggregate?.socPct ?? snapshot.status.socPct
        let headline = Self.headline(from: snapshot.decision)
        let carLine = WidgetCarLine.text(from: snapshot.carPlan)
        return WidgetRenderData(
            socPct: soc,
            verdict: verdict,
            headline: headline,
            carLine: carLine,
            asOf: asOf,
            isDemo: demo
        )
    }

    private static func headline(from decision: DecisionSnapshot) -> String? {
        let candidate = decision.homeState?.headline
            ?? decision.planReasonExplained
            ?? decision.reason
        guard let candidate, !candidate.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return nil
        }
        return candidate
    }
}

/// Persists the last good `WidgetRenderData` in the app group for graceful stale rendering.
/// Separate from `AppGroupConfigStore` so config and cache clear independently.
public struct WidgetSnapshotCache {
    private static let key = "widget.last_render"
    private let defaults: UserDefaults

    public init(appGroupID: String = AppGroupConfigStore.appGroupID) {
        self.defaults = UserDefaults(suiteName: appGroupID) ?? .standard
    }

    init(defaults: UserDefaults) {
        self.defaults = defaults
    }

    public func save(_ data: WidgetRenderData) {
        if let encoded = try? JSONEncoder().encode(data) {
            defaults.set(encoded, forKey: Self.key)
        }
    }

    public func load() -> WidgetRenderData? {
        guard let data = defaults.data(forKey: Self.key) else { return nil }
        return try? JSONDecoder().decode(WidgetRenderData.self, from: data)
    }

    public func clear() {
        defaults.removeObject(forKey: Self.key)
    }
}
