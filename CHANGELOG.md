# Changelog

All notable changes for users of the EMS. Versions follow [Semantic Versioning](https://semver.org);
see [docs/releasing.md](docs/releasing.md) for how releases are cut.

## [Unreleased]

## [0.1.0] - 2026-12-11

First tagged release. Installs and upgrades now follow releases instead of `main`.

- Battery mode switching for an Indevolt SolidFlex 2000 (Gen-2) from a solar forecast and Tibber
  prices: summer overnight self-consumption and winter price arbitrage, behind dry-run by default.
- Web dashboard (Dutch and English) with plan, outcomes, scores, insights and settings.
- HomeWizard P1 and kWh meters; Solcast or Forecast.Solar forecasts.
- Remote access through the hosted relay, and an iPhone app you connect by scanning a QR code.
- Go live from the app: Settings → Overview shows a server-side checklist (live meters, battery and
  Tibber, safe data, at least 24 h watched) and only an admin can switch Watch only off. A go-live
  that did not pass the checklist is reverted to watch-only at boot. `config.yaml` is now only an
  optional host lock; installs with explicit `dev.mode: live` + `control.dry_run: false` keep
  running live.
- API tokens are encrypted at rest (AES-256-GCM), including in backups. The key lives in
  `ems/data/secrets/settings.key` (or `EMS_SECRET_KEY`): back it up separately from the database.
  If the key is lost, tokens read as unset and the web API stays locked.
- Guided setup finishes the whole first run (location on a map, forecast, devices, EV meter) and
  can find HomeWizard and Indevolt devices on the local network.
- The installer refuses to run as root and the Linux upgrade no longer fails without a systemd user
  bus.
- `scripts/bootstrap.sh` and `scripts/upgrade.sh` install the newest tagged release; pin one with
  `--ref vX.Y.Z` / `EMS_REF`, or follow development with `--branch main`.
- Web: remote access and connecting the iPhone app have their own Settings menu item, **Remote
  access** (`#manage/settings/remote`), visible to every signed-in user, with the steps and a link
  to the relay. It replaces the card at the bottom of Access & security and the pairing QR in
  Profile. The live-writing checklist moved to a new **Overview** item at the top of Settings, and
  the Settings menu is now in Dutch too.
- Relay portal: the admin pages are split into Overview, Requests, Accounts, Homes, Invites, Log
  and Your login, with a count of waiting sign-ups, search, a second click for destructive actions,
  a real "Reject" for sign-ups and tables that fit a phone. The household page shows the steps to a
  connected home, a code field that one tap selects, "never connected yet", and the password form
  on its own page.
- iOS: the first screen leads with **Scan QR code** and says where the code is in EMS; the address,
  username/password and access-token fields fold under "Other ways to connect" (open by itself for
  a saved server, an expired session or an error). The screen and its messages are in Dutch too.
  CI now also compiles the app target.
- Releases: one **Release** run in GitHub Actions now tags, tests and publishes the release, attaches
  a ready-to-install package for macOS and Linux (`ems-vX.Y.Z.zip` / `.tar.gz` with the dashboard
  prebuilt, so Node is not needed), rolls the hosted relay out and uploads a TestFlight build
  ([docs/release-automation.md](docs/release-automation.md)). `install.sh` skips the dashboard
  build when the prebuilt one matches its sources.
- Relay: production only changes with a release. A merge to main still builds and tests the relay
  image but no longer moves `:stable`; the release promotes the image of the tagged tree, and the
  weekly rebuild rebuilds the latest release.
- iOS: a one-click GitHub Actions workflow uploads the app to TestFlight
  ([docs/ios-testflight.md](docs/ios-testflight.md)).
