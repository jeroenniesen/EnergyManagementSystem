# Local recovery for the managed container pilot · phase 76

This is a supervised lab procedure for a trusted, single-user Mac or Linux test host.
Use a fresh [managed container](managed-container.md) enrollment made with this
version of both Supervisor and Core. Never point the pilot at the live controller.
It does not convert an existing native install or enable unattended activation.

## Save a recovery copy

1. Use the same non-root account and local Docker Engine as for enrollment.
   Keep the Supervisor running in one terminal for start and stop requests.
   In another interactive terminal in the trusted checkout run

   ```sh
   python3 -m ems.supervisor container recovery
   ```

2. Open the printed loopback address on that computer. Enter the single-use
   terminal code. The page depends on the local manager files and Docker.
   It can open while Core is unavailable. The terminal must remain open.
   The page expires after 15 minutes or five incorrect codes. Restart the
   recovery command to sign in again.
3. Finish or cancel scheduled updates. Choose **EMS stoppen**, then
   **Vernieuwen** until the status reads **Gestopt**. Recording pauses.
   An empty enrollment must have run once to have anything to export.
4. Choose **Back-up maken** and type the new terminal code within three minutes.
   The source is mounted read-only. A networkless worker takes a consistent
   SQLite copy including committed WAL changes, removes transient state and
   checks integrity. A second worker tests the encrypted archive on an empty
   volume before the file becomes available.
5. Save the per-file recovery key printed in the terminal in a separate
   password manager. The terminal is sensitive. Never record, forward or
   screenshot it. A lost key cannot be recovered. Download the matching
   `.emsbackup` file to separate storage. Another encrypted copy remains
   in `exports` under the enrollment directory. Retention and checking that
   the external copy exists are manual.
6. Verify that external file with **Back-up controleren** and the saved key.
   Go back without changes. Start Core separately when finished. Verify
   a recent healthy status and close the recovery session.

## Restore onto an empty installation

Prepare a trusted compatible pilot on the replacement host. Keep Core stopped.
Start the local recovery page as above. Only open a backup from a trusted source.
Check the file and key, review time, version and counts, then enter the new
local confirmation code and type **HERSTEL**. Cancellation leaves the original
selection intact. The check is repeated on a new named volume. The manager
switches its pointer in one transaction and leaves the new Core stopped. The
previous container and volume remain on disk. Never run both generations.

Use **EMS starten** with the Supervisor running. Verify readiness, sign in with
the account from the backup and review settings before reconnecting anything.
The pilot remains watch-only. Check the original hardware controller has been
retired before any future handover. The page can download a status-only
diagnostic JSON when the engine is unavailable. If the manager directory or
engine is lost, prepare a new installation first.

## Controlled rollback after the switch

Keep the Supervisor running. Request a stop and wait for confirmation. Export
the failed generation first if possible. Use **Vorige EMS-versie controleren**
on the local page. This requires the exact stopped predecessor, its full-1
image, the original volume and a matching installation journal on the same
Docker Engine. A data-only restore does not nominate a rollback target.

The Supervisor rehearses a restore from the predecessor using a temporary
encrypted archive. Check the switch time, version and counts. All subsequent
measurements and changes stay on the retained volume. Credentials and accounts
return to the earlier snapshot subject to the exclusions below. To proceed,
enter the fresh code from the terminal and type **TERUG**. To cancel, choose
**Terug zonder wijzigingen**.

The restored installation gets a fresh volume and remains stopped. Start it
separately, verify readiness and reconnect integrations. The newer release
sequence stays blocked and update trust stays on the host. This is a one-step
recovery. Retained volumes require separate cleanup after verification.

## Scope and limits

- Each archive uses a fresh 32-byte key and AES-GCM. It carries the database,
  including user password hashes, saved settings and history, and the matching
  settings key if present. Treat the key and plaintext volumes as sensitive.
  The fixed pilot config, host credentials, update trust and release sequence
  are outside this archive. There is no automatic cloud or device-key escrow.
- Sessions, push and relay registrations, vehicle grant files, active commands,
  audit history and temporary plans do not transfer. Reconnect devices and
  authorize the car again. Live prices and devices are off on restore.
  Preferences for Tibber Smart Charging and nightly battery charging survive.
- The archive payload limit is 8 GiB. Keep several times the database size
  free on Docker storage and space for the encrypted file on the host. A
  stopped or interrupted trial can leave unused resources. Check ownership
  before manual cleanup. Do not prune volumes automatically.
- Run `python3 scripts/pilot-recovery.py` from a clean lab checkout to test
  synthetic onboarding, export, a second enrollment on the same Docker Engine,
  restart, preference retention and session revocation. This exercise cannot
  establish physical power-loss safety, battery-specific handover or recovery
  on a different physical computer. These remain release gates.
