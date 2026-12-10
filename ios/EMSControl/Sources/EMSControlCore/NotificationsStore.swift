import Foundation
import Observation

// Backs the dashboard's "Your week" digest card + notifications entry row and the pushed
// notifications list. Mirrors the web pairing: the header-bell feed (GET /api/notifications,
// POST /api/notifications/read — Notifications.tsx) and the weekly digest (GET /api/digest —
// WeekDigest.tsx). Reads are best-effort like the web polls: a failed refresh keeps the
// last-known feed on screen. The one write (mark-all-read) is optimistic exactly like the web
// bell — the dot clears immediately and a failed POST just leaves it to resync on next refresh.
@MainActor
@Observable
public final class NotificationsStore {
    // Matches the endpoint's default page; generous for a feed that is sparse by construction
    // (dedupe_key collapses repeats server-side).
    public static let feedLimit = 50

    public var client: APIClient?
    public private(set) var items: [NotificationItem] = []
    public private(set) var unread = 0
    public private(set) var digest: WeekDigest?
    public private(set) var isLoading = false
    public private(set) var loaded = false
    public private(set) var errorMessage: String?
    public private(set) var isDemo = false

    /// Identity of the server whose data is cached, so a switch to a different server/token wipes
    /// the previous server's data immediately (mirrors CarStore / ActivityStore / InsightsStore).
    private var serverKey: String

    /// The week the user stepped to with ‹ › (YYYY-MM-DD Monday), nil = the server's default week.
    /// `refresh()` must honour it — without an anchor, any list-open or pull-to-refresh silently
    /// resets the digest panel to the default week (web parity: WeekDigest keeps its own anchor).
    private var digestWeek: String?
    private var digestGeneration = 0

    /// Bumped by `markAllRead()` so a refresh that was already in flight when the user tapped
    /// "mark all read" knows its feed response predates the read POST and must not re-alarm
    /// (re-raise `unread` / un-bold rows) with stale counts.
    private var readGeneration = 0

    public init(client: APIClient?) {
        self.client = client
        self.serverKey = Self.serverKey(client)
    }

    public func refresh() async {
        guard let client else { return }

        isLoading = true
        defer { isLoading = false }

        let generation = readGeneration
        let digestRequest = digestGeneration
        do {
            async let feed = client.fetchNotifications(limit: Self.feedLimit)
            // The digest is best-effort: an older backend without /api/digest (or a week the
            // server can't report on) must not blank the notifications feed — mirrors CarStore's
            // sessions handling. A failure keeps whatever digest was already shown.
            async let digestResult = client.fetchDigest(week: digestWeek)
            let response = try await feed
            let nextDigest = try? await digestResult
            guard generation == readGeneration, !isDemo else { return }
            items = response.items
            unread = response.unread
            if let nextDigest, digestRequest == digestGeneration {
                digest = nextDigest
            }
            errorMessage = nil
            loaded = true
        } catch {
            guard generation == readGeneration, !isDemo else { return }
            // Keep the last-known feed visible (web-bell behaviour) and surface the error.
            errorMessage = emsFailureMessage(error)
        }
    }

    public func priorWeekSavingDifference(for current: WeekDigest) async -> Double? {
        guard let client, let anchor = current.mondayAnchor, let saved = current.savedEur,
              current.daysTotal == 7, !current.partial else { return nil }
        let previousAnchor = WeekDigest.shiftWeek(anchor, by: -1)
        guard previousAnchor != anchor,
              let previous = try? await client.fetchDigest(week: previousAnchor),
              !Task.isCancelled, previous.mondayAnchor == previousAnchor,
              previous.daysTotal == 7, !previous.partial, let lastSaved = previous.savedEur else {
            return nil
        }
        return saved - lastSaved
    }

    /// Load the digest for the week containing `week` (YYYY-MM-DD); nil = the server's default
    /// (last completed Mon-Sun week). A failure keeps the currently shown digest.
    public func loadDigest(week: String?) async {
        guard let client else { return }
        let generation = readGeneration
        digestGeneration &+= 1
        let request = digestGeneration
        let fresh = try? await client.fetchDigest(week: week)
        guard generation == readGeneration, request == digestGeneration, !isDemo, !Task.isCancelled else { return }
        if let fresh {
            digest = fresh
            digestWeek = week  // anchor only on success, so digest + anchor never desync
        }
    }

    /// Step to the previous/next week, mirroring the web WeekDigest's ‹ › stepper (which computes
    /// the adjacent Monday from the current label instead of a second round-trip).
    public func stepDigestWeek(direction: Int) async {
        guard let monday = digest?.mondayAnchor else { return }
        await loadDigest(week: WeekDigest.shiftWeek(monday, by: direction))
    }

    /// True when the ‹ › stepper can do anything: a live server plus a parseable week label.
    public var canStepDigestWeek: Bool {
        client != nil && digest?.mondayAnchor != nil
    }

    @discardableResult
    public func markAllRead() async -> RemoteAccessFailure? {
        guard unread > 0 else { return nil }
        let previousItems = items
        let previousUnread = unread
        let key = serverKey
        // Optimistic, like the web bell: the dot clears immediately; a failed POST leaves the
        // local state to resync on the next refresh (never rolls back to re-alarm the user).
        readGeneration += 1  // invalidate any refresh already in flight — its feed is pre-POST
        items = items.map { item in
            var next = item
            next.read = true
            return next
        }
        unread = 0
        guard let client else { return nil }  // demo / disconnected: keep the optimistic state
        let generation = readGeneration
        do {
            let fresh = try await client.markNotificationsRead()
            if key == serverKey, generation == readGeneration, !isDemo { unread = fresh }
        } catch let failure as RemoteAccessFailure {
            guard key == serverKey, generation == readGeneration, !isDemo else { return nil }
            items = previousItems
            unread = previousUnread
            return failure
        } catch {
            // Keep the LAN's optimistic behavior.
        }
        return nil
    }

    public func setClient(_ client: APIClient?) {
        let nextKey = Self.serverKey(client)
        let changed = nextKey != serverKey
        self.client = client
        serverKey = nextKey
        isDemo = false
        if changed {
            items = []
            unread = 0
            digest = nil
            digestWeek = nil
            errorMessage = nil
            loaded = false
        }
    }

    // Populate from coded demo fixtures (EMS_UI_DEMO=1) — no server to read/write.
    public func setDemo() {
        readGeneration += 1  // drop any in-flight live refresh
        client = nil
        serverKey = "demo"
        isDemo = true
        items = NotificationItem.demoItems
        unread = NotificationItem.demoItems.filter { !$0.read }.count
        digest = .demo
        digestWeek = nil
        errorMessage = nil
        loaded = true
    }

    private static func serverKey(_ client: APIClient?) -> String {
        guard let client else { return "none" }
        return "\(client.baseURL.absoluteString)|\(client.token ?? "")"
    }
}
