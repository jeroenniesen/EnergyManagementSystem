import SwiftUI
import Network
import VisionKit
import AVFoundation
import UIKit
import EMSControlCore

struct ConnectionView: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(\.colorScheme) private var colorScheme
    @State private var baseURL = "http://"
    @State private var username = ""
    @State private var password = ""
    @State private var accessToken = ""
    @State private var useTokenLogin = false
    @State private var isConnecting = false
    @State private var validationError: String?
    @State private var didPrefill = false
    @State private var showsSettings = false
    @State private var showsScanner = false
    @State private var scannedPairing: PairingPayload?
    // Scanning the QR from EMS is the normal way in; typing an address and signing in is the
    // exception, folded away until it is needed (a saved server, an expired session, an old
    // address-only QR that still needs a password, or an error).
    @State private var showsManual = false

    private let discovery = ServerDiscovery()
    @State private var lanBrowser = LanServerBrowser()
    private let credentialStore = KeychainCredentialStore()

    private var theme: EMSTheme {
        colorScheme == .dark ? .dark : .light
    }

    private var errorMessage: String? {
        validationError ?? dashboardStore.lastError
    }

    var body: some View {
        NavigationStack {
            ZStack {
                themeColor(theme.background)
                    .ignoresSafeArea()

                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Connect to your EMS")
                                .font(.title2.weight(.semibold))
                                .foregroundStyle(themeColor(theme.text))
                            Text("Scan the QR code from EMS on your computer, or look around first with the demo.")
                                .foregroundStyle(themeColor(theme.muted))
                        }

                        VStack(alignment: .leading, spacing: 10) {
                            Button {
                                Task { await openScanner() }
                            } label: {
                                Label("Scan QR code", systemImage: "qrcode.viewfinder")
                            }
                            .buttonStyle(PrimaryEMSButtonStyle(theme: theme))
                            .disabled(dashboardStore.isChangingRemotePairing)
                            .accessibilityIdentifier("connection.scan")
                            Text("In EMS, open Manage → Settings → Remote access. Your iPhone needs to be on your home Wi-Fi.")
                                .font(.footnote)
                                .foregroundStyle(themeColor(theme.muted))
                        }

                        if dashboardStore.authFailed {
                            Text("Your session expired. Please sign in again.")
                                .font(.footnote)
                                .foregroundStyle(themeColor(theme.warningText))
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }

                        // B-09 / #129 cold fail: restored client, EMS down → three-line banner
                        // (Laatst bekend —), not a raw URLError dump under the sign-in form.
                        if dashboardStore.failureState.showUnreachableBanner {
                            UnreachableFailureBanner(
                                lastUpdatedAt: dashboardStore.failureState.lastContactAt,
                                theme: theme,
                                remoteFailure: dashboardStore.failureState.remoteFailure,
                                retry: { await dashboardStore.refresh() }
                            )
                        } else if dashboardStore.isChangingRemotePairing {
                            ProgressView("Updating remote access…")
                        } else if dashboardStore.isLoading {
                            ProgressView("Loading EMS dashboard…")
                        }

                        DisclosureGroup(isExpanded: $showsManual) {
                            VStack(alignment: .leading, spacing: 12) {
                                lanSearchSection
                                fieldLabel("Server address")
                                if let pairing = scannedPairing, pairing.baseURL.absoluteString == baseURL,
                                   let label = pairing.serverLabel {
                                    Text(label).font(.subheadline.weight(.semibold))
                                }
                                TextField("http://ems.local:8080", text: $baseURL)
                                    .textInputAutocapitalization(.never)
                                    .keyboardType(.URL)
                                    .autocorrectionDisabled()
                                    .textContentType(.URL)
                                    .modifier(EMSFieldStyle(theme: theme, invalid: validationError != nil))
                                    .onChange(of: baseURL) { _, _ in validationError = nil }

                                if useTokenLogin {
                                    fieldLabel("Access token")
                                    SecureField("Paste an access token", text: $accessToken)
                                        .textInputAutocapitalization(.never)
                                        .autocorrectionDisabled()
                                        .textContentType(.password)
                                        .modifier(EMSFieldStyle(theme: theme, invalid: false))
                                } else {
                                    fieldLabel("Username")
                                    TextField("username", text: $username)
                                        .textInputAutocapitalization(.never)
                                        .autocorrectionDisabled()
                                        .textContentType(.username)
                                        .modifier(EMSFieldStyle(theme: theme, invalid: false))

                                    fieldLabel("Password")
                                    SecureField("password", text: $password)
                                        .textInputAutocapitalization(.never)
                                        .autocorrectionDisabled()
                                        .textContentType(.password)
                                        .submitLabel(.go)
                                        .onSubmit { Task { await submit() } }
                                        .modifier(EMSFieldStyle(theme: theme, invalid: false))
                                }

                                if showsHTTPWarning {
                                    Text("Local HTTP can expose your credentials to devices on the same trusted LAN or VPN.")
                                        .font(.footnote)
                                        .foregroundStyle(themeColor(theme.warningText))
                                }

                                Button(useTokenLogin ? "Use username & password" : "Use an access token instead") {
                                    useTokenLogin.toggle()
                                    validationError = nil
                                }
                                .font(.footnote.weight(.semibold))
                                .foregroundStyle(themeColor(theme.accent))
                                .padding(.top, 2)
                            }
                            .padding(20)
                            .background(themeColor(theme.panel))
                            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                            .overlay {
                                RoundedRectangle(cornerRadius: 16, style: .continuous)
                                    .stroke(themeColor(theme.line), lineWidth: 1)
                            }

                            Button(connectButtonTitle) {
                                Task { await submit() }
                            }
                            .buttonStyle(PrimaryEMSButtonStyle(theme: theme))
                            .disabled(isConnecting || dashboardStore.isChangingRemotePairing)
                            .padding(.top, 4)
                        } label: {
                            Text("Other ways to connect")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(themeColor(theme.accent))
                        }
                        .accessibilityIdentifier("connection.manual")

                        VStack(spacing: 12) {
                            Button("View Demo") {
                                dashboardStore.loadDemo()
                            }
                            .buttonStyle(SecondaryEMSButtonStyle(theme: theme))
                            .accessibilityIdentifier("connection.viewDemo")
                        }

                        if let pairingError = dashboardStore.remotePairingError {
                            Text(LocalizedStringKey(pairingError.messageKey))
                                .font(.footnote)
                                .foregroundStyle(themeColor(theme.error))
                        }

                        if let error = errorMessage, !dashboardStore.failureState.showUnreachableBanner {
                            Text(error)
                                .font(.footnote)
                                .foregroundStyle(themeColor(theme.error))
                                .padding(16)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(themeColor(theme.panel))
                                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                                .overlay {
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .stroke(themeColor(theme.error).opacity(0.35), lineWidth: 1)
                                }
                        }

                        // #257: privacy/support reachable before sign-in (App Review).
                        VStack(alignment: .leading, spacing: 10) {
                            Link("Privacy Policy", destination: AppLinks.privacyPolicyURL())
                                .font(.footnote.weight(.semibold))
                            Link("Support", destination: AppLinks.supportURL())
                                .font(.footnote.weight(.semibold))
                            Button("Settings") {
                                showsSettings = true
                            }
                            .font(.footnote.weight(.semibold))
                        }
                        .foregroundStyle(themeColor(theme.accent))
                        .padding(.top, 8)
                    }
                    .padding(20)
                }
            }
            .navigationTitle("EMS")
            .sheet(isPresented: $showsScanner) {
                PairingScannerSheet(finish: acceptPairingCode)
            }
            .sheet(isPresented: $showsSettings) {
                SettingsView(showsSignOut: false)
            }
        }
        .onAppear {
            prefillSavedServer()
            if dashboardStore.authFailed { showsManual = true }
        }
        .onChange(of: validationError) { _, error in
            if error != nil { showsManual = true }
        }
    }

    private func openScanner() async {
        guard await PairingCodeScanner.isAvailable() else {
            validationError = String(localized: "Scanning unavailable. Enter the server address below.")
            return
        }
        showsScanner = true
    }

    private func acceptPairingCode(_ raw: String?) {
        showsScanner = false
        guard let raw else {
            validationError = String(localized: "Scanning unavailable. Enter the server address below.")
            return
        }
        dashboardStore.clearRemotePairingError()
        do {
            let payload = try discovery.parsePairingPayload(raw)
            username = ""
            password = ""
            accessToken = ""
            useTokenLogin = false
            scannedPairing = payload
            baseURL = payload.baseURL.absoluteString
            validationError = nil
            showsManual = true  // an address-only code: sign in next
        } catch {
            validationError = String(localized: "This pairing code is invalid. Enter the server address below.")
        }
    }

    /// Find an EMS that announces itself on this Wi-Fi (`_hems._tcp`); tapping one fills the
    /// address. Nothing is sent on the network until the user taps the button.
    @ViewBuilder
    private var lanSearchSection: some View {
        Button {
            lanBrowser.start()
        } label: {
            if lanBrowser.isSearching {
                Label("Searching your home network…", systemImage: "wifi")
            } else {
                Label("Find on home network", systemImage: "wifi")
            }
        }
        .disabled(lanBrowser.isSearching)
        .accessibilityIdentifier("connection.findOnLan")

        ForEach(lanBrowser.found) { server in
            Button {
                baseURL = server.url.absoluteString
                validationError = nil
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(server.name).font(.subheadline.weight(.semibold))
                    Text(server.url.absoluteString).font(.footnote)
                }
            }
            .accessibilityIdentifier("connection.lanServer")
        }

        if lanBrowser.finishedEmpty {
            Text("No EMS found on this network. Enter the address below.")
                .font(.footnote)
        }
    }

    private func fieldLabel(_ text: LocalizedStringKey) -> some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .foregroundStyle(themeColor(theme.muted))
    }

    private var connectButtonTitle: String {
        if isConnecting { return String(localized: "Connecting...") }
        return useTokenLogin ? String(localized: "Connect") : String(localized: "Sign In")
    }

    private var trimmedToken: String {
        accessToken.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var showsHTTPWarning: Bool {
        let http = baseURL.lowercased().trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("http://")
        guard http else { return false }
        return useTokenLogin ? !trimmedToken.isEmpty : !password.isEmpty
    }

    // Prefill the last server we talked to (e.g. after a session-expiry bounce) so the operator only
    // has to re-enter credentials, not the address. Runs once.
    private func prefillSavedServer() {
        guard !didPrefill else { return }
        didPrefill = true
        if let saved = try? credentialStore.lastBaseURL() {
            baseURL = saved.absoluteString
            showsManual = true
        }
    }

    private func submit() async {
        if useTokenLogin {
            await connectWithToken()
        } else {
            await signIn()
        }
    }

    // Primary flow: username/password → session token + provisioned per-device widget access token.
    private func signIn() async {
        isConnecting = true
        defer { isConnecting = false }
        do {
            let url = try discovery.normalizedManualURL(baseURL)
            try await dashboardStore.login(
                baseURL: url,
                username: username,
                password: password,
                deviceName: UIDevice.current.name
            )
            dashboardStore.noteInteractiveConnection()
            // login() calls refresh(); if the dashboard couldn't load, surface why (but we ARE
            // signed in — the token is stored, a pull-to-refresh will recover).
            if dashboardStore.snapshot == nil {
                validationError = dashboardStore.lastError ?? String(localized: "Signed in, but couldn't load the dashboard.")
            } else {
                validationError = nil
            }
        } catch let error as APIClientError {
            validationError = loginErrorMessage(error)
        } catch let urlError as URLError {
            validationError = networkErrorMessage(urlError)
        } catch {
            validationError = (error as? LocalizedError)?.errorDescription ?? String(describing: error)
        }
    }

    // Fallback flow for machine-token users: paste a long-lived access token. Only the LITERAL
    // paste-field contents are ever treated as an access token and fed to the widget — see
    // DashboardStore.saveConnectedServer. When the paste field is empty this falls back to
    // whatever token is already saved for this server (typically the interactive/SESSION token
    // from a password login) so the app can still connect, but that fallback token must NEVER be
    // mirrored to the widget (spec §7 invariant — the widget only ever carries a dedicated access
    // token).
    private func connectWithToken() async {
        isConnecting = true
        defer { isConnecting = false }
        do {
            let url = try discovery.normalizedManualURL(baseURL)
            let pastedToken = trimmedToken.nilIfEmpty
            let savedToken = (try? credentialStore.token(for: url)) ?? ""
            let token = pastedToken ?? savedToken.nilIfEmpty
            let client = APIClient(baseURL: url, token: token)

            _ = try await client.fetchLiveHealth()
            _ = try await client.fetchReadyHealth()
            let auth = try await client.fetchAuthStatus()

            if auth.required && (token ?? "").isEmpty {
                validationError = String(localized: "This EMS requires an access token.")
                return
            }
            if auth.required && !auth.authenticated {
                validationError = String(localized: "Access token rejected.")
                return
            }
            validationError = nil
            dashboardStore.client = client
            // widgetAccessToken is the pasted token ONLY — if the field was empty, `token` may be a
            // fallback session-slot token, which must never reach the widget.
            try? dashboardStore.saveConnectedServer(client: client, widgetAccessToken: pastedToken)
            dashboardStore.noteInteractiveConnection()
            await dashboardStore.refresh()
        } catch let error as APIClientError {
            validationError = loginErrorMessage(error)
        } catch let urlError as URLError {
            validationError = networkErrorMessage(urlError)
        } catch {
            validationError = (error as? LocalizedError)?.errorDescription ?? String(describing: error)
        }
    }

    private func loginErrorMessage(_ error: APIClientError) -> String {
        switch error {
        case .httpStatus(401):
            return useTokenLogin ? String(localized: "Access token rejected.") : String(localized: "Invalid username or password.")
        case let .httpStatus(code):
            return String(localized: "The server returned an error (HTTP \(code)).")
        case .invalidResponse:
            return String(localized: "The server sent a response the app couldn't read.")
        case let .incompatibleServer(version):
            return String(localized: "This app isn't compatible with the EMS server (API v\(version)).")
        }
    }

    private func networkErrorMessage(_ error: URLError) -> String {
        String(localized: "Couldn't reach the server. Check the address and your connection.")
    }
}

private extension String {
    var nilIfEmpty: String? {
        isEmpty ? nil : self
    }
}

private struct EMSFieldStyle: ViewModifier {
    let theme: EMSTheme
    let invalid: Bool

    func body(content: Content) -> some View {
        content
            .padding(14)
            .background(themeColor(theme.secondaryPanel))
            .foregroundStyle(themeColor(theme.text))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(invalid ? theme.error : theme.line), lineWidth: 1)
            }
    }
}

private struct PrimaryEMSButtonStyle: ButtonStyle {
    let theme: EMSTheme

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 14)
            .background(themeColor(theme.accent).opacity(configuration.isPressed ? 0.85 : 1))
            .foregroundStyle(themeColor(theme.background))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

private struct SecondaryEMSButtonStyle: ButtonStyle {
    let theme: EMSTheme

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 14)
            .background(themeColor(theme.panel).opacity(configuration.isPressed ? 0.88 : 1))
            .foregroundStyle(themeColor(theme.text))
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(themeColor(theme.line), lineWidth: 1)
            }
    }
}


struct RemotePairingConfirmation: View {
    let request: RemotePairingRequest
    let cancel: () -> Void
    let confirm: () -> Void

    var body: some View {
        List {
            Section("Home network address") {
                Text(request.link.lanURL.absoluteString)
            }
            Section("Remote address") {
                Text(request.link.remoteURL.absoluteString)
            }
            Section {
                if request.replacesExistingPairing {
                    Button("Replace current pairing", role: .destructive, action: confirm)
                } else {
                    Button("Pair", action: confirm)
                }
            }
        }
        .navigationTitle("Pair with this Mini?")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Cancel", role: .cancel, action: cancel)
            }
        }
    }
}

struct PairingScannerSheet: View {
    @Environment(DashboardStore.self) private var dashboardStore
    @Environment(\.dismiss) private var dismiss
    @State private var replacement: RemotePairingRequest?
    let finish: (String?) -> Void

    var body: some View {
        NavigationStack {
            if let replacement {
                RemotePairingConfirmation(request: replacement) {
                    dismiss()
                } confirm: {
                    claim(replacement)
                }
            } else {
                PairingCodeScanner(finish: accept)
                    .navigationTitle("Scan pairing code")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button("Cancel") { dismiss() }
                        }
                    }
            }
        }
    }

    private func accept(_ raw: String?) {
        guard let raw, RemotePairingLink.recognizes(raw) else {
            dismiss()
            finish(raw)
            return
        }
        guard let request = dashboardStore.prepareRemotePairing(raw) else {
            dismiss()
            return
        }
        if request.replacesExistingPairing {
            replacement = request
        } else {
            claim(request)
        }
    }

    private func claim(_ request: RemotePairingRequest) {
        dismiss()
        Task { await dashboardStore.pairRemote(request, deviceName: UIDevice.current.model) }
    }
}

struct PairingCodeScanner: UIViewControllerRepresentable {
    let finish: (String?) -> Void

    @MainActor
    static func isAvailable() async -> Bool {
        guard DataScannerViewController.isSupported,
              await AVCaptureDevice.requestAccess(for: .video) else { return false }
        return DataScannerViewController.isAvailable
    }

    func makeCoordinator() -> Coordinator { Coordinator(finish: finish) }

    func makeUIViewController(context: Context) -> ScannerHost {
        ScannerHost(coordinator: context.coordinator)
    }

    func updateUIViewController(_ controller: ScannerHost, context: Context) {}

    @MainActor
    final class ScannerHost: UIViewController {
        private let scanner = DataScannerViewController(
            recognizedDataTypes: [.barcode(symbologies: [.qr])],
            recognizesMultipleItems: false, isHighlightingEnabled: true
        )
        private let coordinator: Coordinator

        init(coordinator: Coordinator) {
            self.coordinator = coordinator
            super.init(nibName: nil, bundle: nil)
        }

        required init?(coder: NSCoder) { return nil }

        override func viewDidLoad() {
            super.viewDidLoad()
            scanner.delegate = coordinator
            addChild(scanner)
            scanner.view.frame = view.bounds
            scanner.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(scanner.view)
            scanner.didMove(toParent: self)
        }

        override func viewDidAppear(_ animated: Bool) {
            super.viewDidAppear(animated)
            do { try scanner.startScanning() }
            catch { coordinator.complete(nil) }
        }

        override func viewWillDisappear(_ animated: Bool) {
            super.viewWillDisappear(animated)
            scanner.stopScanning()
        }
    }

    @MainActor
    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        private var finish: ((String?) -> Void)?
        init(finish: @escaping (String?) -> Void) { self.finish = finish }

        func complete(_ raw: String?) {
            let callback = finish
            finish = nil
            callback?(raw)
        }

        func dataScanner(_ controller: DataScannerViewController, didAdd addedItems: [RecognizedItem],
                         allItems: [RecognizedItem]) {
            for item in addedItems {
                if case let .barcode(code) = item, let payload = code.payloadStringValue {
                    controller.stopScanning()
                    complete(payload)
                    return
                }
            }
        }

        func dataScanner(_ controller: DataScannerViewController, becameUnavailableWithError error: DataScannerViewController.ScanningUnavailable) {
            complete(nil)
        }
    }
}

/// Browses for EMS servers announced as `_hems._tcp` and resolves each to an IPv4 base URL.
/// Runs for a few seconds after the user taps "Find on home network", then stops.
@MainActor
@Observable
final class LanServerBrowser {
    struct Found: Identifiable, Hashable {
        let id: String
        let name: String
        let url: URL
    }

    private(set) var found: [Found] = []
    private(set) var isSearching = false
    private(set) var finishedEmpty = false
    private var browser: NWBrowser?
    private var resolvers: [String: NWConnection] = [:]
    private var generation = 0

    func start() {
        stop()
        found = []
        finishedEmpty = false
        isSearching = true
        generation += 1
        let current = generation
        let browser = NWBrowser(
            for: .bonjour(type: LanServerAddress.serviceType, domain: nil),
            using: .tcp
        )
        browser.browseResultsChangedHandler = { [weak self] results, _ in
            let endpoints = results.map(\.endpoint)
            Task { @MainActor in self?.resolve(endpoints, generation: current) }
        }
        browser.start(queue: .main)
        self.browser = browser
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(6))
            guard let self, self.generation == current else { return }
            self.stop()
            self.finishedEmpty = self.found.isEmpty
        }
    }

    func stop() {
        browser?.cancel()
        browser = nil
        for connection in resolvers.values {
            connection.cancel()
        }
        resolvers = [:]
        isSearching = false
    }

    private func resolve(_ endpoints: [NWEndpoint], generation current: Int) {
        guard current == generation, isSearching else { return }
        for endpoint in endpoints {
            guard case let .service(name, _, _, _) = endpoint else { continue }
            let key = "\(endpoint)"
            if resolvers[key] != nil || found.contains(where: { $0.id == key }) { continue }
            let parameters = NWParameters.tcp
            if let ip = parameters.defaultProtocolStack.internetProtocol as? NWProtocolIP.Options {
                ip.version = .v4
            }
            let connection = NWConnection(to: endpoint, using: parameters)
            resolvers[key] = connection
            connection.stateUpdateHandler = { [weak self] state in
                switch state {
                case .ready:
                    let remote = connection.currentPath?.remoteEndpoint
                    Task { @MainActor in
                        self?.resolved(key: key, name: name, remote: remote, generation: current)
                    }
                case .failed, .cancelled:
                    Task { @MainActor in self?.resolvers[key] = nil }
                default:
                    break
                }
            }
            connection.start(queue: .main)
        }
    }

    private func resolved(key: String, name: String, remote: NWEndpoint?, generation current: Int) {
        resolvers.removeValue(forKey: key)?.cancel()
        guard current == generation,
              case let .hostPort(host, port) = remote,
              let url = LanServerAddress.baseURL(host: "\(host)", port: port.rawValue),
              !found.contains(where: { $0.url == url })
        else { return }
        found.append(Found(id: key, name: name, url: url))
    }
}
