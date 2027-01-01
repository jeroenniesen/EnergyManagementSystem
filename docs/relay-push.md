# Push through the relay, end-to-end encrypted (#502)

Shared contract for the relay (`relay/`), EMS on the Mini (`ems/`) and the iOS app (`ios/`).
Design and threat model: ADR [`2026-12-08-ems-relay`](adr/2026-12-08-ems-relay.md) ("Push crypto",
"APNs key handling"). Test vectors: [`test-vectors/relay-push-v1.json`](test-vectors/relay-push-v1.json).

**Why:** the APNs key can push to every user of the app, so it never goes to a household's Mini. It
stays in the relay's Key Vault. A Mini asks the relay to deliver a push, and only the phone can read
it: the relay and Apple see an opaque blob and a neutral text.

```
phone ──(signed device request)──► Mini: APNs token + push public key
Mini  ──(signed relay API)────────────► relay: register token → handle
Mini  ──(signed relay API: handle, HPKE blob)──► relay ──► APNs ──► phone (NSE decrypts)
relay ── Mini silent for 20 min ──► APNs ──► phone: "Your EMS is offline" (neutral, not encrypted)
```

## 1. Keys on the phone

- **Push key:** an **X25519** key pair, made by the app when it registers for relay push, kept in
  a Keychain access group shared by the app and its Notification Service Extension (NSE),
  `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`. Separate from the P-256 signing key of #503.
  A new pairing makes a new push key.
- The app also keeps, in the shared group: the paired `mini_id` (the first label of the remote URL
  host, `<mini_id>.home.<domain>`) and the highest counter seen (section 5).

## 2. Phone → Mini: register for push

`POST {lan}/api/remote/devices/self/push`, a **signed device request** (`docs/remote-pairing.md`
§3) **with a JSON body**; the body's SHA-256 is part of the signed message. Body at most 2 KiB.

```json
{"apns_token": "<hex>", "env": "sandbox" | "production", "topic": "<bundle id>",
 "push_key": "<standard base64 of the 32-byte X25519 public key>",
 "alerts": true | false, "tips": true | false}
```

`alerts` and `tips` (optional booleans) are this phone's own choice of notification categories.
They are stored with the paired device, not with the APNs token, so a phone can only ever set its
own. The app sends them with every registration and registers again when the user changes them.

- `204`: registered; calling again replaces the token or key (token rotation, reinstall).
- `400 invalid_request`: a field is malformed; `topic` must be one of the app's bundle ids.
- `409 relay_unavailable`: this Mini is not enrolled with the relay, or the relay refused; the app
  retries later (next launch).
- `DELETE {lan}/api/remote/devices/self/push`: signed, no body, `204`: stop relay push.
- `POST {lan}/api/remote/devices/self/push/test`: signed, no body: one encrypted test push to this
  phone only (key `push_test`, whatever its alert/tip choice), the whole way: sealed on the Mini,
  through the relay and Apple, opened by the NSE. `200 {"sent": true}`; `409 not_registered`; `404 not_enrolled` (no relay on this
  Mini); `429 rate_limited` (once a minute per phone); `502` with the relay's error code.
  The app's "Send test via relay" button in Settings uses it.
- Unpairing or revoking the device also drops its push registration (and its relay handle).

The app registers after pairing and when iOS issues a new APNs token. An administrator phone
with [full management](remote-pairing.md) can register, unregister, change notification
preferences and request a test through its pinned connection while away. For other paired
phones the relay registration still waits for the home network. Pairing and renewal are local.
A password login or approved administrator phone can also use direct notifications
through `POST /api/push/devices` and the existing per-user push preferences.
The two kinds of registrations can coexist on one Mini.

## 3. Mini → relay API

`https://relay.<domain>`, TLS trusting only the Let's Encrypt roots (as for enrolment). Every call
is signed with the Mini's Ed25519 key:

```
Authorization: EMS-Ed25519 mini_id=<id>, ts=<unix>, nonce=<b64url 16–48 bytes>, sig=<b64url>
```

The signed message is the relay's (`relay/ems_relay/crypto.py`) with purpose
`api <METHOD> <path>` and the SHA-256 hex of the body (`-` without a body):

```
ems-relay/v1\napi POST /v1/push\n<mini_id>\n<ts>\n<nonce>\n<sha256 hex of body>
```

±300 s window; a nonce works once. Errors are `{"error": <code>}`.

| Call | Body → answer |
|---|---|
| `POST /v1/push/handles` | `{"token": "<hex>", "env": "sandbox"\|"production", "topic": "<bundle id>"}` → `201 {"handle": "<b64url, 16 bytes>"}`. The same token again returns the same handle. |
| `DELETE /v1/push/handles/<handle>` | `204`; `404` if it is not this Mini's handle. |
| `POST /v1/push` | `{"handle": "<handle>", "payload": "<b64url HPKE blob>", "collapse_id"?: "<≤ 64 chars>", "priority"?: "high"\|"normal"}` → `202`; `404 unknown_handle` (none, or another Mini's); `410 gone` (Apple says the token is dead; the relay has deleted the handle, the Mini drops it too); `413 too_large` (payload over 3 KiB); `429 rate_limited`. |

Common errors: `401 bad_signature` (with `relay_time`), `403 revoked` (a valid signature of a
revoked Mini), `400 invalid_request`, `503 unavailable` (storage or Key Vault down; retry later).

**Topics:** the relay only pushes to the app's own bundle ids (relay config `push_topics`, default
`com.jeroenniesen.emscontrol` and `com.jeroenniesen.emscontrol.dev`). Anything else is `400`: the key
must never push to another app of the team.

**Limits:** at most 50 handles per Mini; per Mini 300 pushes per day; per handle 60 per hour.

## 4. What the relay sends to Apple

```json
{"aps": {"alert": {"title-loc-key": "EMS_PUSH_TITLE", "loc-key": "EMS_PUSH_BODY"},
         "mutable-content": 1, "sound": "default", "thread-id": "ems"},
 "ems": {"v": 1, "h": "<handle>", "p": "<payload>"}}
```

- `apns-push-type: alert`, `apns-topic` from the handle, `apns-priority` 10 (high) or 5 (normal),
  `apns-collapse-id` when given, `apns-expiration` now + 24 h.
- The `loc-key`s are localized **on the phone** (NL+EN in the app): the fallback text the user sees
  if the NSE cannot decrypt ("EMS" / "Nieuwe EMS-melding" · "New EMS notification").
- The provider JWT (ES256) is signed **inside Key Vault** (`apns-signing`), never with a key in the
  relay's memory. Apple's 410, `BadDeviceToken`, `DeviceTokenNotForTopic` and `Unregistered` delete
  the handle.

## 5. The encrypted payload

**HPKE** (RFC 9180), base mode, `DHKEM(X25519, HKDF-SHA256)`, `HKDF-SHA256`, `ChaCha20-Poly1305`
(CryptoKit `HPKE.Ciphersuite.Curve25519_SHA256_ChachaPoly`):

- recipient: the phone's push public key;
- `info` = UTF-8 `ems-push/v1\n<mini_id>\n<handle>` (binds the Mini and the handle; there is no
  separate AAD, it is empty);
- `payload` = `enc` (32 bytes) ‖ ciphertext, base64url without padding.

The plaintext is UTF-8 JSON:

```json
{"v": 1, "mini": "<mini_id>", "n": <counter>, "ts": <unix>, "key": "<notification key>",
 "title": "<text>", "body": "<text>"}
```

`n` is a per-Mini counter that only goes up (stored on the Mini). The NSE:

1. decrypts with the push private key, `info` built from its stored `mini_id` and `ems.h`;
2. checks `v == 1`, `mini` equals its paired `mini_id`, `ts` not older than 24 h nor more than
   5 min in the future, and `n` greater than the highest counter it has seen (then stores `n`);
3. on success shows `title`/`body`; on any failure leaves the neutral fallback untouched.

The counter starts at the Mini's clock in milliseconds and only goes up (it survives a lost
counter file). If Apple delivers two pushes out of order, the older one shows the neutral fallback
instead of its text: a deliberate trade for replay protection.

## 6. Offline and back online (relay)

- A Mini is **offline** when the relay has not seen it (tunnel connected or a login) for
  **20 minutes** (relay config `offline_after_s`).
- Then the relay sends **one** push to each of that Mini's handles: loc-keys `EMS_OFFLINE_TITLE` /
  `EMS_OFFLINE_BODY` ("Je EMS is offline" / "Your EMS is offline"), without `mutable-content`, with
  `"ems": {"v": 1, "kind": "offline"}`.
- **Back online** after it has been seen continuously for **10 minutes** (`online_after_s`): one push
  `EMS_ONLINE_TITLE` / `EMS_ONLINE_BODY`, `"kind": "online"`. Short drops in between send nothing.
- The state survives a relay restart. A revoked Mini gets neither.
- These texts are neutral and not encrypted (the relay cannot encrypt for a Mini). A compromised
  relay could forge or suppress them; residents are told so.

## 7. On the Mini

- **Channel choice per token** · With a direct APNs configuration, the Mini reserves registered
  direct tokens for APNs, including muted tokens and tokens rejected during this delivery.
  All other eligible paired phones use the encrypted relay. Without a local APNs configuration,
  eligible paired phones use the relay. The Mini never retries a rejected direct delivery over
  the relay. A ten-minute cable reminder is restricted to the original owner, route and token.
- **Limits** · Direct and relay delivery share a single daily budget slot per dispatch, charged
  only when at least one recipient is eligible. Quiet hours apply per phone. Held messages go
  through the same routing and preference checks on release. If the daily limit is reached,
  they remain pending until budget becomes available or they expire.
- The watchdog's "EMS is down" push (#478) still goes through direct APNs only; on a Mini without
  an APNs key, the relay's offline push (section 6) covers EMS or the whole Mini being down.
- **Relay preferences** · Explicit car and weekly choices take priority. Otherwise use the
  registration's tips or alerts setting according to `push_devices.TIP_KEYS`, then any saved
  LAN preference. With no preference the weekly digest is off. Only keys selected by
  `Notifier` are considered for phone delivery.
- No `collapse_id` is sent with encrypted pushes: it would show the relay which notification it is.
- Removing a phone (by itself, its user or an admin) clears its registration and, best effort, its
  relay handle. A handle the relay reports gone (`410`/`404`) is cleared on the Mini.

### Troubleshooting a relay-only phone

A Mini with its own APNs configuration, zero direct registrations and one paired relay
registration should send an eligible alert once over the relay. An on-device relay test
targets just that phone and skips normal category checks. A successful test alone cannot
verify the normal notification route.

For a read-only check, count direct registrations and active relay targets locally, then
group recent notifications by key and delivery channels. Never export tokens, identifiers,
keys or message contents. After updating the Mini, check a **new** opted-in alert outside
quiet hours. For an immediate send, `relay` in `delivered` means the relay accepted it.
Confirm display on the phone separately. Deferred delivery does not update the original
in-app row. Existing in-app history is not replayed. Keep the APNs key and pairing intact.
