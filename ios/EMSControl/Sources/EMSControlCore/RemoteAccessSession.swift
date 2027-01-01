import Foundation
import Observation

@MainActor
@Observable
final class RemoteAccessSession {
    private(set) var credentials: RemoteCredentials?
    private(set) var isChanging = false
    private var router: HomeAwayRouter?
    private var signer: (any DeviceSigner)?
    private var awayClient: APIClient?
    private var relayPushWrite: Task<Void, Never>?
    private var syncedRelayPush: RelayPushChange?

    private let store: any RemoteCredentialStore
    private let keys: any DeviceSigningKeyStore
    private let relayPush: RelayPushStore
    private let lan: any HTTPTransport
    private let probe: any HTTPTransport
    private let remoteTransport: @Sendable (URL, RemotePins) -> any HTTPTransport
    private let now: @Sendable () -> Date

    init(
        store: any RemoteCredentialStore = KeychainRemoteCredentialStore(),
        keys: any DeviceSigningKeyStore = KeychainDeviceSigningKeyStore(),
        relayPush: RelayPushStore = RelayPushStore(),
        lan: any HTTPTransport = RemoteURLSessionTransport.direct,
        probe: any HTTPTransport = RemoteURLSessionTransport.probe,
        remoteTransport: @escaping @Sendable (URL, RemotePins) -> any HTTPTransport = {
            RemoteURLSessionTransport(url: $0, pins: $1)
        },
        now: @escaping @Sendable () -> Date = Date.init
    ) {
        self.store = store
        self.keys = keys
        self.relayPush = relayPush
        self.lan = lan
        self.probe = probe
        self.remoteTransport = remoteTransport
        self.now = now
    }

    func restore() throws {
        guard credentials == nil, !isChanging, let saved = try store.load() else { return }
        // Keep the pairing visible and removable if its key cannot be loaded.
        install(saved, signer: try? keys.load(id: saved.keyID))
    }

    func preparePairing(_ raw: String) throws -> RemotePairingRequest {
        let link = try RemotePairingLink(raw)
        return RemotePairingRequest(link: link, replacingKeyID: try store.load()?.keyID)
    }

    func claim(_ request: RemotePairingRequest, name: String) async throws {
        guard !isChanging else { return }
        let previous = try store.load()
        guard previous?.keyID == request.replacingKeyID else { throw RemotePairingError.pairingChanged }
        isChanging = true
        defer { isChanging = false }

        let previousRouter = router
        let keyID = UUID()
        do {
            let newSigner = try keys.create(id: keyID)
            let newCredentials = try await RemotePairingClient(transport: lan, now: now)
                .claim(link: request.link, name: name, signer: newSigner, keyID: keyID)
            try store.save(newCredentials)
            // Best effort: a stale push key is replaced at the next registration anyway, and must
            // never block pairing.
            try? relayPush.clear()
            syncedRelayPush = nil
            install(newCredentials, signer: newSigner)
        } catch {
            try? keys.delete(id: keyID)
            throw error
        }
        if let previous {
            await relayPushWrite?.value
            if let previousSigner = try? keys.load(id: previous.keyID) {
                await revokeOnLAN(previous, signer: previousSigner, router: previousRouter)
            }
            try? keys.delete(id: previous.keyID)
        }
    }

    func route() async -> ConnectionRoute? { await router?.route() }

    func invalidateRoute() async { await router?.invalidate() }

    func client(for route: ConnectionRoute, lanToken: String?) throws -> APIClient {
        guard let credentials else { throw RemoteAccessFailure.pairAgainAtHome }
        if route == .home, let lanToken, !lanToken.isEmpty {
            return APIClient(baseURL: credentials.lanURL, token: lanToken, transport: lan)
        }
        if route == .away, let awayClient { return awayClient }
        guard let signer else { throw RemoteAccessFailure.pairAgainAtHome }
        if route == .home { return signedLANClient(credentials, signer: signer) }
        let authentication = DeviceRequestAuthentication(deviceID: credentials.deviceID, token: credentials.token,
                                                         signer: signer, now: now)
        let client = APIClient(baseURL: credentials.remoteURL,
                               transport: remoteTransport(credentials.remoteURL, credentials.pins),
                               authentication: authentication,
                               remoteFailures: RemoteFailureClassifier(relayURL: credentials.relayURL, probe: probe))
        awayClient = client
        return client
    }

    private func signedLANClient(_ credentials: RemoteCredentials, signer: any DeviceSigner) -> APIClient {
        APIClient(baseURL: credentials.lanURL, transport: lan, authentication: .init(
            deviceID: credentials.deviceID, token: credentials.token, signer: signer, now: now
        ))
    }

    private enum RelayPushChange: Equatable {
        case register(RelayPushRegistration)
        case unregister
    }

    func syncRelayPush(_ registration: RelayPushRegistration?, pairingID: UUID) async {
        guard !isChanging, credentials?.keyID == pairingID, !Task.isCancelled else { return }
        let change = registration.map(RelayPushChange.register) ?? .unregister
        let previous = relayPushWrite
        // Token rotations and opt-out are sent in order, even when the view task is cancelled.
        let task = Task {
            await previous?.value
            await applyRelayPush(change, pairingID: pairingID)
        }
        relayPushWrite = task
        await task.value
    }

    private func pushClient(_ pairing: RemoteCredentials, signer: any DeviceSigner) async -> APIClient? {
        guard let route = await router?.freshRoute(), !isChanging, credentials?.keyID == pairing.keyID else { return nil }
        if route == .home { return signedLANClient(pairing, signer: signer) }
        guard let client = try? client(for: route, lanToken: nil) else { return nil }
        let updated = await client.refreshingPhoneAccess()
        guard updated.phoneManagement, !isChanging, credentials?.keyID == pairing.keyID else { return nil }
        return updated
    }

    private func applyRelayPush(_ change: RelayPushChange, pairingID: UUID) async {
        guard !isChanging, syncedRelayPush != change, let credentials, credentials.keyID == pairingID,
              let signer else { return }
        if change == .unregister {
            // Until this pairing has a push key, there is no relay registration to remove.
            guard let state = try? relayPush.load(), state.pairingID == pairingID else { return }
        }
        guard let client = await pushClient(credentials, signer: signer) else { return }
        syncedRelayPush = nil
        do {
            switch change {
            case .register(let registration):
                let key = try relayPush.publicKey(for: credentials)
                try await client.registerRelayPush(registration, publicKey: key)
            case .unregister:
                try await client.unregisterRelayPush()
            }
        } catch APIClientError.httpStatus(409) {
            if change == .unregister { return }
            // Try again on the next launch, or if the registration changes first.
        } catch {
            return
        }
        if self.credentials?.keyID == pairingID { syncedRelayPush = change }
    }

    func sendRelayPushTest() async -> RelayPushTestOutcome {
        guard !isChanging, let credentials, let signer else { return .failed }
        guard let client = await pushClient(credentials, signer: signer) else { return .notAtHome }
        do {
            try await client.testRelayPush()
            return .sent
        } catch APIClientError.httpStatus(404) {
            return .miniNotEnrolled  // this Mini has no relay (yet)
        } catch APIClientError.httpStatus(409) {
            return .notRegistered
        } catch APIClientError.httpStatus(429) {
            return .rateLimited
        } catch {
            return .failed
        }
    }

    func renewIfDue(route: ConnectionRoute) async {
        guard !isChanging, route == .home, var credentials, let signer else { return }
        let date = now()
        guard date.timeIntervalSince(credentials.lastRenewalAttempt) >= 24 * 60 * 60 else { return }
        guard await router?.freshRoute() == .home, !isChanging, self.credentials == credentials,
              !Task.isCancelled else { return }
        // Persist the attempt before sending so failures, relaunches and concurrent refreshes
        // still respect the daily limit.
        credentials.lastRenewalAttempt = date
        do {
            try store.save(credentials)
        } catch {
            return
        }
        self.credentials = credentials
        guard let expires = try? await RemotePairingClient(transport: lan, now: now).renew(credentials, signer: signer),
              self.credentials?.keyID == credentials.keyID, !isChanging else { return }
        credentials.expiresAt = expires
        if (try? store.save(credentials)) != nil { self.credentials = credentials }
    }

    func unpair() async throws {
        guard !isChanging, let credentials else { return }
        isChanging = true
        defer { isChanging = false }
        let previousRouter = router
        let previousSigner = signer
        // Discard the saved token even if the Mini is unreachable or rejects deletion.
        try forgetLocal()
        await relayPushWrite?.value
        if let previousSigner { await revokeOnLAN(credentials, signer: previousSigner, router: previousRouter) }
        try keys.delete(id: credentials.keyID)
    }

    private func revokeOnLAN(_ credentials: RemoteCredentials, signer: any DeviceSigner, router: HomeAwayRouter?) async {
        let router = router ?? HomeAwayRouter(lanURL: credentials.lanURL, transport: probe, now: now)
        guard await router.freshRoute() == .home else { return }
        try? await signedLANClient(credentials, signer: signer).unregisterRelayPush()
        try? await RemotePairingClient(transport: lan, now: now).unpair(credentials, signer: signer)
    }

    func forget() throws {
        guard !isChanging else { return }
        let keyID = try credentials?.keyID ?? store.load()?.keyID
        try forgetLocal()
        if let keyID { try keys.delete(id: keyID) }
    }

    private func forgetLocal() throws {
        try store.delete()
        try? relayPush.clear()  // best effort: never keeps a phone paired (#503 unpair rule)
        syncedRelayPush = nil
        credentials = nil
        router = nil
        signer = nil
        awayClient = nil
    }

    private func install(_ credentials: RemoteCredentials, signer: (any DeviceSigner)?) {
        self.credentials = credentials
        self.signer = signer
        router = HomeAwayRouter(lanURL: credentials.lanURL, transport: probe, now: now)
        awayClient = nil
        syncedRelayPush = nil
    }
}
