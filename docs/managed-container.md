# Managed Core container · phase 74.5

For the separate same-version migration of a standard Mac installation, see the [Mac mini handover guide](mac-mini-migratie.md).

The Mac reference setup and future Linux appliance use the same Dockerfile and
host-side Python Supervisor. This pilot creates a **new watch-only installation**.
The [native Mac pilot](supervisor.md) remains available. Leave an existing production
controller and its data alone. For a fresh lab installation, see the [signed update pilot](container-updates.md).

## Run the disposable tests

For an existing Mac mini, follow the [Dutch step-by-step pilot guide](mac-mini-pilot.md) to test installation, updates and recovery together.

From a clean development checkout with the public starter config, Python 3.12+
and a local Linux Docker Engine supporting API 1.45, run these separately.

```sh
python3 scripts/pilot-managed-container.py
python3 scripts/pilot-managed-container.py --local
```

The first has no network. The second requires a free 127.0.0.1:18080, uses the
bridge network and creates a disposable account with a random password inside Core.
Both build a local image, use private, temporary state and remove their own test
resources on normal completion or test failure. They exercise database ownership,
readiness, loss of the Supervisor's socket path, reattachment to the same boot,
restart, stop and retention after removal and recreation. This simulates a lost
connection while Docker keeps running. It does not reboot the host or Docker VM.

## Prepare a persistent pilot on a test host

Use a dedicated non-root login. The manager needs Python 3.12+ and access to
the local engine socket. On macOS use Docker Desktop with
`~/.docker/run/docker.sock`. On Linux the manager chooses the existing
`/run/user/<uid>/docker.sock` first, otherwise `/var/run/docker.sock`. Check
the selected socket and use that same Docker Engine for every step. The manager
stores this path at preparation time and ignores Docker contexts. Keep the
interpreter available throughout the pilot.

Build from a clean development tree. Never build from the live installation.
Use the full local image ID printed by Docker. Verify the build source yourself.
The protocol label and image ID check compatibility and identity, not publisher trust.

```sh
docker build -q -t ems-core-pilot .
image_id=$(docker image inspect --format '{{.Id}}' ems-core-pilot)
python3 -m ems.supervisor container prepare --image "$image_id" --profile local
```

The default profile is `isolated` with mock data and no network. Choose `local`
only to test a dashboard and watch-only data sources. Its web port is published
on host loopback only. As with other bridge services, use a dedicated trusted
Docker host. Other containers on the same network may reach Core directly.
Both profiles disable the remote listener, force dry-run in a read-only config
and start from empty storage. Leave device and supplier connections off during
the initial test.

Preparation leaves Core stopped. It creates a private directory at
`~/Library/Application Support/EMS/Container` on macOS or
`~/.local/share/ems/container` on Linux. It contains the enrollment record,
SQLite journal, manager zipapp and a service definition for review.
It never installs or loads the definition. Keep the journal and the Docker
volume together. Never copy them into a second active installation.

Run the supervisor in one terminal. In a second terminal use the commands below.

```sh
python3 -m ems.supervisor container run
```

```sh
python3 -m ems.supervisor container start
python3 -m ems.supervisor container status
```

Wait for a recent `last_check_unix` and `last_event=healthy`. The start, stop,
restart and retry commands queue a durable request. Status reads the last local
observation, even with Docker offline. A stale timestamp means the displayed
state is unverified. Readiness covers the dashboard, not hardware compatibility.

For the local profile, take the exact container name from status. Run
`docker exec -it <name> /app/.venv/bin/python -m ems.runtime.container_onboard`.
Enter the initial admin name and password interactively. This calls the existing
onboarding endpoint on container loopback. Keep the account secret out of the
shell history and environment. Run `python3 -m ems.supervisor container restart`,
wait for a new epoch and healthy status, then sign in at http://127.0.0.1:18080.
Before enrollment Core listens only on loopback inside the container.

The optional service definition runs the same standalone zipapp with isolated
Python. After foreground validation, stop the foreground manager before scheduling
it. On a test Mac the generated `com.jeroenniesen.ems.container.plist` belongs in
the user's LaunchAgents directory for the next login. On Linux the generated
`ems-container.service` is a systemd user unit. Review interpreter paths, socket
access and the login policy before enabling it. An unattended appliance needs
separate boot qualification, including a working engine and user service at boot.

## Recovery

- Use `python3 -m ems.supervisor container stop` and wait for `stopped` before
  maintenance. A manager exit alone detaches and leaves Core running. Core
  refuses in-app restart after the 45-second supervisor heartbeat expires.
- The manager requests SIGTERM once per boot. After 150 seconds `stop_timeout`
  requires investigation. Repeat the stop request only after checking the cause.
  The manager never sends SIGKILL or deletes volumes.
- `engine_offline` keeps the desired state. The manager checks the same engine,
  container and volume again on reconnection. There is no automatic transition
  to a native process. A running but unhealthy Core is reported as degraded.
- Three short starts exhaust the automatic start budget. Two minutes of continuous
  observed health or a clean shutdown of a ready Core clear it. After fixing the
  cause use `python3 -m ems.supervisor container retry` to explicitly re-arm.
- For `container_missing`, request stop, shut down the manager, verify the original
  data volume and pinned image, then use `python3 -m ems.supervisor container recreate`.
  This creates a stopped replacement. Run the manager and request start again.
  Missing or shared storage, changed identity and an unexpected surviving container
  require operator review. Never initialize replacement storage over a failed pilot.
  An interrupted preparation may leave stopped resources. Inspect them by the
  installation key in the private enrollment record before deciding on recovery.

Only the host manager talks to the privileged Docker socket. Core has no socket,
host bind mounts, Linux capabilities or registry credentials. The local operator
and Docker daemon are trusted. Native data import, hardware discovery, physical power-loss tests and unattended
installation remain outside this pilot.
