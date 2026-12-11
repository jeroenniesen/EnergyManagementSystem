# Changelog

All notable changes for users of the EMS. Versions follow [Semantic Versioning](https://semver.org);
see [docs/releasing.md](docs/releasing.md) for how releases are cut.

## [Unreleased]

- iOS: a one-click GitHub Actions workflow uploads the app to TestFlight
  ([docs/ios-testflight.md](docs/ios-testflight.md)).

## [0.1.0] - 2026-12-11

First tagged release. Installs and upgrades now follow releases instead of `main`.

- Battery mode switching for an Indevolt SolidFlex 2000 (Gen-2) from a solar forecast and Tibber
  prices: summer overnight self-consumption and winter price arbitrage, behind dry-run by default.
- Web dashboard (Dutch and English) with plan, outcomes, scores, insights and settings.
- HomeWizard P1 and kWh meters; Solcast or Forecast.Solar forecasts.
- Remote access through the hosted relay, and pairing an iPhone from your Profile.
- `scripts/bootstrap.sh` and `scripts/upgrade.sh` install the newest tagged release; pin one with
  `--ref vX.Y.Z` / `EMS_REF`, or follow development with `--branch main`.
