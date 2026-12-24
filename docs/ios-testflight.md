# iOS app → TestFlight

One click in GitHub Actions sends a new EMSControl build to TestFlight (#255).
Workflow: [`.github/workflows/testflight.yml`](../.github/workflows/testflight.yml).

## What the workflow does

1. Runs on the `xcode-27` runner image and selects exactly the Xcode in `XCODE_VERSION`
   (top of `testflight.yml`, kept equal in `ios.yml`); it fails if that Xcode is missing or the
   Swift compiler is older than 6.4.1. It is pinned rather than "newest on the runner" because
   App Store Connect refused uploads from a freshly released Xcode for about a day (27.2, Oct
   2026). Bump it on purpose, after Apple lists the new Xcode as accepted. The iPhone Duo layout
   (`DuoViewport.swift`) is compiled only with Swift 6.4.1+; v0.3.0 was built with Xcode 26.6 and
   showed on the Duo as a letterboxed iPhone app. App Store Connect needs at least the iOS 26 SDK
   (since 28 April 2026) and the iOS 27 SDK from April 2027.
2. Starts the Release app on a temporary wide simulator using the Duo stack limit.
   The dashboard must open in both the shared and custom layouts. A failure or skip
   stops the upload before signing. See [Dashboard cold launch](../ios/EMSControl/README.md#dashboard-cold-launch).
3. `xcodebuild archive` of the committed `ios/EMSControl/EMSControl.xcodeproj` (scheme
   `EMSControl`, configuration `Release`). The build number is the UTC time as `yyDDDHHMM`
   (e.g. `263452130`) unless you type another one, so it only goes up whether the TestFlight or
   the Release workflow uploads; it applies to the app and both extensions.
4. `xcodebuild -exportArchive` with `method = app-store-connect` and `destination = upload`,
   which uploads straight to App Store Connect. No fastlane, no altool.

Signing is Xcode's automatic provisioning with an App Store Connect API key
(`-allowProvisioningUpdates`). No certificates or provisioning profiles live in the repo or
in secrets: Xcode creates and uses cloud-managed ones.

Because the runner's keychain is empty, every archive makes Xcode create a fresh
"Apple Development" certificate ("Created via API" in the portal). Apple allows only a few,
so the workflow notes the existing development certificates before the archive
(`scripts/asc_dev_certs.py snapshot`) and revokes only the ones that run created at the end
(`revoke-new`). Your own certificates and the Distribution certificate are never touched.

The committed `.xcodeproj` is what gets built. After changing `project.yml`, run
`xcodegen` locally and commit the regenerated project, as before.

## One-time setup in Apple's portals (owner)

Team `C32G3GV975`.

| What | Value |
| --- | --- |
| App Group | `group.com.jeroenniesen.emscontrol` |
| App ID (app) | `com.jeroenniesen.emscontrol`: App Groups + Push Notifications |
| App ID (widget) | `com.jeroenniesen.emscontrol.widget`: App Groups |
| App ID (notification service) | `com.jeroenniesen.emscontrol.notificationservice`: App Groups |
| App record | App Store Connect → Apps → New App, bundle id `com.jeroenniesen.emscontrol` |

Debug builds use the `.dev` ids and are not uploaded.

## Repository secrets

Create a **Team key** in App Store Connect → Users and Access → Integrations → App Store
Connect API, with role **Admin** (cloud-managed distribution signing needs it). The `.p8` can
be downloaded only once.

| Secret | Value |
| --- | --- |
| `ASC_KEY_ID` | The key's Key ID (10 characters) |
| `ASC_ISSUER_ID` | The Issuer ID shown above the keys list (a UUID) |
| `ASC_KEY_P8` | The full text of `AuthKey_<KeyID>.p8`, including the `BEGIN`/`END` lines |

Add them under GitHub → Settings → Environments → `testflight` → Environment secrets (or, as
before, as repository secrets under Settings → Secrets and variables → Actions).

## Making a build

Every release uploads a build automatically ([release-automation.md](release-automation.md)).
For a build in between: GitHub → Actions → **TestFlight** → Run workflow. Optionally type a build number (must be
higher than the last uploaded one for that version) or a version such as `1.1`.

After upload, Apple processes the build in roughly 5 to 30 minutes. Then, in App Store
Connect → TestFlight:

- The first time: create an internal group and add testers (they need to be users of your
  App Store Connect team). Internal testing needs no beta review.
- Export compliance is answered by `ITSAppUsesNonExemptEncryption = NO` in Info.plist, so no
  manual question appears.
- External testers need a beta review, beta app description, feedback e-mail and privacy
  policy URL (`docs/privacy-policy.md`). Out of scope for the first family rollout.

## Push notifications

TestFlight builds use APNs **production** (`APS_ENVIRONMENT = production` in Release). The relay
needs an APNs auth key to send them; see `relay/infra/README.md` → "Importing the APNs key".

## Troubleshooting

- *Invalid authentication key credential (invalidPEMDocument)*: the pasted `.p8` lost its line
  breaks. The workflow now rebuilds the PEM itself; it also accepts `base64 -i AuthKey_….p8`. If it
  still fails, the secret is not the whole `.p8` file: paste it again.
- *No profiles for … were found* / *requires a provisioning profile*: the App ID or a capability
  is missing in the portal, or the API key is not Admin.
- *The bundle version must be higher than the previously uploaded version*: rerun with a higher
  build number.
- *SDK version issue (90725)*: the runner selected an Xcode older than 26.
