# Releasing

Users install and upgrade to **tagged releases**, never to whatever is on `main`.
`scripts/bootstrap.sh` (first install) and `scripts/upgrade.sh` (every upgrade) pick the newest
published release; `main` is the development branch.

## Release cadence

Group related phases into one release. Review and merge each pull request when its checks
pass. Once the group is ready, run the release workflow once for the combined changes.
The full Playwright suite must pass on that release commit before publication.

## Design review for user-facing changes

Use the [two perspectives](ontwerpreview.md) at design time and check the built product
again before merging. For a bundled release, walk through the affected journeys across
features. Record what changed, what was retested and which assumptions still need users
or real devices. Include the results in the release review.

## Version scheme

[Semantic Versioning](https://semver.org): tags `vMAJOR.MINOR.PATCH`, e.g. `v0.1.0`.

| Bump | When |
|------|------|
| **PATCH** `v0.1.1` | Bug fixes only. No config, settings-store or database changes a user has to notice. |
| **MINOR** `v0.2.0` | New features, new settings, new supported hardware, additive DB migrations. |
| **MAJOR** `v1.0.0` | A change that needs the user to act: a removed setting, a config.yaml key that must be edited by hand, an upgrade that cannot be rolled back. |

While the version is `0.x`, the API and settings may still change between minor releases; `v1.0.0`
marks the point where a general user can install it without help (see the release-readiness gaps).

Pre-releases use a suffix: `v0.2.0-rc.1`. They are published as GitHub pre-releases, which the
installer and upgrader **skip** by default; testers install one with `--ref v0.2.0-rc.1`.

The single source of the version is `version` in `pyproject.toml`. The tag must equal
`v` + that version, and `CHANGELOG.md` must have a `## [x.y.z]` section for it; the release
workflow refuses to publish otherwise.

The relay (`relay/`) is a hosted service with its own version in `relay/pyproject.toml`. Its
production image only changes with a release: the release promotes the relay image of the tagged
tree and installs it on the relay host at once, and uploads a TestFlight build of the iOS app; see
[release-automation.md](release-automation.md). A relay hotfix is therefore a PATCH release, not
just a merge to main. The EMS releases must keep working
against the relay that is live.

## Cutting a release

1. On a branch, bump `version` in `pyproject.toml` and run `uv lock` so `uv.lock` matches.
2. Move the `Unreleased` notes in `CHANGELOG.md` under a new `## [x.y.z] - YYYY-MM-DD` heading.
3. Open a PR, let CI pass, merge it.
4. GitHub → Actions → **Release** → Run workflow on `main`. It tags `v<version>` on that commit
   itself and does everything below, plus the relay rollout and TestFlight
   ([release-automation.md](release-automation.md)). Or tag by hand, as before:

   ```bash
   git fetch origin main
   git tag -a v0.1.0 origin/main -m "v0.1.0"
   git push origin v0.1.0
   ```

5. `.github/workflows/release.yml` checks the tag against `pyproject.toml` and `CHANGELOG.md`,
   runs the full CI suite on the tagged commit, and only then publishes the GitHub Release with
   that version's changelog section as its notes and the macOS/Linux package
   (`ems-vX.Y.Z.zip` / `.tar.gz`, `SHA256SUMS`) attached. From that moment `bootstrap.sh` and
   `upgrade.sh` install it.

If CI fails on the tag, nothing is published. Retry transient failures through
**Re-run failed jobs**. A tag reservation can be reused only for the same commit.
Inspect any incomplete draft and its assets before retrying. Never move an
existing tag. For code changes fix forward on main and use a new version.

## What users get

| Command | Installs |
|---------|----------|
| `curl -fsSL …/scripts/bootstrap.sh \| bash` | the latest release |
| `./scripts/upgrade.sh` / `make upgrade` | the latest release |
| `./scripts/upgrade.sh --ref v0.1.0` | that release (also a pre-release) |
| `./scripts/upgrade.sh --branch main` | the tip of `main` (development) |
| `./scripts/upgrade.sh --channel quiet` | the newest release that has been out for 7 days (remembered) |
| `EMS_REF=v0.1.0` or `EMS_REF=main` | the same, for the `curl \| bash` one-liners |

New installs start on the **quiet** channel (`ems/data/update-channel`); installs from before the
channels existed have no such file and stay on **direct**. `--ref` and `--branch` ignore the channel,
so an urgent fix can always be installed at once with `--ref vX.Y.Z`.

Installs without git download `ems-vX.Y.Z.tar.gz` and check it against the release's `SHA256SUMS`.
That catches a broken or swapped file, not a compromised GitHub account.

A release checkout is a detached HEAD on the tag; `git describe --tags` shows the installed
version. An install that already runs code newer than the latest release (because it followed
`main`) is never moved backwards: `upgrade.sh` keeps its code and only rebuilds until a newer
release exists. Automatic selection requires published release metadata. If that check fails,
the installation stops before switching. A quiet channel without an eligible
release leaves the current installation in place. Git checkouts also verify that
the tag belongs to the history of `origin/main`. Use `--branch main` explicitly
for development.
