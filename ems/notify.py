"""Notification outbox (BACKLOG B-20): an in-app surface (the `notifications` table, via
`HistoryStore`) plus an optional ntfy.sh (or self-hosted) push channel — real phone pushes with no
APNs/cloud account: point `notify.ntfy_url` at ntfy.sh or a self-hosted instance, pick a topic, and
subscribe to it in the ntfy app.

This module is the RAILS, proven end-to-end by exactly one source (a failing scheduled backup, see
`ems/web/api.py` `_run_backup`). Which conditions deserve a push ("detectors") is a separate,
later task — `Notifier.send()` is a plain API any future source can call.

Fail-safe like every other optional channel in this codebase (see `ems/sources/carbon.py`):
`send()` NEVER raises. A misconfigured/unreachable ntfy target, or even a store failure, is
logged and swallowed — a notification hiccup must never take down the caller (e.g. the
maintenance loop)."""
from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from ems.storage.history import HistoryStore

_log = logging.getLogger("ems.notify")
_NTFY_TIMEOUT_SECONDS = 5.0

# #82 "rustige meldingen": only what asks the resident to act, or reports that something is down
# (and back up), goes out as a phone push. Everything else (EMS catching up a charge, a peak-risk
# heads-up, a grey day tomorrow, the weekly digest, …) stays in-app: EMS already handles it. The
# evening "tomorrow is exceptionally cheap" note (price_opportunity) is in-app too since the
# morning appliance tip pushes the same advice for the day itself, so it isn't sent twice. One
# list, so a future APNs channel (#483) routes exactly the same way.
PUSH_KEYS: frozenset[str] = frozenset({
    "battery_down", "battery_up", "p1_down", "p1_up",  # device outage + recovery
    "device_down", "device_up", "appliance_done",      # only for devices the resident chose
    "battery_not_following", "battery_following_again",  # a tower ignores the command
    "store_unhealthy", "backup_failed",                # data at risk
    "watchdog_disk_low", "software_update",
    "watchdog_control_silent", "watchdog_control_back",  # EMS runs, but stopped steering
    "ev_tibber_link", "ev_departure_risk", "negative_hour",
    "ev_plug_in",                                      # plug the car in
    "charge_goal_risk", "charge_goal_reached",
    "charge_blocked_by_cap",                           # #316: a planned charge is blocked
    "appliance_tip",                                   # morning: cheapest window for a wash
    "ev_charging_expensive",                           # car charging in a dear hour (Inzichten)
    "saldering_ending", "saldering_switched",          # 1 Jan 2027: once each (review gap 1)
})


def is_push_worthy(key: str) -> bool:
    return key in PUSH_KEYS


# (target_url, body_bytes, headers) -> None. Raises on transport/HTTP error — send() catches it.
PostFn = Callable[[str, bytes, dict], None]


def _default_post(url: str, data: bytes, headers: dict) -> None:
    from ems.http_client import request as http_request

    r = http_request(
        "POST", url, profile="best_effort", content=data, headers=headers,
        timeout=_NTFY_TIMEOUT_SECONDS,
    )
    r.raise_for_status()


class Notifier:
    """`send()` always stores (dedupe-aware) via the history store; when `notify.ntfy_url` +
    `notify.ntfy_topic` are both set, it also POSTs the title+body to `<ntfy_url>/<topic>`.

    `settings` is read LIVE on every call (a plain dict such as the app's in-memory
    `settings_cache`, or a zero-arg callable returning one) so a just-saved ntfy config applies to
    the very next send — no restart, mirroring the explainer/site settings wiring in `api.py`."""

    def __init__(
        self,
        store: HistoryStore,
        settings: dict[str, Any] | Callable[[], dict[str, Any]],
        *,
        post: PostFn | None = None,
        apns_post: Any = None,
        db_path: str | None = None,
    ) -> None:
        self.store = store
        self._settings = settings
        self._post = post or _default_post
        self._apns_post = apns_post  # None = real HTTP/2 to Apple (ems.apns._default_post)
        self._db_path = db_path or getattr(store, "db_path", None)
        self._apns_day: tuple[str, int] = ("", 0)  # (UTC date, pushes sent) — daily cap
        # #502: push through the relay (ems.remote.push.RelayPush), set by the app when the Mini
        # can enrol with a relay. Used for phones without a direct route.
        self.relay_push: Any = None
        # Site time zone for per-phone quiet hours (set by the app; UTC until then).
        self.tz: Any = UTC
        self._now: Callable[[], datetime] = lambda: datetime.now(UTC)

        # Ephemeral per-phone tickets. A restart forgets pending reminders.
        self._active_departure: str | None = None
        self._tickets: dict[str, tuple[str, datetime, str]] = {}
        self._pending: dict[str, datetime] = {}

    def _metadata(self, ref: str | None, *, allow_reminder: bool = False):
        if not ref:
            return {}
        # The APNs callback runs off the event loop. Capture the current ticket
        # table so a late delivery cannot re-arm a cancelled departure.
        tickets = self._tickets
        allow = allow_reminder and ref == self._active_departure

        def goal(token: str, owner: str) -> dict[str, str]:
            data = {"goal_ref": ref}
            if allow:
                handle = uuid4().hex
                tickets[handle] = (token, self._now() + timedelta(hours=3), owner)
                data["reminder"] = handle
            return data

        return {"goal": goal}

    def remind(self, handle: str, cancel: bool, *, user: str | None,
               device: str | None, binding: str) -> bool:
        ticket = self._tickets.get(handle)
        now = self._now()
        if not ticket:
            return False
        token, expires, owner = ticket
        if now >= expires:
            self._tickets.pop(handle, None)
            self._pending.pop(handle, None)
            return False
        if owner != f"user:{user}" and (not device or owner != f"device:{device}"):
            return False
        expected = hashlib.sha256(f"{handle}|{token}".encode()).hexdigest()
        if not binding.isascii() or not hmac.compare_digest(binding, expected):
            return False
        if cancel:
            self._pending.pop(handle, None)
            del self._tickets[handle]
        else:
            self._pending.setdefault(handle, now + timedelta(minutes=10))
        return True

    async def check_reminders(self, result: dict | None) -> None:
        """Only fresh physical evidence of an unplugged car allows a repeat."""
        ref = result.get("goal_ref") if result and result["confidence"] == "high" else None
        if ref != self._active_departure:
            self._active_departure = ref
            self._tickets = {}
            self._pending.clear()
        if not result or not ref:
            return
        now = self._now()
        for handle, due in list(self._pending.items()):
            if now < due or handle not in self._pending:
                continue
            del self._pending[handle]
            token, expires, owner = self._tickets.pop(handle)
            if now >= expires or now - due > timedelta(minutes=10):
                continue
            # Reuse current preferences, registration, budget and encrypted route.
            # Do not create another history item or a second snooze ticket.
            args = (self._cfg(), result["key"], result["title"], result["body"])
            await self._push_phones(*args, ref=ref, only=token, owner=owner)

    def _cfg(self) -> dict[str, Any]:
        return self._settings() if callable(self._settings) else self._settings

    async def send(
        self, key: str, title: str, body: str, *,
        confidence: str | None = None, dedupe_key: str | None = None,
        price_start: str | None = None,
        push_even_if_store_fails: bool = False, goal_ref: str | None = None,
    ) -> int | None:
        """Store + (optionally) push one notification. Returns the new row id, or None if it was
        deduped (already sent — see `HistoryStore.add_notification`) or if storing itself failed.
        Never raises.

        `push_even_if_store_fails` (targeted, B-49): normally a failed in-app store write short-
        circuits the push too. But the `store_unhealthy` alert exists PRECISELY because the history
        store is wedged — so for it we still attempt the ntfy push (ntfy needs no store), so the
        operator gets word even though the in-app copy couldn't be written. The delivered-channel
        update is skipped in that case (there's no row to update)."""
        row_id: int | None = None
        stored = True
        try:
            row_id = await self.store.add_notification(
                datetime.now(UTC).isoformat(), key, title, body,
                confidence=confidence, dedupe_key=dedupe_key,
                **({"price_start": price_start} if price_start else {}),
            )
        except Exception as exc:
            _log.warning("notification store failed (non-fatal): %s: %s", type(exc).__name__, exc)
            stored = False
            if not push_even_if_store_fails:
                return None
            # else: fall through and still try ntfy — the dead store is what we're alerting about
        if stored and row_id is None:
            return None  # deduped — already sent for this dedupe_key, skip the push too
        push_worthy = is_push_worthy(key)
        if not push_worthy and key != "weekly_digest":
            return row_id  # in-app only (#82)
        cfg = self._cfg()
        channels = ["in_app"]
        if push_worthy and await self._push_ntfy(cfg, title, body):
            channels.append("ntfy")
        delivered = await self._push_phones(cfg, key, title, body, ref=goal_ref)
        channels.extend(delivered or {})
        if row_id is not None and len(channels) > 1:  # no row when the store write failed
            try:
                await self.store.set_notification_delivered(row_id, channels)
            except Exception as exc:
                _log.warning("notification delivered-mark failed (non-fatal): %s",
                             type(exc).__name__)
        return row_id

    async def _push_ntfy(self, cfg: dict[str, Any], title: str, body: str) -> bool:
        url = str(cfg.get("notify.ntfy_url") or "").strip()
        topic = str(cfg.get("notify.ntfy_topic") or "").strip()
        if not url or not topic:
            return False
        try:
            import asyncio

            from ems.url_safety import prepare_outbound_request

            target = f"{url.rstrip('/')}/{topic}"
            pinned, extra = prepare_outbound_request(
                target, allow_private=bool(cfg.get("notify.allow_lan_url")),
            )
            await asyncio.to_thread(
                self._post, pinned, body.encode(), {**extra, "Title": title},
            )
            return True
        except Exception as exc:
            _log.warning("ntfy push failed (non-fatal): %s: %s", type(exc).__name__, exc)
            return False

    def _apns_budget_ok(self, cfg: dict[str, Any]) -> bool:
        """Daily cap (no notification fatigue): `notify.apns_max_per_day`, 0 = no cap."""
        cap = int(cfg.get("notify.apns_max_per_day", 12) or 0)
        today = datetime.now(UTC).date().isoformat()
        day, n = self._apns_day
        if day != today:
            day, n = today, 0
        if cap and n >= cap:
            self._apns_day = (day, n)
            return False
        self._apns_day = (day, n + 1)
        return True

    def _held(self, token: str, key: str, title: str, body: str) -> bool:
        """Quiet hours (homeowner review gap 4): a non-urgent push to a phone in its quiet hours
        is held and sent when they end; one that is only true right now (SKIP_IN_QUIET_KEYS) is
        skipped. Urgent keys always go. Blocking SQLite: call it off the event loop. Never
        raises (False = send)."""
        from ems.storage import push_devices

        if key in push_devices.URGENT_KEYS or not self._db_path:
            return False
        try:
            window = push_devices.quiet_window(self._db_path, token)
            if window is None:
                return False
            local = self._now().astimezone(self.tz).strftime("%H:%M")
            if not push_devices.in_quiet_hours(window[0], window[1], local):
                return False
            if key not in push_devices.SKIP_IN_QUIET_KEYS:
                push_devices.defer(self._db_path, token, key, title, body, now=self._now())
            return True
        except Exception as exc:
            _log.warning("quiet-hours check failed (sending): %s", type(exc).__name__)
            return False

    async def flush_deferred(self, *, max_age_hours: float = 24.0) -> int:
        """Send held pushes to phones whose quiet hours have ended, one delivery per key. Stale
        ones (older than `max_age_hours`) are dropped: the in-app copy stays. A key refused by the
        daily cap stays held for the next round. Returns pushes sent. Never raises."""
        if not self._db_path:
            return 0
        sent = 0
        try:
            import asyncio

            from ems.storage import push_devices

            db = self._db_path
            cfg = self._cfg()
            now = self._now()
            local = now.astimezone(self.tz).strftime("%H:%M")

            def ready() -> dict[tuple[str, str, str], list[str]]:
                out: dict[tuple[str, str, str], list[str]] = {}
                for row in push_devices.deferred(db):
                    token, key = row["token"], row["key"]
                    try:
                        age = (now - datetime.fromisoformat(row["created_at"])).total_seconds()
                    except ValueError:
                        age = float("inf")
                    if age > max_age_hours * 3600:
                        push_devices.drop_deferred(db, token, key)
                        continue
                    window = push_devices.quiet_window(db, token)
                    if window and push_devices.in_quiet_hours(window[0], window[1], local):
                        continue
                    out.setdefault((key, row["title"], row["body"]), []).append(token)
                return out

            def drop(key: str, tokens: list[str]) -> None:
                for token in tokens:
                    push_devices.drop_deferred(db, token, key)

            for (key, title, body), tokens in (await asyncio.to_thread(ready)).items():
                delivered = await self._push_phones(cfg, key, title, body, deferred=set(tokens))
                if delivered is None:
                    break  # budget exhausted or routing unavailable, keep pending rows
                sent += sum(delivered.values())
                await asyncio.to_thread(drop, key, tokens)
        except Exception as exc:
            _log.warning("deferred push flush failed (non-fatal): %s", type(exc).__name__)
        return sent

    async def _push_phones(self, cfg: dict[str, Any], key: str, title: str, body: str, *,
                           ref: str | None = None, only: str | None = None,
                           owner: str | None = None,
                           deferred: set[str] | None = None) -> dict[str, int] | None:
        """One daily budget slot per alert. Direct registrations own their tokens even
        when muted or rejected. Other paired phones use their encrypted relay route.
        A reminder is bound to the exact phone and original owner on its original route.
        """
        import asyncio

        from ems import apns
        from ems.storage import push_devices

        allocated: bool | None = None
        delivered: dict[str, int] = {}

        def reserve() -> bool:
            nonlocal allocated
            if allocated is None:
                allocated = self._apns_budget_ok(cfg)
            return allocated

        def held(token: str) -> bool:
            return deferred is None and self._held(token, key, title, body)

        direct: set[str] = set()
        db = self._db_path
        metadata = self._metadata(ref, allow_reminder=key == "ev_plug_in" and only is None)
        try:
            config = apns.ApnsConfig.from_settings(cfg, db_path=db) if db else None
            if db and config is not None:
                direct, devices = await asyncio.to_thread(push_devices.routing_snapshot, db, key)
                eligible = [
                    d for d in devices if (deferred is None or d.token in deferred)
                    and (only is None or (d.token == only and owner == f"user:{d.user}"))
                ]
                targets = await asyncio.to_thread(
                    lambda: [d for d in eligible if not held(d.token)])
                if targets:
                    if not reserve():
                        return None
                    result = await asyncio.to_thread(
                        apns.deliver, config, targets, title, body, key,
                        post=self._apns_post, **metadata,
                    )
                    if result.sent:
                        delivered["apns"] = result.sent
                    if result.gone:
                        await asyncio.to_thread(push_devices.delete_many, db, result.gone)
        except Exception as exc:
            _log.warning("APNs push failed (non-fatal): %s", type(exc).__name__)
            if allocated is None:
                return None  # unknown direct ownership, never bypass a preference

        relay = self.relay_push
        try:
            if relay and (owner is None or owner.startswith("device:")) and relay.available():
                count = await relay.send(
                    key, title, body, exclude=direct, reserve=reserve, hold=held,
                    only_tokens={only} if only else deferred, owner=owner, **metadata,
                )
                if count:
                    delivered["relay"] = count
        except Exception as exc:
            _log.warning("relay push failed (non-fatal): %s", type(exc).__name__)
        return None if allocated is False else delivered
