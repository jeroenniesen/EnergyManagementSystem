# Push notifications to the EMS iOS app (APNs, #483)

EMS sends alerts straight from the Mini to Apple's push service. They reach the iPhone at home
and away, and need no remote access to the Mini. The external watchdog uses the same channel, so
"EMS is down" also arrives as a push.

## What gets pushed
Only the keys in `ems/notify.py` `PUSH_KEYS`: battery / P1 down and back up, battery not
following, store unhealthy, backup failed, plug in the car, a blocked planned charge, a cheap
window. Everything else stays in-app. The watchdog adds EMS down / back up / restart loop.
EMS sends at most `notify.apns_max_per_day` pushes a day (default 12).

## One-time setup

1. **Apple Developer portal** (Certificates, Identifiers & Profiles):
   - Enable **Push Notifications** on the app IDs `com.jeroenniesen.emscontrol` and
     `com.jeroenniesen.emscontrol.dev`.
   - Create a **Key** with *Apple Push Notifications service (APNs)*, for Sandbox & Production.
   - Download the `.p8` once. Store a backup in your password manager.
2. **Put the key on the Mini**, next to the database:
   ```sh
   install -d -m 700 "$REPO/ems/data/secrets"
   install -m 600 AuthKey_<KEYID>.p8 "$REPO/ems/data/secrets/apns_key.p8"
   openssl pkey -in "$REPO/ems/data/secrets/apns_key.p8" -noout && echo ok
   ```
   `ems/data/` is gitignored. The export package and backups only carry the database and a
   redacted log tail, never this file. Never paste the key's contents anywhere.
3. **Settings → Notifications:** fill in the *APNs Key ID* and the *Apple Team ID*. Leave
   *APNs key file* blank to use the default path. No restart is needed.
4. **In the app:** turn notifications on. The app registers its device token
   (`POST /api/push/devices`). Then send a test push (`POST /api/push/test`).

## Sandbox vs. production
- A build run from Xcode gets a **sandbox** token. TestFlight and App Store builds get a
  **production** token.
- The app sends `env` with its token, and EMS posts to the matching Apple host.
- A token used against the wrong host is answered `BadDeviceToken`, and EMS then drops it. The
  app re-registers on its next start.

## Limits
If the Mini itself is off or offline, nothing on it can push: neither EMS nor the watchdog. The
app's "can't reach EMS" banner shows when you open it. An off-site heartbeat (e.g.
healthchecks.io) would close that gap and is not part of this feature.
