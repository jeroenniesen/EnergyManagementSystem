import Foundation
import Observation

@MainActor
@Observable
public final class ActivityStore {
    public var client: APIClient?
    public private(set) var upcoming: [PlannedActivity] = []
    public private(set) var timeZone: String?
    private var generation = 0
    public private(set) var entries: [AuditEntry] = []
    public private(set) var isLoading = false
    public private(set) var errorMessage: String?
    /// When the last successful load completed. Drives the "last updated" / stale label.
    public private(set) var lastUpdatedAt: Date?
    /// True when a refresh failed but previously-loaded entries are still on screen.
    public private(set) var isStale = false
    public private(set) var isDemo = false

    private let now: () -> Date
    /// Identity of the server whose entries are cached; a switch to a different server/token wipes
    /// the previous server's activity immediately (mirrors ChatStore.sessionKey / InsightsStore).
    private var serverKey: String

    public init(client: APIClient?, now: @escaping () -> Date = { Date() }) {
        self.client = client
        self.now = now
        self.serverKey = Self.serverKey(client)
    }

    public func refresh() async {
        guard let client else { return }

        generation += 1
        let request = generation
        isLoading = true
        defer { if request == generation { isLoading = false } }

        do {
            let data = try await client.fetchActivity()
            guard request == generation, !Task.isCancelled else { return }
            entries = data.entries
            upcoming = data.upcoming ?? []
            timeZone = data.timeZone
            errorMessage = nil
            lastUpdatedAt = now()
            isStale = false
        } catch {
            guard request == generation, !Task.isCancelled else { return }
            upcoming = []
            errorMessage = emsFailureMessage(error)
            // Old entries stay visible; flag them stale so the UI can warn.
            isStale = !entries.isEmpty
        }
    }

    public func setClient(_ client: APIClient?) {
        let nextKey = Self.serverKey(client)
        let changed = nextKey != serverKey
        self.client = client
        serverKey = nextKey
        isDemo = false
        if changed {
            generation += 1
            isLoading = false
            upcoming = []
            timeZone = nil
            entries = []
            errorMessage = nil
            lastUpdatedAt = nil
            isStale = false
        }
    }

    // Populate from coded demo fixtures — no server to read.
    public func setDemo() {
        generation += 1
        isLoading = false
        upcoming = []
        timeZone = nil
        client = nil
        serverKey = "demo"
        isDemo = true
        entries = AuditEntry.demoEntries
        errorMessage = nil
        lastUpdatedAt = now()
        isStale = false
    }

    private static func serverKey(_ client: APIClient?) -> String {
        guard let client else { return "none" }
        return "\(client.baseURL.absoluteString)|\(client.token ?? "")"
    }
}

/// Keep the audit feed untouched and merge recoveries in the installation's calendar.
public struct ActivityDay: Identifiable {
    public enum Event: Identifiable {
        case change(AuditEntry)
        case recovery(NotificationItem)

        public var id: String {
            switch self {
            case let .change(entry): "change-\(entry.id)"
            case let .recovery(item): "recovery-\(item.id)"
            }
        }

        fileprivate var timestamp: String {
            switch self {
            case let .change(entry): entry.ts
            case let .recovery(item): item.ts
            }
        }
    }

    public let date: Date?
    public let events: [Event]
    public var id: Date? { date }

    public static func timeline(entries: [AuditEntry], recoveries: [NotificationItem], zone: TimeZone) -> [Self] {
        var calendar = Calendar.current
        calendar.timeZone = zone
        let events = entries.map(Event.change) + recoveries.map(Event.recovery)
        let dated = events.map { (event: $0, date: ISOTimestamp.parse($0.timestamp)) }
            .sorted { ($0.date ?? .distantPast) > ($1.date ?? .distantPast) }
        let groups = Dictionary(grouping: dated) { $0.date.map { calendar.startOfDay(for: $0) } }
        return groups.keys.sorted { ($0 ?? .distantPast) > ($1 ?? .distantPast) }.map {
            Self(date: $0, events: (groups[$0] ?? []).map(\.event))
        }
    }
}
