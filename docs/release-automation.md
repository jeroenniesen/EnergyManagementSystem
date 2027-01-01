# Release automation: one action ships everything

One run of **Actions → Release → Run workflow** (on `main`) ships a release end to end:

| Step | Job | What happens | When it fails |
|---|---|---|---|
| 1 | Tag matches pyproject version | Tag = `v` + `pyproject.toml` version; refuses an existing tag or a missing `CHANGELOG.md` section | Nothing happened yet |
| 2 | CI on the release commit | The full `ci.yml` suite on exactly that commit | Nothing is published |
| 2 | Build the macOS/Linux package | Dashboard built, `ems-vX.Y.Z.zip` / `.tar.gz` + `SHA256SUMS` | Nothing is published |
| 3 | Publish GitHub Release | Creates the tag on that commit and the release with the package attached. From here `bootstrap.sh` / `upgrade.sh` install it | — |
| 4 | Roll out the relay | `relay-deploy.yml`: the relay image of the tagged tree becomes `:stable` and the live relay takes it now | The release stays. Verify the recovery result before retrying **Relay deploy** |
| 4 | TestFlight | `testflight.yml`: verify the source, run iOS checks, archive and upload the app | The release stays; re-run **TestFlight** |

Pushing a `vX.Y.Z` tag by hand still works and runs the same jobs. Pre-releases
(`vX.Y.Z-rc.1`) go to TestFlight and get a package, but never touch the live relay. The two
checkboxes on Run workflow switch the relay or TestFlight step off for one run.

For changes that need the new relay before clients update, select **Require a healthy relay
before publishing** with **Roll out the relay** enabled on a stable release. After CI and
packaging succeed, the workflow creates the tag on the checked commit. The same signed
relay rollout and external checks must succeed before the package is published and
TestFlight starts. A failed rollout leaves the previous public release in place. The tag
remains reserved. Resolve the cause and use **Re-run failed jobs** on that run. Do not
start another release or move a tag already deployed to production.

Relay deploy (for a release tag) and TestFlight can also be run on their own from Actions, e.g.
to retry after a failed step. TestFlight accepts main or a published release tag
on main. The release workflow waits for publication before calling TestFlight.
Only a manual release from main may reserve its own verified commit for
relay-first deployment. Both tag reservation steps can resume after an interruption
at the exact same commit with **Re-run failed jobs**. A full rerun rejects
an existing tag. A partial release draft needs manual review before retrying.

## Web UI tests

Every release runs the full Chromium suite on the release commit, next to CI. A release with a
failing browser test is not published. Pull requests and pushes to main do not run it; they build
the web interface, run its unit tests (Vitest) and check the bundle size.

To run it on any branch, go to **Actions → Web UI (Playwright) → Run workflow**, select a branch
and start the run. For a release tag, use `gh workflow run web-ui.yml --ref <tag>`. The job builds
the selected revision and uses mock data and isolated databases.

## The package (zip / tar.gz)

Built by `scripts/package-release.sh`: the committed tree minus `ios/`, `relay/` and `.github/`,
plus the prebuilt dashboard in `ems/web/static/dist/`. The dashboard carries a fingerprint of its
sources (`scripts/frontend-hash.sh` → `dist/.prebuilt`); `install.sh` skips Node and the npm build
only while the sources still match it, so any later upgrade that changes the frontend rebuilds.
Same package for macOS and Linux: the code is Python and the dashboard is static files; `uv`
fetches Python 3.12 on the machine.

## How the relay rollout stays safe

**Production only moves with a release.** Every merge to `main` that touches `relay/` still
builds, scans, signs (keyless cosign) and tests the published image on amd64 and arm64
(`relay-image.yml`), as `:sha-<commit>`, but no longer moves `:stable`. The weekly rebuild
pins the **latest published stable release** for both test and build, then
rechecks that choice before promotion. It shares the `relay-production`
concurrency group with explicit relay rollouts. A higher stable version tag
blocks promotion of a rebuild even when publication of that tag is still pending.
Inspect failed release runs and resolve the outstanding reservation first. The VM's nightly timer
still runs, but only ever finds a released image. A relay hotfix is a PATCH release.

`relay-deploy.yml` (called by the release, or by hand with a release tag; empty = latest release):

1. **Preflight:** the newest commit in the release that touched the relay must have a successful
   `relay-image.yml` run on `main`, so its image was built, scanned, signed and tested.
2. **Promote** after Azure login and verification of both the candidate and the
   current `:stable` digest with the host's signer identity. A first installation
   must have an independently verified, signed baseline in the registry before
   using this rollout. Stop if that baseline is missing or cannot be verified.
3. **Rollout:** `az vm run-command` → `systemctl start ems-relay-update`, the VM's own updater:
   it verifies the signature again, pulls by digest, restarts and needs three healthy checks in a
   row within 5 minutes. Otherwise it **rolls back** to the previous image and marks the digest
   bad (it is not retried). A rollback, or a VM that does not run the promoted digest afterwards,
   fails the job. Then fix main and release a patch.
4. **External check** from GitHub's network: `/health`, certificate valid ≥ 14 days, tunnel
   endpoint answers `401` (same as `relay-uptime.yml`). The uptime host is required.
5. On rollout or external check failure the workflow attempts to restore the
   previous signed digest if it still owns the change, then checks the VM's
   service, container health and digest. An independent move, disconnected
   host, cancelled job or runner loss requires manual verification. The job
   stays failed after a successful recovery.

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

## GitHub hardening

Applied on 2026-12-11 at the owner's request (items 1-6; 7 waits for a second maintainer). To
change them: Settings → Rules → Rulesets, Settings → Actions → General, Settings → Code security.

1. **Ruleset on `main`:** require a pull request, require the status checks *Backend (ruff +
   pytest)*, *Relay (ruff + pytest)* and *Frontend (build + bundle-size)*, block force pushes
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
6. **Actions pinned by SHA** in every workflow (tag in the comment); `.github/dependabot.yml`
   keeps the pins current with one grouped PR a week.
7. **CODEOWNERS** for `.github/`, `relay/infra/` and `relay/deploy/`, once there is a second
   maintainer.
