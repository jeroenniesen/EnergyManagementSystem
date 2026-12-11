# Releasing

Users install and upgrade to **tagged releases**, never to whatever is on `main`.
`scripts/bootstrap.sh` (first install) and `scripts/upgrade.sh` (every upgrade) pick the newest
published release; `main` is the development branch.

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

The relay (`relay/`) is a hosted service with its own continuous deployment
(`.github/workflows/relay-image.yml`) and its own version in `relay/pyproject.toml`; it is not part
of an EMS release. The EMS releases must keep working against the relay that is live.

## Cutting a release

1. On a branch, bump `version` in `pyproject.toml` and run `uv lock` so `uv.lock` matches.
2. Move the `Unreleased` notes in `CHANGELOG.md` under a new `## [x.y.z] - YYYY-MM-DD` heading.
3. Open a PR, let CI pass, merge it.
4. GitHub → Actions → **Release** → Run workflow (branch `main`), and type the version, e.g.
   `0.2.0`. Pushing the tag yourself works too:

   ```bash
   git fetch origin main
   git tag -a v0.2.0 origin/main -m "v0.2.0"
   git push origin v0.2.0
   ```

5. `.github/workflows/release.yml` checks the version against `pyproject.toml` and
   `CHANGELOG.md`, runs the full CI suite on that commit, and only then publishes the GitHub
   Release (creating the tag when you started it by hand) with that version's changelog section
   as its notes. From that moment `bootstrap.sh` and `upgrade.sh` install it.
6. For a stable version (no `-suffix`) the same workflow then deploys the rest, each in its own job:
   - **Relay:** the image that main already built, signed, scanned and integration-tested for the
     newest relay commit in the tagged tree (`ghcr.io/jeroenniesen/ems-relay:sha-<commit>`) is
     verified again and tagged `:stable`. Then the job signs in to Azure (GitHub OIDC, no stored
     secret) and starts the relay host's own updater via `az vm run-command`. The updater checks
     the signature, needs three healthy checks and rolls back by itself; the job fails if the VM
     does not end up on that digest. Main merges no longer reach production on their own.
   - **iOS:** `testflight.yml` uploads a new build to TestFlight (build number `yyDDDHHMM`).

If CI fails, nothing is published. Fix forward on `main` and run it again. (A tag you pushed
yourself and that was never published can be deleted, `git push --delete origin v0.2.0`, and
pushed again.)

## What users get

| Command | Installs |
|---------|----------|
| `curl -fsSL …/scripts/bootstrap.sh \| bash` | the latest release |
| `./scripts/upgrade.sh` / `make upgrade` | the latest release |
| `./scripts/upgrade.sh --ref v0.1.0` | that release (also a pre-release) |
| `./scripts/upgrade.sh --branch main` | the tip of `main` (development) |
| `EMS_REF=v0.1.0` or `EMS_REF=main` | the same, for the `curl \| bash` one-liners |

A release checkout is a detached HEAD on the tag; `git describe --tags` shows the installed
version. An install that already runs code newer than the latest release (because it followed
`main`) is never moved backwards: `upgrade.sh` keeps its code and only rebuilds until a newer
release exists. If no release has been published yet, both scripts fall back to `main`.

## One-time setup for the deploys

- **Azure** (relay): run `relay/infra/deploy.sh deploy` once. It adds the identity
  `jn-weu-emsrelay-01-github-deploy`, trusted only for jobs in this repository's
  `relay-production` environment, with Virtual Machine Contributor on the relay VM alone.
  `relay/infra/deploy.sh github-vars` prints the three values to set as repository **variables**:
  `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`.
- **GitHub environment** `relay-production`: created by the first release. Add yourself as a
  required reviewer there if production should wait for a click.
- **iOS**: the TestFlight secrets from `docs/ios-testflight.md` (already set).

Without these the release itself is still published; only the deploy job that misses its setup
fails, and you can re-run it from the Actions tab once it is fixed.

## Between releases

- The relay host still runs `ems-relay-update` nightly, which only acts when `:stable` moved.
- `relay-image.yml` rebuilds the latest release weekly (and on a manual run) for base-image
  security fixes, and promotes that rebuild; the host picks it up that night.
- A hotfix is a PATCH release (`v0.1.1`), not a push to main.
