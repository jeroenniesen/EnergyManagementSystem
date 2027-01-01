# EMS Supervisor · phase 74

This opt-in pilot separates process ownership from the EMS application. Normal install,
upgrade, relay and iOS releases do not enroll a host. No API accepts commands. The
existing interactive admin restart keeps its controller check, drain fence and normal
shutdown. Automatic upgrades, signed release selection, OS management and encrypted
off-device recovery are separate work.

## One Core, two launch environments

The portable target for Linux appliances and Macs with an available Linux VM is one
OCI Core image built from the same Dockerfile, lockfile and dashboard. Run
`bash scripts/pilot-container.sh` from an unmodified development checkout with Docker
Compose available. The project is disposable, networkless and runs without root, host
mounts or Docker socket. It checks readiness and the owner lock, recreates the container,
verifies volume retention and deletes its own test project. The Dockerfile copies
config.yaml, so only build a clean tree with the public starter config. Never publish
an image built from a production checkout.

Docker owns the test container. It cannot inherit Mac file descriptors across the VM.
A production appliance adapter must bind an immutable image identity to an exclusive
volume, observe readiness, protect against multiple active containers, and provide
an independent recovery path on the host. A Mac VM must demonstrate cold boot,
sleep recovery, LAN discovery, USB access where needed and durable native Linux storage
before migrating a real controller. [Docker Desktop settings](https://docs.docker.com/desktop/settings-and-maintenance/settings/)
describe the Linux VM on macOS and optional startup on sign-in. Test real startup
without a logged-in user separately. Never connect two controllers to the same hardware.
A lock on one database cannot exclude another host or another copy of the database.

For a current Mac mini without a qualified VM, the native adapter runs a staged copy
of Core with its own packages. A standalone standard-library zipapp launches from the
existing base Python executable with isolated mode and site packages disabled. Keep
that interpreter installed. The pilot separates dependencies but shares the same OS
login and interpreter. Its digest detects accidental changes, not malicious local
changes. It is not a trusted package distribution channel.

## Isolated macOS test

Build the dashboard and run `.venv/bin/python scripts/pilot-supervisor-mac.py` from
the repository root. This creates a temporary HOME with fixture plists, a mock database
and loopback-only Core. It executes the staged command twice, forces a build mismatch, verifies fallback and restores the
original plist. It does not invoke launchctl. A real login, logout and power interruption
still require a test Mac before live adoption.

## Explicit, same-version Mac pilot

Use a test installation with the phase 74 code already installed, its dashboard built,
a successfully initialized database and a working standard pair of LaunchAgents.
Verify an independent backup and available space for packages, database and secrets.
Standard locations are config.yaml and ems/data/ems.sqlite. Custom LaunchAgent
environment variables, nonstandard paths, a pending restore, missing keys or source
edits require operator review. Only local config.yaml edits are allowed in git.

1. From the installation root as the logged-in owner, run `.venv/bin/python -m ems.supervisor check`.
   Check validates the original service definitions, database schema and keys, stages a disposable build and
   runs a simulated ASGI boot without the resident database. A check does not arm a change.
2. Run `.venv/bin/python -m ems.supervisor prepare` only on the chosen pilot machine.
   The original service definition is saved. The replacement plist has the same label
   and is scheduled for next login. No running process is signalled. The separate
   read-only watchdog stays on its original schedule and uses the same database.
3. Pick a safe time to log out and back in. Keep the existing installation and virtual
   environment intact. Before any managed live start the Supervisor acquires ownership,
   takes a SQLite online backup including WAL, copies configuration and secrets under
   the private Supervisor directory, checks schema and decryption and probes a mock
   instance. The checkpoint contains secrets and is for local recovery only. Never
   attach it to diagnostics or upload it. System backups such as Time Machine may include both the keys and the database. Protect those backups accordingly.
4. Run `.venv/bin/python -m ems.supervisor status`. The journal reports last recorded
   event, slot, epoch and start budget. Verify /health/ready, the local diagnostics
   panel, current recorder readings and actual controller status independently.
   A startup acknowledgement does not certify control readiness.

## Failure and return

The owner lock is shared across the parent and child until both close it.
The launchd definition allows a child to outlive its parent. On an ordinary stop the
parent forwards SIGTERM and waits up to 150 seconds. A timeout is recorded and
the parent leaves the surviving process in charge. Investigate it locally. A detached
Core refuses in-app restart until the connection can be re-established by a fresh boot. A surviving child keeps
the inherited lock and shows a disconnected Supervisor. The replacement waits.
The journal commits the chosen slot before launch. On a failed checkpoint, trial or
changed build, the original same-version checkout may start only if its code fingerprint,
schema and keys still match. No database is swapped. Check the fallback reason with
the status command. Three consecutive short failed starts stop automatic retries.
A missing database, invalid original or pending first-boot restore blocks admission.
Check the watchdog and original data before proceeding. No background job changes Tibber, charging or battery settings.

For the original launcher use `.venv/bin/python -m ems.supervisor revert`, then log
out and in at a safe time. This only restores the previous plist. Confirm the original
process is active before using legacy scripts. Preserve the private
`~/Library/Application Support/EMS/Supervisor` folder, including its journal and
checkpoint. A new enrollment requires archiving that directory offline. If the original
checkout is unavailable, the installed zipapp also accepts status and revert when
invoked with its original base interpreter and `-I -S`. If that executable has been
removed, use another Python 3.12 installation to run the zipapp with `revert`.
Never replace a live database
with the first-login copy. This pilot does not provide automatic disaster recovery.
