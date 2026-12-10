import Foundation

public enum ConnectionRoute: String, Equatable, Sendable {
    case home
    case away
}

public actor HomeAwayRouter {
    private let lanURL: URL
    private let transport: any HTTPTransport
    private let now: @Sendable () -> Date
    private var cached: (route: ConnectionRoute, checkedAt: Date)?
    private var pending: Task<ConnectionRoute, Never>?
    private var generation = 0

    public init(lanURL: URL) {
        self.init(lanURL: lanURL, transport: RemoteURLSessionTransport.probe)
    }

    public init(lanURL: URL, transport: any HTTPTransport, now: @escaping @Sendable () -> Date = Date.init) {
        self.lanURL = lanURL
        self.transport = transport
        self.now = now
    }

    public func route() async -> ConnectionRoute {
        while true {
            if let cached, (0..<60).contains(now().timeIntervalSince(cached.checkedAt)) {
                return cached.route
            }
            let generation = self.generation
            if let pending {
                let result = await pending.value
                guard generation == self.generation else { continue }
                return result
            }
            let probe = Task { [lanURL, transport] in
                guard let status = try? await RemoteHealth.status(baseURL: lanURL, path: "health/live",
                                                                 transport: transport),
                      (200..<300).contains(status) else { return ConnectionRoute.away }
                return .home
            }
            pending = probe
            let result = await probe.value
            guard generation == self.generation else { continue }
            cached = (result, now())
            pending = nil
            return result
        }
    }

    func freshRoute() async -> ConnectionRoute {
        invalidate()
        return await route()
    }

    public func invalidate() {
        generation &+= 1
        pending?.cancel()
        pending = nil
        cached = nil
    }
}
