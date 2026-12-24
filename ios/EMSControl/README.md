# EMS Control iOS

Native SwiftUI iOS app for the Energy Management System.

## First Launch

- Enter a LAN or VPN EMS URL such as `http://192.168.1.20:8080`.
- Or choose Demo mode to inspect the app without a server.
- LAN setup also accepts QR payloads such as `{"base_url":"http://ems.local:8080","server_label":"Home EMS"}`.
  Enter LAN access tokens separately.

## Pair a Mini for remote access

On your home network, open **Settings → Access & security → Remote access** in EMS and select
**Pair a phone**. Scan the code from the app's connection screen or **Settings → Remote access**.
The iOS Camera app can also open the pairing link in EMS Control.

The app selects **Home** when it can reach the Mini on the LAN and **Away** when it connects through
the EMS relay. Away access is view-only. A LAN login takes precedence at home. If the app asks
you to pair again, scan a fresh code on your home network. **Unpair** in the app removes the local
pairing. At home the app also asks the Mini to revoke that device. EMS can revoke it from the admin
device list while the phone is away.

## TestFlight

Builds go to TestFlight from GitHub Actions → **TestFlight** → Run workflow. Setup, the
Apple identifiers and the secrets it needs: [docs/ios-testflight.md](../../docs/ios-testflight.md).

## App Store Review

Use **View Demo** on the connection screen (no account or EMS server required). It shows synthetic data across all tabs and updates the home-screen widget with a **DEMO** badge.

## UI tests (Xcode + Simulator)

The `EMSControl` shared scheme runs **UI tests only** — not the SPM unit-test gate. GitHub Actions CI runs `swift test` (EMSControlCore) only; it does **not** run this Simulator walkthrough. Run the UI demo walkthrough locally:

```bash
xcodebuild -project EMSControl.xcodeproj -scheme EMSControl \
  -destination 'platform=iOS Simulator,name=iPhone 16' \
  -only-testing:EMSControlUITests/DemoModeUITests/testDemoModeWalksAllTabs test
```

Pass `-UITestingReset` via `app.launchArguments` in the test (clears saved server state before demo).

### Dashboard cold launch

Run the dashboard tests in Release on a dedicated iOS 27.1+ simulator before sending
a build to TestFlight. The Release simulator app uses the Duo's 1008 KiB main stack.
The default simulator stack hid a crash while SwiftUI built the house and timeline.
Device builds use the system default. The tests clear the simulator's saved server.
The cold launch test starts in landscape twice, once with the shared house card
and once with a custom card order. Both launches must run on a wide simulator.
Rotating a running app can miss this crash.

```bash
xcodebuild -project EMSControl.xcodeproj -scheme EMSControl -configuration Release \
  -destination 'platform=iOS Simulator,name=iPhone 16 Pro Max' -parallel-testing-enabled NO \
  -only-testing:EMSControlUITests/DemoModeUITests/testDuoDashboardColdLaunch \
  -only-testing:EMSControlUITests/DemoModeUITests/testHouseFollowsBatterySteps \
  -only-testing:EMSControlUITests/DemoModeUITests/testOpenDuoHouseAndDayShareOneCard \
  -only-testing:EMSControlUITests/DemoModeUITests/testTabletopKeepsViewsAndControlsAcrossTheFold test
```

### App Store screenshots (#259)

Generates five PNGs (Dashboard, Insights, Car, Activity, Chat) in demo mode on a 6.9" Pro Max
simulator with a clean status bar (9:41, full battery/signal). Output is gitignored under
`ios/EMSControl/build/app-store-screenshots/`.

```bash
make ios-screenshots
# or: ./scripts/ios-screenshots.sh
```

Requires full Xcode (not Command Line Tools only) and no other booted iOS simulator (shared-machine
rule). The script creates a dedicated simulator `EMS App Store 6.9` if needed, clears the
status-bar override and shuts the simulator down when finished. Override the output directory with
`EMS_SCREENSHOT_OUTPUT` if needed.

## Home-screen widget (B-59)

The widget remains LAN-only. It uses the existing LAN widget configuration and does not receive
remote pairing credentials or the signing key.

The `EMSWidget` app-extension target adds a WidgetKit widget (systemSmall + systemMedium) showing
battery SoC, the verdict word (Charging / Self-consumption / Powering the house / Holding) with a LIVE/WATCHING dot, and — on
medium — the status headline and the next planned car-charge window.

- **Shared config:** on a successful connect the app mirrors `{baseURL, token}` into the App Group
  `group.com.jeroenniesen.emscontrol` (`AppGroupConfigStore` in `EMSControlCore`). The widget reads
  it to reach the same server; with no config it shows "Open EMS to connect". The token lives in
  app-group `UserDefaults` rather than the Keychain — a deliberate tradeoff for a LAN-only app (see
  the comment in `WidgetSupport.swift`). Both targets carry the App Group entitlement (`project.yml`).
- **Refresh:** one timeline entry every 20 minutes; a failed fetch (5 s timeout) falls back to the
  last good data shown "as of HH:mm".
- **Live Activity is OUT OF SCOPE for v1.** A car-charge Live Activity would need push-to-start via
  APNs (a push key + server-side ActivityKit push), which this app does not have. When that lands,
  add an `ActivityConfiguration` to `EMSWidgetBundle.swift` and start it from the EMS server.

After adding/removing files under `Sources/EMSWidget`, regenerate the project:

```bash
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer /opt/homebrew/bin/xcodegen generate
```

## Local Validation

Run Swift package tests with the Xcode toolchain:

```bash
cd ios/EMSControl
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer swift test
```

Plain `swift test` may select Command Line Tools on this machine and fail to resolve the expected SDK/toolchain.

Build the app target:

```bash
DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer xcodebuild -project ios/EMSControl/EMSControl.xcodeproj -scheme EMSControl -destination 'platform=iOS Simulator,name=iPhone 17,OS=26.5' build
```
