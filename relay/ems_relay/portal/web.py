"""The portal's pages on ``https://relay.<domain>``: self sign-up and a household's account page,
and the admin portal under ``/admin``. Server-rendered HTML with no JavaScript.

Protection: session cookie ``__Host-relay_session`` (``Secure``, ``HttpOnly``,
``SameSite=Strict``); every POST must come from the relay's own origin (``Origin`` header), and a
signed-in POST also carries the session's CSRF token; a strict CSP (styles from ``/static`` only);
lockout after failed logins; admins log in with password + TOTP and may be limited to an IP
allowlist (``RELAY_ADMIN_ALLOW``). The portal never sees a Mini's traffic.
"""

from __future__ import annotations

import datetime as dt
import html
import ipaddress
import secrets
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from ..store import Account, StoreError
from . import auth
from .accounts import Portal, PortalError
from .texts import lang_of, t

COOKIE = "__Host-relay_session"
MAX_FORM = 8192
try:
    TZ: dt.tzinfo = ZoneInfo("Europe/Amsterdam")  # GUESS: the users are in the Netherlands
except ZoneInfoNotFoundError:  # an image without tzdata
    TZ = dt.UTC
_CSS = (Path(__file__).parent / "relay.css").read_bytes()
PAGE_CSP = ("default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'")

ClientIp = Callable[[Request], str]


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def fmt_ts(ts: float | None) -> str:
    if not ts:
        return "-"
    return dt.datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M")


def page(title: str, body: str, lang: str = "en", status: int = 200,
         nav: str = "") -> HTMLResponse:
    doc = (f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width, initial-scale=1">'
           f'<title>{esc(title)}</title><link rel="stylesheet" href="/static/relay.css">'
           f'</head><body><header><a class="brand" href="/">{esc(t("product", lang))}</a>'
           f'{nav}</header><main>{body}</main></body></html>')
    return HTMLResponse(doc, status_code=status, headers={"Content-Security-Policy": PAGE_CSP})


def notice(text: str, kind: str = "info") -> str:
    role = "alert" if kind == "error" else "status"
    return f'<p class="notice {kind}" role="{role}">{esc(text)}</p>'


def field(name: str, label: str, kind: str = "text", value: str = "",
          autocomplete: str = "", required: bool = True) -> str:
    ac = f' autocomplete="{autocomplete}"' if autocomplete else ""
    req = " required" if required else ""
    val = f' value="{esc(value)}"' if value and kind != "password" else ""
    return (f'<label for="f-{name}">{esc(label)}</label>'
            f'<input id="f-{name}" name="{name}" type="{kind}"{val}{ac}{req}>')


def hidden(name: str, value: str) -> str:
    return f'<input type="hidden" name="{name}" value="{esc(value)}">'


def button_form(action: str, csrf: str, label: str, fields: dict[str, str] | None = None,
                danger: bool = False) -> str:
    inner = "".join(hidden(k, v) for k, v in (fields or {}).items())
    cls = ' class="danger"' if danger else ""
    return (f'<form method="post" action="{esc(action)}" class="inline">{hidden("csrf", csrf)}'
            f'{inner}<button type="submit"{cls}>{esc(label)}</button></form>')


async def read_form(request: Request) -> dict[str, str] | None:
    """The urlencoded form (first value of each field), or None when it is too big or not a
    form."""
    if not request.headers.get("content-type", "").startswith(
            "application/x-www-form-urlencoded"):
        return None
    declared = request.headers.get("content-length")
    if declared and (not declared.isdigit() or int(declared) > MAX_FORM):
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM:
            return None
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=20)
    except (UnicodeDecodeError, ValueError):
        return None
    return {k: v[0] for k, v in parsed.items()}


def install(app: FastAPI, portal: Portal, client_ip: ClientIp) -> None:  # noqa: C901
    cfg = portal.cfg
    origin = f"https://{cfg.relay_hostname}"

    def same_origin(request: Request) -> bool:
        # A browser sends "Origin: null" when a referrer policy or privacy setting hides the
        # origin. Then only the browser-set Sec-Fetch-Site (a page cannot forge it) decides.
        got = request.headers.get("origin")
        if got is not None and got != "null":
            return got == origin
        return request.headers.get("sec-fetch-site") == "same-origin"

    def admin_ip_ok(request: Request) -> bool:
        if not cfg.admin_allow:
            return True
        try:
            ip = ipaddress.ip_address(client_ip(request))
        except ValueError:
            return False
        return any(ip in net for net in cfg.admin_allow)

    def lang(request: Request) -> str:
        return lang_of(request.headers.get("accept-language"))

    def set_cookie(response: Response, s: auth.Session) -> None:
        max_age = auth.LIFETIMES[s.role][0] if s.role == "user" else None
        response.set_cookie(COOKIE, s.token, max_age=max_age, path="/", secure=True,
                            httponly=True, samesite="strict")

    def redirect(to: str) -> RedirectResponse:
        return RedirectResponse(to, status_code=303)

    async def form_or_fail(request: Request) -> dict[str, str] | None:
        if not same_origin(request):
            return None
        return await read_form(request)

    def bad_request(request: Request) -> HTMLResponse:
        lg = lang(request)
        return page(t("bad_request", lg), notice(t("bad_request", lg), "error"), lg, 400)

    async def signed_in(request: Request, role: str
                        ) -> tuple[auth.Session, Account] | None:
        try:
            got = await portal.session_account(request.cookies.get(COOKIE))
        except PortalError:
            return None
        if got is None or got[1].role != role:
            return None
        return got

    def guarded(role: str):
        """POST handler wrapper: same origin, a valid form, a signed-in ``role`` and its CSRF
        token. The handler gets (request, session, account, form)."""

        def wrap(fn: Callable[..., Awaitable[Response]]):
            async def handler(request: Request) -> Response:
                if role == "admin" and not admin_ip_ok(request):
                    return Response(status_code=404)
                form = await form_or_fail(request)
                if form is None:
                    return bad_request(request)
                got = await signed_in(request, role)
                if got is None:
                    return redirect("/admin/login" if role == "admin" else "/login")
                s, account = got
                if not secrets.compare_digest(form.get("csrf", "").encode(), s.csrf.encode()):
                    return bad_request(request)
                try:
                    return await fn(request, s, account, form)
                except PortalError as exc:
                    s.flash = {"error": exc.code}
                except StoreError:
                    s.flash = {"error": "unavailable"}
                return redirect("/admin" if role == "admin" else "/account")
            handler.__name__ = fn.__name__
            return handler
        return wrap

    def password_form(action: str, csrf: str, lg: str, totp: bool = False) -> str:
        """Change your own password: the current one (plus a code for admins), then the new one
        twice."""
        return (f'<h2>{esc(t("change_password", lg))}</h2>'
                f'<form method="post" action="{esc(action)}" class="stack">'
                + hidden("csrf", csrf)
                + field("old", t("old_password", lg), "password",
                        autocomplete="current-password")
                + field("new", t("new_password", lg), "password", autocomplete="new-password")
                + field("new2", t("new_password_again", lg), "password",
                        autocomplete="new-password")
                + (field("code", "Authenticator code", "text", autocomplete="one-time-code")
                   if totp else "")
                + f'<button type="submit">{esc(t("save", lg))}</button></form>')

    async def own_password(s: auth.Session, account: Account, form: dict[str, str]) -> None:
        await portal.change_password(account, form.get("old", ""), form.get("new", ""),
                                     form.get("new2", ""), form.get("code", ""),
                                     keep_session=s.token)
        s.flash = {"ok": "password_changed"}

    def user_nav(lg: str, csrf: str | None) -> str:
        if csrf is None:
            return ""
        return (f'<nav><a href="/account">{esc(t("account", lg))}</a>'
                f'{button_form("/logout", csrf, t("logout", lg))}</nav>')

    # static and landing ------------------------------------------------------------------

    @app.get("/static/relay.css")
    async def css() -> Response:
        return Response(_CSS, media_type="text/css",
                        headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/")
    async def landing(request: Request) -> Response:
        lg = lang(request)
        links = f'<a class="button" href="/login">{esc(t("login", lg))}</a>'
        if cfg.signup_mode != "off":
            links = (f'<a class="button primary" href="/signup">{esc(t("signup", lg))}</a> '
                     + links)
        body = (f'<h1>{esc(t("product", lg))}</h1><p>{esc(t("intro", lg))}</p>'
                f'<p class="actions">{links}</p>')
        return page(t("product", lg), body, lg)

    # sign-up -------------------------------------------------------------------------------

    def signup_page(lg: str, error: str = "", email: str = "", name: str = "",
                    status: int = 200) -> HTMLResponse:
        body = f'<h1>{esc(t("signup", lg))}</h1>'
        if error:
            body += notice(t(error, lg), "error")
        body += ('<form method="post" action="/signup" class="stack">'
                 + field("email", t("email", lg), "email", email, "email")
                 + field("name", t("name", lg), "text", name, "name", required=False)
                 + field("password", t("password", lg), "password", autocomplete="new-password")
                 + field("password2", t("password_again", lg), "password",
                         autocomplete="new-password")
                 + f'<button type="submit" class="primary">{esc(t("signup", lg))}</button></form>'
                 f'<p>{esc(t("have_account", lg))} <a href="/login">{esc(t("login", lg))}</a></p>')
        return page(t("signup", lg), body, lg, status)

    @app.get("/signup")
    async def signup_get(request: Request) -> Response:
        lg = lang(request)
        if cfg.signup_mode == "off":
            return page(t("signup", lg), notice(t("signup_closed", lg)), lg, 404)
        return signup_page(lg)

    @app.post("/signup")
    async def signup_post(request: Request) -> Response:
        lg = lang(request)
        form = await form_or_fail(request)
        if form is None:
            return bad_request(request)
        email, name = form.get("email", ""), form.get("name", "")
        if form.get("password", "") != form.get("password2", ""):
            return signup_page(lg, "mismatch", email, name, 400)
        try:
            status = await portal.signup(email, form.get("password", ""), name,
                                         client_ip(request))
        except PortalError as exc:
            code = 429 if exc.code == "rate_limited" else 400
            return signup_page(lg, exc.code, email, name, code)
        msg = t("signed_up_active" if status == "active" else "signed_up_pending", lg)
        body = (f'<h1>{esc(t("signup", lg))}</h1>{notice(msg)}'
                f'<p><a class="button" href="/login">{esc(t("login", lg))}</a></p>')
        return page(t("signup", lg), body, lg, 201)

    # login / logout ------------------------------------------------------------------------

    def login_page(lg: str, admin: bool, error: str = "", email: str = "",
                   status: int = 200) -> HTMLResponse:
        action = "/admin/login" if admin else "/login"
        title = "Admin login" if admin else t("login", lg)
        body = f"<h1>{esc(title)}</h1>"
        if error:
            body += notice(t(error, lg), "error")
        body += (f'<form method="post" action="{action}" class="stack">'
                 + field("email", t("email", lg), "email", email, "username")
                 + field("password", t("password_plain", lg), "password",
                         autocomplete="current-password"))
        if admin:
            body += field("code", "Authenticator code", "text", autocomplete="one-time-code")
        body += f'<button type="submit" class="primary">{esc(t("login", lg))}</button></form>'
        if not admin and cfg.signup_mode != "off":
            body += (f'<p>{esc(t("no_account", lg))} '
                     f'<a href="/signup">{esc(t("signup", lg))}</a></p>')
        return page(title, body, lg, status)

    async def do_login(request: Request, admin: bool) -> Response:
        lg = "en" if admin else lang(request)
        if admin and not admin_ip_ok(request):
            return Response(status_code=404)
        form = await form_or_fail(request)
        if form is None:
            return bad_request(request)
        email = form.get("email", "")
        try:
            s = await portal.login(email, form.get("password", ""),
                                   form.get("code", "") if admin else "", client_ip(request))
        except PortalError as exc:
            code = 429 if exc.code == "rate_limited" else 401
            return login_page(lg, admin, exc.code, email, code)
        if (s.role == "admin") != admin:  # each login page is for its own kind of account
            portal.sessions.drop(s.token)
            return login_page(lg, admin, "login_failed", email, 401)
        response = redirect("/admin" if admin else "/account")
        set_cookie(response, s)
        return response

    @app.get("/login")
    async def login_get(request: Request) -> Response:
        return login_page(lang(request), admin=False)

    @app.post("/login")
    async def login_post(request: Request) -> Response:
        return await do_login(request, admin=False)

    @app.post("/logout")
    async def logout(request: Request) -> Response:
        form = await form_or_fail(request)
        s = portal.sessions.get(request.cookies.get(COOKIE))
        if form is not None and s is not None \
                and secrets.compare_digest(form.get("csrf", "").encode(), s.csrf.encode()):
            portal.sessions.drop(s.token)
        response = redirect("/")
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return response

    # household account ---------------------------------------------------------------------

    @app.get("/account")
    async def account_page(request: Request) -> Response:
        lg = lang(request)
        got = await signed_in(request, "user")
        if got is None:
            return redirect("/login")
        s, account = got
        flash, s.flash = s.flash, {}
        body = f'<h1>{esc(t("account", lg))}</h1><p class="muted">{esc(account.email)}</p>'
        if flash.get("error"):
            body += notice(t(flash["error"], lg), "error")
        if flash.get("ok"):
            body += notice(t(flash["ok"], lg))
        if flash.get("code"):
            body += (f'<section class="code" aria-labelledby="new-code"><h2 id="new-code">'
                     f'{esc(t("new_code", lg))}</h2><p class="invite"><code>{esc(flash["code"])}'
                     f'</code></p><p>{esc(t("new_code_note", lg, h=cfg.invite_ttl_hours))}</p>'
                     '</section>')
        if account.status == "pending":
            body += notice(t("pending_note", lg))
        else:
            try:
                homes, codes = await portal.homes(account)
            except StoreError:
                return page(t("account", lg), body + notice(t("unavailable", lg), "error"),
                            lg, 503, user_nav(lg, s.csrf))
            body += f'<h2>{esc(t("homes", lg))}</h2>'
            if not homes:
                body += f'<p>{esc(t("no_homes", lg))}</p>'
            else:
                body += '<ul class="list">'
                for h in homes:
                    state = t("online", lg) if h.online else t("offline", lg)
                    body += (f'<li><span class="dot {"on" if h.online else "off"}"></span>'
                             f'<strong>{esc(state)}</strong> · {esc(t("address", lg))} '
                             f'<code>{esc(cfg.mini_hostname(h.mini.mini_id))}</code> · '
                             f'{esc(t("last_seen", lg))} {esc(fmt_ts(h.last_seen))} '
                             + button_form("/account/homes/remove", s.csrf, t("remove", lg),
                                           {"mini_id": h.mini.mini_id}, danger=True)
                             + "</li>")
                body += f'</ul><p class="muted">{esc(t("remove_home_note", lg))}</p>'
            if codes:
                body += f'<h2>{esc(t("codes", lg))}</h2><ul class="list">'
                for inv in codes:
                    body += (f'<li><code>{esc(inv.code_hash[:12])}</code> · '
                             f'{esc(t("expires", lg))} {esc(fmt_ts(inv.expires_at))} '
                             + button_form("/account/codes/revoke", s.csrf, t("revoke", lg),
                                           {"id": inv.code_hash})
                             + "</li>")
                body += "</ul>"
            if len(homes) + len(codes) < cfg.minis_per_account:
                body += button_form("/account/codes", s.csrf, t("make_code", lg))
            body += f'<p class="muted">{esc(t("limit_note", lg, n=cfg.minis_per_account))}</p>'
        body += password_form("/account/password", s.csrf, lg)
        return page(t("account", lg), body, lg, nav=user_nav(lg, s.csrf))

    @app.post("/account/codes")
    @guarded("user")
    async def account_code(request, s, account, form) -> Response:
        code, _ = await portal.create_code(account)
        s.flash = {"code": code}
        return redirect("/account")

    @app.post("/account/codes/revoke")
    @guarded("user")
    async def account_code_revoke(request, s, account, form) -> Response:
        await portal.revoke_code(account, form.get("id", ""))
        s.flash = {"ok": "done"}
        return redirect("/account")

    @app.post("/account/homes/remove")
    @guarded("user")
    async def account_home_remove(request, s, account, form) -> Response:
        await portal.remove_home(account, form.get("mini_id", ""))
        s.flash = {"ok": "done"}
        return redirect("/account")

    @app.post("/account/password")
    @guarded("user")
    async def account_password(request, s, account, form) -> Response:
        await own_password(s, account, form)
        return redirect("/account")

    # admin -----------------------------------------------------------------------------------

    @app.get("/admin/login")
    async def admin_login_get(request: Request) -> Response:
        if not admin_ip_ok(request):
            return Response(status_code=404)
        try:
            if not await portal.admin_exists():
                return redirect("/admin/setup")
        except StoreError:
            pass
        return login_page("en", admin=True)

    @app.post("/admin/login")
    async def admin_login_post(request: Request) -> Response:
        return await do_login(request, admin=True)

    def setup_page(secret: str, error: str = "", email: str = "",
                   status: int = 200) -> HTMLResponse:
        uri = auth.totp_uri(secret, email or "admin", cfg.relay_hostname)
        body = "<h1>Create the first admin</h1>"
        if error:
            body += notice(t(error, "en") if error in ("rate_limited", "invalid_email",
                                                       "too_short", "too_long", "unavailable")
                           else {"setup_failed": "The setup token is wrong.",
                                 "bad_code": "The authenticator code is wrong.",
                                 "account_exists": "That address already has an account.",
                                 "mismatch": "The two passwords differ."}.get(error, error),
                           "error")
        body += ('<p>Add this key to an authenticator app (time-based, 6 digits, 30 s), then '
                 f'enter its current code.</p><p class="invite"><code>{esc(secret)}</code></p>'
                 f'<p class="muted break">{esc(uri)}</p>'
                 '<form method="post" action="/admin/setup" class="stack">'
                 + hidden("secret", secret)
                 + field("token", "Setup token (RELAY_ADMIN_SETUP_TOKEN)", "password",
                         autocomplete="off")
                 + field("email", "E-mail address", "email", email, "username")
                 + field("password", "Password (at least 12 characters)", "password",
                         autocomplete="new-password")
                 + field("password2", "Password again", "password", autocomplete="new-password")
                 + field("code", "Authenticator code", "text", autocomplete="one-time-code")
                 + '<button type="submit" class="primary">Create admin</button></form>')
        return page("Admin setup", body, "en", status)

    async def setup_open() -> bool:
        try:
            return bool(cfg.admin_setup_token) and not await portal.admin_exists()
        except StoreError:
            return False

    @app.get("/admin/setup")
    async def setup_get(request: Request) -> Response:
        if not admin_ip_ok(request) or not await setup_open():
            return Response(status_code=404)
        return setup_page(auth.new_totp_secret())

    @app.post("/admin/setup")
    async def setup_post(request: Request) -> Response:
        if not admin_ip_ok(request) or not await setup_open():
            return Response(status_code=404)
        form = await form_or_fail(request)
        if form is None:
            return bad_request(request)
        secret = form.get("secret", "")
        if len(secret) != 32 or not secret.isalnum():
            return bad_request(request)
        email = form.get("email", "")
        if form.get("password", "") != form.get("password2", ""):
            return setup_page(secret, "mismatch", email, 400)
        try:
            await portal.setup_admin(form.get("token", ""), email, form.get("password", ""),
                                     secret, form.get("code", ""), client_ip(request))
        except PortalError as exc:
            if exc.code == "setup_closed":
                return Response(status_code=404)
            return setup_page(secret, exc.code, email,
                              429 if exc.code == "rate_limited" else 400)
        return redirect("/admin/login")

    def admin_nav(csrf: str) -> str:
        return ('<nav><a href="/admin">Admin</a>'
                f'{button_form("/logout", csrf, "Log out")}</nav>')

    @app.get("/admin")
    async def admin_page(request: Request) -> Response:
        if not admin_ip_ok(request):
            return Response(status_code=404)
        got = await signed_in(request, "admin")
        if got is None:
            return redirect("/admin/login")
        s, me = got
        flash, s.flash = s.flash, {}
        try:
            body = await admin_body(s, me, flash)
        except StoreError:
            return page("Admin", notice(t("unavailable", "en"), "error"), "en", 503,
                        admin_nav(s.csrf))
        return page("Relay admin", body, "en", nav=admin_nav(s.csrf))

    async def admin_body(s: auth.Session, me: Account, flash: dict[str, str]) -> str:
        store = portal.store
        accounts = await store.list_accounts()
        minis = await store.list_minis()
        invites = await store.list_invites()
        audit = await store.list_audit(50)
        owners = await portal.owners()
        connected = set(portal.service.hub.connected()) if portal.service.hub else set()
        seen = portal.service.online()
        now = portal.clock()
        by_account = {a.account_id: a for a in accounts}
        homes_of: dict[str, int] = {}
        for mini_id, owner in owners.items():
            if any(m.mini_id == mini_id and m.active for m in minis):
                homes_of[owner.account_id] = homes_of.get(owner.account_id, 0) + 1
        pending = [a for a in accounts if a.status == "pending"]
        active_minis = [m for m in minis if m.active]

        body = "<h1>Relay admin</h1>"
        if flash.get("error"):
            body += notice(t(flash["error"], "en"), "error")
        if flash.get("ok"):
            body += notice(t(flash["ok"], "en"))  # a text key, or a literal message
        if flash.get("code"):
            body += ('<section class="code"><h2>New invite code</h2><p class="invite"><code>'
                     f'{esc(flash["code"])}</code></p><p>Shown once.</p></section>')
        body += (f'<p class="stats"><span>{len(active_minis)} / {cfg.max_minis} homes</span>'
                 f'<span>{len(connected)} online</span>'
                 f'<span>{sum(a.role == "user" for a in accounts)} accounts</span>'
                 f'<span>{len(pending)} waiting</span>'
                 f'<span>sign-up: {esc(cfg.signup_mode)}</span></p>')

        body += f"<h2>Waiting for approval ({len(pending)})</h2>"
        if not pending:
            body += '<p class="muted">Nobody is waiting.</p>'
        else:
            body += '<table><thead><tr><th scope="col">E-mail</th><th scope="col">Name</th>' \
                    '<th scope="col">Signed up</th><th scope="col">Action</th></tr></thead><tbody>'
            for a in pending:
                body += (f"<tr><td>{esc(a.email)}</td><td>{esc(a.name)}</td>"
                         f"<td>{esc(fmt_ts(a.created_at))}</td><td>"
                         + button_form("/admin/accounts", s.csrf, "Approve",
                                       {"account_id": a.account_id, "action": "approve"})
                         + button_form("/admin/accounts", s.csrf, "Reject",
                                       {"account_id": a.account_id, "action": "disable"},
                                       danger=True)
                         + "</td></tr>")
            body += "</tbody></table>"

        body += "<h2>Accounts</h2><table><thead><tr><th scope=\"col\">E-mail</th>" \
                "<th scope=\"col\">Role</th><th scope=\"col\">Status</th>" \
                "<th scope=\"col\">Homes</th><th scope=\"col\">Created</th>" \
                "<th scope=\"col\">Action</th></tr></thead><tbody>"
        for a in accounts:
            if a.status == "pending":
                continue
            action = ""
            if a.account_id != me.account_id:
                action = button_form("/admin/accounts", s.csrf, "Reset password",
                                     {"account_id": a.account_id, "action": "reset_password"})
                if a.status == "active":
                    action += button_form("/admin/accounts", s.csrf, "Disable",
                                         {"account_id": a.account_id, "action": "disable"},
                                         danger=True)
                else:
                    action += button_form("/admin/accounts", s.csrf, "Enable",
                                         {"account_id": a.account_id, "action": "enable"})
            body += (f"<tr><td>{esc(a.email)}</td><td>{esc(a.role)}</td>"
                     f"<td>{esc(a.status)}</td><td>{homes_of.get(a.account_id, 0)}</td>"
                     f"<td>{esc(fmt_ts(a.created_at))}</td><td>{action}</td></tr>")
        body += "</tbody></table>"

        body += "<h2>Homes</h2><table><thead><tr><th scope=\"col\">Mini</th>" \
                "<th scope=\"col\">Owner</th><th scope=\"col\">State</th>" \
                "<th scope=\"col\">Last seen</th><th scope=\"col\">Enrolled</th>" \
                "<th scope=\"col\">Action</th></tr></thead><tbody>"
        for m in sorted(minis, key=lambda m: (not m.active, -m.created_at)):
            owner = owners.get(m.mini_id)
            state = "revoked" if not m.active else \
                "online" if m.mini_id in connected else "offline"
            action = button_form("/admin/minis/revoke", s.csrf, "Revoke",
                                 {"mini_id": m.mini_id}, danger=True) if m.active else ""
            body += (f"<tr><td><code>{esc(m.mini_id)}</code></td>"
                     f"<td>{esc(owner.email if owner else m.note or '-')}</td>"
                     f"<td>{esc(state)}</td>"
                     f"<td>{esc(fmt_ts(seen.get(m.mini_id) or m.last_seen_at))}</td>"
                     f"<td>{esc(fmt_ts(m.created_at))}</td><td>{action}</td></tr>")
        body += "</tbody></table>"

        body += "<h2>Invite codes</h2>"
        body += ('<form method="post" action="/admin/invites" class="row">'
                 + hidden("csrf", s.csrf)
                 + field("note", "Note (who is it for)", "text", required=False)
                 + field("hours", "Valid (hours)", "number", str(cfg.invite_ttl_hours))
                 + '<button type="submit">Create invite</button></form>')
        body += "<table><thead><tr><th scope=\"col\">Id</th><th scope=\"col\">For</th>" \
                "<th scope=\"col\">State</th><th scope=\"col\">Expires</th>" \
                "<th scope=\"col\">Action</th></tr></thead><tbody>"
        for inv in invites[:100]:
            who = by_account[inv.account_id].email if inv.account_id in by_account else inv.note
            state = ("used by " + (inv.used_by or "?")) if inv.used_at else \
                "revoked" if inv.revoked_at else "expired" if now >= inv.expires_at else "open"
            action = button_form("/admin/invites/revoke", s.csrf, "Revoke",
                                 {"id": inv.code_hash}) if inv.usable(now) else ""
            body += (f"<tr><td><code>{esc(inv.code_hash[:12])}</code></td><td>{esc(who)}</td>"
                     f"<td>{esc(state)}</td><td>{esc(fmt_ts(inv.expires_at))}</td>"
                     f"<td>{action}</td></tr>")
        body += "</tbody></table>"

        body += "<h2>Audit log</h2><table><thead><tr><th scope=\"col\">When</th>" \
                "<th scope=\"col\">Who</th><th scope=\"col\">What</th>" \
                "<th scope=\"col\">Target</th><th scope=\"col\">Detail</th></tr></thead><tbody>"
        for e in audit:
            body += (f"<tr><td>{esc(fmt_ts(e.ts))}</td><td>{esc(e.actor)}</td>"
                     f"<td>{esc(e.action)}</td><td>{esc(e.target)}</td>"
                     f"<td>{esc(e.detail)}</td></tr>")
        body += "</tbody></table>"
        body += password_form("/admin/password", s.csrf, "en", totp=True)
        return body

    @app.post("/admin/password")
    @guarded("admin")
    async def admin_password(request, s, me, form) -> Response:
        await own_password(s, me, form)
        return redirect("/admin")

    @app.post("/admin/accounts")
    @guarded("admin")
    async def admin_accounts(request, s, me, form) -> Response:
        account_id, action = form.get("account_id", ""), form.get("action", "")
        if action == "approve":
            await portal.approve(me, account_id)
            s.flash = {"ok": "Account approved."}
        elif action == "disable":
            n = await portal.disable(me, account_id)
            s.flash = {"ok": f"Account disabled; {n} home(s) revoked."}
        elif action == "reset_password":
            password = await portal.reset_password(me, account_id)
            s.flash = {"ok": f"New password (shown once, pass it on safely): {password}"}
        elif action == "enable":
            await portal.enable(me, account_id)
            s.flash = {"ok": "Account enabled."}
        else:
            s.flash = {"error": "not_found"}
        return redirect("/admin")

    @app.post("/admin/minis/revoke")
    @guarded("admin")
    async def admin_mini_revoke(request, s, me, form) -> Response:
        ok = await portal.service.revoke_mini(form.get("mini_id", ""), actor=portal.actor(me))
        s.flash = {"ok": "Home revoked; its tunnel is closed."} if ok else {"error": "not_found"}
        return redirect("/admin")

    @app.post("/admin/invites")
    @guarded("admin")
    async def admin_invite_create(request, s, me, form) -> Response:
        hours = form.get("hours", "")
        try:
            code, _ = await portal.service.create_invite(
                form.get("note", ""), int(hours) if hours.isdigit() else None,
                actor=portal.actor(me))
        except ValueError:
            s.flash = {"error": "bad_request"}
        else:
            s.flash = {"code": code}
        return redirect("/admin")

    @app.post("/admin/invites/revoke")
    @guarded("admin")
    async def admin_invite_revoke(request, s, me, form) -> Response:
        target = form.get("id", "")
        try:
            ok = await portal.service.revoke_invite(target, actor=portal.actor(me))
        except ValueError:
            ok = False
        s.flash = {"ok": "Invite revoked."} if ok else {"error": "not_found"}
        return redirect("/admin")
