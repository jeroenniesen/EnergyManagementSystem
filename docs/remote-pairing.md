# Pairing the iOS app with a Mini, and reaching it from anywhere (#503)

The contract between the iOS app and EMS for remote access through the EMS relay. It implements
the ADR [`2026-12-08-ems-relay`](adr/2026-12-08-ems-relay.md) ("Pinning", "Pairing authenticity",
"Remote session policy"). Push encryption (#502) is not part of this document yet.

## Overview

1. Any user, signed in with their own password on the LAN, opens **Settings → Remote access**
   (`#manage/settings/remote`; it used to be Manage → Profile and the bottom of Access & security)
   and clicks **Pair a phone**. EMS shows a QR code that is valid for 10 minutes. The code is minted for the
   signed-in user, so the phone belongs to whoever showed the QR: everyone pairs their own phone
   under their own login.
2. The app scans it (in-app scanner, or the camera opening the `emscontrol://` link), creates a
   P-256 key in the Secure Enclave and claims a **device token** from the Mini **over the LAN**.
3. From then on the app reaches the Mini **at home directly** and **away through the relay**, and
   switches by itself. Away, it trusts only the Mini's pinned TLS keys.

### Full management in the iPhone app

1. Pair the phone to its administrator account on the home network. An existing pairing works.
2. Sign in with an administrator password in the local web interface. Open **Settings →
   Remote access → Phones**, check the phone name and account, turn on **Full management
   in the app** and confirm. Do this separately for every administrator phone.
3. Refresh the dashboard on the iPhone or Duo. The same native screens are available at
   home and through the relay. These include installation limits, home layout, device pairing,
   plug controls, battery settings, trips, export, chat and notifications. Normal confirmation,
   device permission, revision and battery readiness checks still apply. Physical steps such
   as pressing the button on a HomeWizard socket still require someone at home.
4. Turn off the same permission to block subsequent management requests. A previously enabled
   battery permission remains independent. Removing the phone invalidates its pairing.
   Disabling the owner or removing their administrator role revokes both permissions.
   A separate local password login has its own rights. After pairing again, approve the new phone.

The app offers reserve hold, must-charge and return to automatic on both routes.
The web-only raw override intents stay unavailable to phones.
Changing battery control requires a separate confirmation in the app. Signed requests
carry `_confirm_control: true` in the same body as the change. The host lock, readiness
checks and restart requirements remain in effect. Approving a phone does not start control.

The server checks the current administrator role, device, signature, nonce and expiry for
each request. Settings writes cover the keys used by the app. Electrical limits include the
original values in the signed JSON field `_expected_limits`. A stale change returns 409.
No updates are needed to the relay service. Update both EMS and the iPhone app.

## 1. The pairing link (QR code)

```
emscontrol://pair?v=1&c=<code>&lan=<lan>&r=<remote>&p=<pin>&b=<backup pin>
```

| Field | Meaning |
|---|---|
| `v` | Format version, `1`. Reject anything else ("update the app"). |
| `c` | One-time pairing code: 26 characters `[A-Z2-9]` (≥ 128 bits), single use, 10 minutes. A new code replaces the user's previous unused one. |
| `lan` | The EMS address the admin's browser used, e.g. `http://192.168.1.20:8080` (URL-encoded). `http` is allowed here: the LAN is a trusted boundary (SPEC §12). |
| `r` | The Mini's remote base URL, e.g. `https://ahue8c4zzaaj.home.smart-energy-manager.com` (URL-encoded). Always `https`, never a port. |
| `p`, `b` | The primary and backup **SPKI pins**: standard base64 (with padding) of SHA-256 over the DER SubjectPublicKeyInfo of the Mini's TLS key (URL-encoded). The same values as `pins.primary`/`pins.backup` in `GET /api/remote`. |

The app validates every field before use and shows "this is not an EMS pairing code" otherwise.

## 2. Claim a device token (LAN only)

`POST {lan}/api/remote/devices` — no `Authorization` header: the pairing code is the credential.
Never reachable on the remote listener (404 there).

Request:

```json
{"code": "ABCD…", "name": "iPhone 16", "public_key": "<base64 of the 65-byte X9.63 uncompressed P-256 point>"}
```

- `name`: 1–64 printable characters, shown in the device list.
- `public_key`: what `SecKeyCopyExternalRepresentation` returns for the Secure Enclave public key.

Response `201`:

```json
{
  "device_id": "d_7f3a…",
  "token": "<opaque, ≥ 32 bytes, url-safe>",
  "remote_url": "https://ahue8c4zzaaj.home.smart-energy-manager.com",
  "relay_url": "https://relay.smart-energy-manager.com",
  "pins": {"primary": "…", "backup": "…"},
  "expires_at": "2027-03-10T19:40:00+00:00",
  "idle_days": 14
}
```

The app stores the token, the device id, both URLs and both pins in the Keychain
(`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`), and **checks that `remote_url` and the pins
equal the ones from the QR code** (refuse otherwise).

Errors (`{"detail": <code>}`): `400 invalid_request`, `403 invalid_code` (wrong, used and expired
codes look the same), `409 too_many_devices` (at most 5 per user), `429 rate_limited`,
`404` (remote access not set up on this Mini).

## 3. Every request with the device token is signed

The device token is VIEW-scoped and only works together with a signature from the device's
Secure Enclave key, on the LAN and remotely alike. A token copied off the phone is useless.

```
Authorization: Bearer <token>
X-EMS-Signature: v1 ts=<unix seconds>, nonce=<base64url, 16 random bytes, no padding>, sig=<base64url DER ECDSA signature, no padding>
```

Signed message: UTF-8, lines joined with `\n`, no trailing newline:

```
ems-device/v1
<device_id>
<METHOD, upper case>
<path and query exactly as sent on the wire, e.g. /api/status or /api/car/sessions?days=7>
<ts>
<nonce>
<lower-case hex SHA-256 of the request body; of the empty string for a GET>
```

Signature: ECDSA P-256 with SHA-256 over the message (`SecKeyCreateSignature` with
`.ecdsaSignatureMessageX962SHA256`), DER-encoded, then base64url without padding.

EMS refuses with `401` and `{"detail": <code>}`:

| `detail` | Meaning | App |
|---|---|---|
| `unauthorized` | No or unknown token | Pair again |
| `device_revoked` | The device was removed in EMS | Pair again |
| `device_expired` | 90 days since pairing or the last renewal, or 14 days unused | Pair again at home |
| `bad_signature` | Signature, nonce or timestamp wrong. Also carries `"server_time": <unix seconds>` | If `abs(server_time − now) > 300`: "your phone's clock is off". Else pair again |

Timestamps more than 300 s off are refused. Each nonce works once. The signature covers
the complete body, with a 2 KiB limit for battery actions, preferences and relay push.
Approved native management requests with bodies are explicitly listed in `PHONE_BODY_ROUTES`
and limited to 64 KiB. Bodyless requests, including the relay test push, stay bodyless.

## 4. Renew and unpair (LAN only, signed)

- `POST {lan}/api/remote/devices/self/renew` → `200` with a new `expires_at` (90 days from now).
  The app calls it at most once a day while it is at home.
- `DELETE {lan}/api/remote/devices/self` → `204`. The app forgets everything locally even if this
  fails (it can only be called at home; an admin can also remove the device in EMS).
- `POST` / `DELETE {lan}/api/remote/devices/self/push`: register for, or stop, end-to-end
  encrypted push through the relay (#502, [`relay-push.md`](relay-push.md) §2). Removing a phone
  in any way also drops its push registration.

## 5. Home or away

- Before a refresh the app checks the LAN: `GET {lan}/health/live` with a **1.5 s** timeout. The
  answer is cached for 60 s and rechecked at once when the network changes.
- **At home** it uses `{lan}` (with the existing LAN login if there is one, otherwise the signed
  device token). **Away** it uses `{remote_url}` with the signed device token.
- The UI shows which one is in use: "Thuis" / "Onderweg" ("Home" / "Away").
- By default away, the dashboard and plan preferences are readable (VIEW). Unlisted paths return `404`. The app
  shows "not available away from home" instead of an error.
- **Battery control away** (homeowner review gap 2). An admin can allow it per phone:
  `POST /api/remote/devices/{id}/control {"enabled": true}` (admin password session, audited).
  Such a phone may then send exactly these requests through the relay:
  - `POST /api/override` with `{"intent": "hold_reserve", "minutes": 1..480}`, or with
    `{"intent": null}` to clear;
  - `POST /api/override/must-charge`;
  - `DELETE /api/override/must-charge`
  - `POST /api/plan-preferences` and `POST /api/battery-options` for a phone
    belonging to a current administrator only.

  The signed battery-options route adds bounded program choices to the same
  grant. The phone must confirm against a fresh revision. Only eligible
  administrators can read previous choices and saved trials. See the
  [battery options API](api-reference.md#battery-options) for trial behavior.

  On the LAN and away, `/api/plan-preferences` changes only `strategy.nightly_full`,
  `battery.night_reserve_kwh` and `ev.advice_enabled`. Existing control grants on
  administrator phones include these persistent preferences. Revoking the grant
  stops subsequent writes. The signed GET returns these preferences and which
  ones the caller may change. This grant alone does not open the full settings endpoint. No device
  may use this route to change control status, hardware limits or credentials.

  The signature covers the JSON body (at most 2 KiB), as it does for the push registration.
  Any other override intent (`export_for_profit`, `discharge_for_load`, a raw
  `grid_charge_to_target`) answers `403 intent_not_allowed_remotely`. "Charge now" is the bounded
  must-charge route: target at least floor + 5 %, deadline at most 24 h ahead, and the planner
  picks the cheapest slots. A phone without the switch gets `403 remote_control_off`. A reader's
  phone cannot get the switch (`409 reader_cannot_control`). The limit is 6 commands per phone
  per hour and 12 per day. Audit rows carry `via: remote` and the phone name. Remote
  `GET /api/override/must-charge` only reads; it never settles an expired override.

- **Full management** uses a separate audited local session request
  `POST /api/remote/devices/{id}/management` with `{"enabled":true,"confirm":"<id>"}`
  or `{"enabled":false}`. Existing phones start without this permission. The signed
  `GET /api/auth` returns `phone_management` for the current device. Permissions apply
  only to exact operations in `PHONE_ROUTES` and the bounded battery actions. The app
  cannot approve itself, create sessions or tokens, manage users, change relay enrolment,
  administer backups or restart EMS.

## 6. Pinning (away)

Away, the app accepts the server only if **both** hold:

1. normal certificate validation (system trust store, hostname `remote_url`'s host), and
2. SHA-256 of the leaf certificate's SPKI (DER) equals the primary **or** the backup pin.

On mismatch it refuses, with no override, and says "pair again at home". The relay never sees
plaintext: TLS ends on the Mini.

## 7. Error states away from home (#103)

| Situation | How the app recognises it | Copy (NL / EN) |
|---|---|---|
| No internet | `URLError.notConnectedToInternet` etc. | "Geen internetverbinding" / "No internet connection" |
| Relay unreachable | The remote URL and `GET {relay_url}/health` both fail | "De EMS-relay is niet bereikbaar" / "The EMS relay can't be reached" |
| Mini offline | The remote URL fails (connection closed during TLS, timeout) but `{relay_url}/health` answers 200 | "Je Mini is offline of niet verbonden met de relay" / "Your Mini is offline or not connected to the relay" |
| Remote access off | `GET {remote_url}/health/live` answers 404 | "Toegang op afstand staat uit op je Mini" / "Remote access is switched off on your Mini" |
| Pin mismatch | Section 6 | "Koppel opnieuw thuis" / "Pair again at home" |
| Not allowed away | `404` on a route that works at home | "Niet beschikbaar onderweg" / "Not available away from home" |
| Device removed or expired | `401 device_revoked` / `device_expired` / `unauthorized` | "Koppel opnieuw thuis" / "Pair again at home" |
| Clock off | `401 bad_signature` with a large `server_time` difference | "De klok van je telefoon loopt verkeerd" / "Your phone's clock is off" |

## 8. Managing phones in EMS

- **Your own phones** (any user, password session): `GET /api/remote/phones` →
  `{available, devices:[{id, name, username, created_at, last_used_at, expires_at, expired}]}`
  (`available` is false until the admin has connected the Mini to the relay);
  `DELETE /api/remote/phones/{id}` removes one of your own (404 for anyone else's). Shown in
  **Settings → Remote access**, which also has **Pair a phone**.
- **Every phone** (admin, password session): `GET /api/remote/devices` lists the same fields for
  all users; `DELETE /api/remote/devices/{id}` removes any. Shown on the Remote access screen.
- `POST /api/remote/pairing` (any user, password session) mints a code for the caller.

## Known limitations

- The home probe uses unauthenticated HTTP on the LAN. The app treats any host answering the probe
  at the LAN address as home. A captured device token is useless without the Secure Enclave key.
  Every device request is signed with a one-time nonce. The LAN login's exposure is unchanged from
  before #503. A signed home probe is a follow-up.
- Pinning supports EC P-256 leaf keys only. The Mini's pinned TLS key is P-256 by design.
