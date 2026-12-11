# Release automation: one action ships everything

One run of **Actions → Release → Run workflow** (on `main`) ships a release end to end:

| Step | Job | What happens | When it fails |
|---|---|---|---|
| 1 | Tag matches pyproject version | Tag = `v` + `pyproject.toml` version; refuses an existing tag or a missing `CHANGELOG.md` section | Nothing happened yet |
| 2 | CI on the release commit | The full `ci.yml` suite on exactly that commit | Nothing is published |
| 2 | Build the macOS/Linux package | Dashboard built, `ems-vX.Y.Z.zip` / `.tar.gz` + `SHA256SUMS` | Nothing is published |
| 3 | Publish GitHub Release | Creates the tag on that commit and the release with the package attached. From here `bootstrap.sh` / `upgrade.sh` install it | — |
| 4 | Roll out the relay | `relay-deploy.yml`: the live relay takes the verified `:stable` image now, not at 03:00 | The release stays; the VM rolled back itself; re-run **Relay deploy** |
| 4 | TestFlight | `testflight.yml`: archive + upload the iOS app | The release stays; re-run **TestFlight** |

Pushing a `vX.Y.Z` tag by hand still works and runs the same jobs. Pre-releases
(`vX.Y.Z-rc.1`) go to TestFlight and get a package, but never touch the live relay. The two
checkboxes on Run workflow switch the relay or TestFlight step off for one run.

Relay deploy and TestFlight can also be run on their own from Actions, e.g. a relay fix between
EMS releases.

## The package (zip / tar.gz)

Built by `scripts/package-release.sh`: the committed tree minus `ios/`, `relay/` and `.github/`,
plus the prebuilt dashboard in `ems/web/static/dist/`. The dashboard carries a fingerprint of its
sources (`scripts/frontend-hash.sh` → `dist/.prebuilt`); `install.sh` skips Node and the npm build
only while the sources still match it, so any later upgrade that changes the frontend rebuilds.
Same package for macOS and Linux: the code is Python and the dashboard is static files; `uv`
fetches Python 3.12 on the machine.

## How the relay rollout stays safe

The relay image pipeline is unchanged: every merge to `main` that touches `relay/` builds, scans,
signs (keyless cosign), tests the published image on amd64 and arm64, and only then moves
`:stable` (`relay-image.yml`). The nightly timer on the VM still runs too. `relay-deploy.yml` only
makes the VM take `:stable` **now**:

1. **Preflight:** the newest `relay-image.yml` run on `main` must be finished and green, so
   `:stable` is not about to move and the last build did not fail. `:stable` must resolve at GHCR.
2. **Rollout:** `az vm run-command` → `systemctl start ems-relay-update` — the VM's own updater:
   cosign verifies the digest was signed by `relay-image.yml@main`, pulls by digest, restarts and
   needs three healthy checks in a row within 5 minutes. Otherwise it **rolls back** to the
   previous image and marks the digest bad. A rollback or a VM that does not run the `:stable`
   digest afterwards fails the job.
3. **External check** from GitHub's network: `/health`, certificate valid ≥ 14 days, tunnel
   endpoint answers `401` (same as `relay-uptime.yml`).

**Infrastructure is not deployed by any workflow.** `relay/infra/deploy.sh what-if` / `deploy`
stays a manual operator step: the deployment stack deletes resources that disappear from
`main.bicep`, and its `denyDelete` lock exempts only the operator. Changes to `relay/deploy/`
(units, `install.sh`) also still go through `relay/infra/deploy.sh install`.

## Azure access without stored credentials (OIDC)

The rollout job logs in with a short-lived GitHub OIDC token exchanged at Entra ID (`az login
--federated-token`, no third-party action). Entra trusts only tokens whose subject is
`repo:jeroenniesen/EnergyManagementSystem:environment:relay-production`: a job outside that
environment, a fork or a pull request gets nothing. The identity has one custom role on the relay
resource group: read VMs and run commands. No secret exists to leak or rotate.

## Owner setup (once)

1. **Azure app + federated credential + role:** with `az login` as the subscription owner:

   ```sh
   relay/infra/github-oidc.sh          # shows the plan
   relay/infra/github-oidc.sh apply    # creates it, prints three values
   ```

2. **Environment `relay-production`** (GitHub → Settings → Environments → New environment):
   - Deployment branches and tags: **Selected** → `main` and tags `v*`.
   - Variables: `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` (from step 1).
   - Optional: Required reviewers = yourself, if you want a second click before the relay moves.
3. **Environment `testflight`:** deployment branches `main` and tags `v*`. Move the three
   `ASC_*` secrets from repository secrets into this environment, then delete the repository
   copies. (Until you do, the repository secrets keep working.)
4. **Repository variable** `RELAY_UPTIME_HOST` (already used by the uptime check) is also used for
   the external check after a rollout.

Running a workflow that names an environment creates it automatically without protection, so
create both environments first.

## GitHub hardening (proposals, not applied)

These change repository settings, so they are only proposed here. In order of value:

1. **Ruleset on `main`:** require a pull request, require the status checks *Backend (ruff +
   pytest)*, *Relay (ruff + pytest)* and *Frontend (build + bundle-size + e2e)*, block force pushes
   and deletion. Keep yourself as bypass actor for emergencies only. (iOS checks are path-filtered,
   so they cannot be required without a skip-job.)
2. **Ruleset on tags `v*`:** block deletion and updates, so a published release cannot be moved.
   The release workflow creates tags with the Actions token; if you also restrict *creation*, add
   GitHub Actions as bypass.
3. **Environments** as above: production secrets and the Azure trust only for `main`/`v*`.
4. **Actions settings:** default `GITHUB_TOKEN` permission *read*; do not allow Actions to create
   or approve pull requests; require approval for workflows from first-time and outside
   contributors (public repo).
5. **Security:** Dependabot alerts + security updates, Dependabot version updates for
   `github-actions`, secret scanning with push protection (free on public repos), private
   vulnerability reporting.
6. **Pin actions by SHA** in `ci.yml`, `ios.yml`, `release.yml` and `testflight.yml`, as
   `relay-image.yml` already does; Dependabot then keeps the pins current.
7. **CODEOWNERS** for `.github/`, `relay/infra/` and `relay/deploy/`, once there is a second
   maintainer.
