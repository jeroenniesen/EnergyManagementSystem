import SwiftUI
import EMSControlCore

@main
struct EMSControlApp: App {
    @UIApplicationDelegateAdaptor(PushAppDelegate.self) private var appDelegate
    @State private var dashboardStore = DashboardStore(client: nil)

    init() {
        WidgetTimelineReloader.install()
    }

    var body: some Scene {
        WindowGroup {
            AppShellView()
                .environment(dashboardStore)
                .environment(appDelegate.notificationRouter)
                .environment(appDelegate.pushRegistration)
                .onChange(of: pushSession, initial: true) { _, session in
                    appDelegate.pushRegistration.updateSession(session)
                }
        }
    }

    private var pushSession: PushRegistration.Session {
        .init(client: dashboardStore.demoSessionActive ? nil : dashboardStore.lanClient)
    }
}
