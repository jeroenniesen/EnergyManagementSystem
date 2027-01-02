import SwiftUI
import EMSControlCore

@main
struct EMSControlApp: App {
    @UIApplicationDelegateAdaptor(PushAppDelegate.self) private var appDelegate
    @State private var dashboardStore = DashboardStore(client: nil)

    init() {
        WidgetTimelineReloader.install()
        WatchBridge.shared.activate()
    }

    var body: some Scene {
        WindowGroup {
            let relayPush = relayPushSession
            root
                .environment(dashboardStore)
                .environment(appDelegate.notificationRouter)
                .environment(appDelegate.pushRegistration)
                .onChange(of: pushSession, initial: true) { _, session in
                    appDelegate.pushRegistration.updateSession(session)
                }
                .onChange(of: relayPush.pairingID != nil, initial: true) { _, paired in
                    appDelegate.pushRegistration.updateRelayPairing(paired)
                }
                .task(id: relayPush) {
                    guard let pairingID = relayPush.pairingID, relayPush.ready else { return }
                    await dashboardStore.syncRelayPush(relayPush.registration, pairingID: pairingID)
                }
        }
    }

    @ViewBuilder private var root: some View {
        #if targetEnvironment(simulator)
        if ProcessInfo.processInfo.environment["EMS_UI_DEMO"] == "1",
           ProcessInfo.processInfo.arguments.contains("-UITestSoftware") {
            SoftwareView().environment(DashboardStore(client: SoftwareFixture.client))
        } else {
            AppShellView()
        }
        #else
        AppShellView()
        #endif
    }

    private var pushSession: PushRegistration.Session {
        .init(client: dashboardStore.managementClient)
    }

    private struct RelayPushSession: Equatable {
        let pairingID: UUID?
        let ready: Bool
        let registration: RelayPushRegistration?
    }

    private var relayPushSession: RelayPushSession {
        let push = appDelegate.pushRegistration
        let pairingID = dashboardStore.demoSessionActive ? nil : dashboardStore.remotePairingID
        let registration = push.isEnabled ? push.relayRegistration : nil
        let ready = (dashboardStore.connectionRoute == .home || dashboardStore.client?.phoneManagement == true)
            && !dashboardStore.isChangingRemotePairing
            && (!push.isEnabled || registration != nil)
        return RelayPushSession(pairingID: pairingID, ready: ready, registration: registration)
    }
}
