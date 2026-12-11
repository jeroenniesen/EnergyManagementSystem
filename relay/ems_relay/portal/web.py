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

# The admin menu, in order. A POST from one of these pages returns to it.
ADMIN_PAGES = (("/admin", "Overview"), ("/admin/requests", "Requests"),
               ("/admin/accounts", "Accounts"), ("/admin/homes", "Homes"),
               ("/admin/invites", "Invites"), ("/admin/log", "Log"),
               ("/admin/settings", "Your login"))
ADMIN_PATHS = frozenset(p for p, _ in ADMIN_PAGES)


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


def code_box(value: str, label: str) -> str:
    """A code shown once: a read-only field, so one tap selects all of it for copying (no
    JavaScript under the CSP)."""
    return (f'<p class="invite"><input class="code" type="text" readonly value="{esc(value)}" '
            f'aria-label="{esc(label)}" size="{max(len(value), 8)}" spellcheck="false" '
            f'autocomplete="off"></p>')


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
                if role == "admin":
                    back = form.get("back", "")
                    return redirect(back if back in ADMIN_PATHS else "/admin")
                return redirect("/account/password" if request.url.path == "/account/password"
                                else "/account")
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
        return (f'<nav><a href="/account">{esc(t("your_home", lg))}</a>'
                f'<a href="/account/password">{esc(t("change_password", lg))}</a>'
                f'{button_form("/logout", csrf, t("logout", lg))}</nav>')

    def steps(lg: str, done: int = 0) -> str:
        """The three steps from account to a connected home; ``done`` of them are ticked."""
        items = ""
        for i, key in enumerate(("step_account", "step_code", "step_paste")):
            cls = "done" if i < done else "current" if i == done else ""
            items += f'<li class="{cls}">{esc(t(key, lg))}</li>'
        return f'<ol class="steps">{items}</ol>'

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
        body = (f'<h1>{esc(t("product", lg))}</h1><p class="lead">{esc(t("intro", lg))}</p>'
                f'<p class="actions">{links}</p><h2>{esc(t("how_title", lg))}</h2>'
                + steps(lg) + f'<p class="muted">{esc(t("needs", lg))}</p>')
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
        greeting = t("hello", lg, name=account.name) if account.name else t("your_home", lg)
        body = f'<h1>{esc(greeting)}</h1><p class="muted">{esc(account.email)}</p>'
        if flash.get("error"):
            body += notice(t(flash["error"], lg), "error")
        if flash.get("ok"):
            body += notice(t(flash["ok"], lg))
        if flash.get("code"):
            body += (f'<section class="code" aria-labelledby="new-code"><h2 id="new-code">'
                     f'{esc(t("new_code", lg))}</h2>' + code_box(flash["code"], t("new_code", lg))
                     + f'<p>{esc(t("new_code_note", lg, h=cfg.invite_ttl_hours))}</p>'
                     + steps(lg, 2) + '</section>')
        if account.status == "pending":
            body += notice(t("pending_note", lg)) + steps(lg, 0)
            return page(t("account", lg), body, lg, nav=user_nav(lg, s.csrf))
        try:
            homes, codes = await portal.homes(account)
        except StoreError:
            return page(t("account", lg), body + notice(t("unavailable", lg), "error"),
                        lg, 503, user_nav(lg, s.csrf))
        body += f'<h2>{esc(t("homes", lg))}</h2>'
        if not homes:
            body += f'<p>{esc(t("no_homes", lg))}</p>'
            if not flash.get("code"):
                body += steps(lg, 2 if codes else 1)
        else:
            body += '<ul class="cards">'
            for n, h in enumerate(homes, 1):
                state = t("online", lg) if h.online else t("offline", lg)
                seen = (f'{esc(t("last_seen", lg))} {esc(fmt_ts(h.last_seen))}' if h.last_seen
                        else esc(t("never_connected", lg)))
                label = t("home_n", lg, n=n) if len(homes) > 1 else t("home", lg)
                body += (f'<li><p><strong>{esc(label)}</strong> <span class="state '
                         f'{"online" if h.online else "offline"}">{esc(state)}</span></p>'
                         f'<p class="muted">{seen}</p>'
                         f'<p class="muted small">{esc(t("address", lg))} '
                         f'<code>{esc(cfg.mini_hostname(h.mini.mini_id))}</code></p>'
                         f'<details class="confirm"><summary class="danger">'
                         f'{esc(t("remove", lg))}</summary>'
                         f'<form method="post" action="/account/homes/remove">'
                         f'{hidden("csrf", s.csrf)}{hidden("mini_id", h.mini.mini_id)}'
                         f'<p>{esc(t("remove_home_note", lg))}</p><button type="submit" '
                         f'class="danger">{esc(t("remove_yes", lg))}</button></form></details>'
                         '</li>')
            body += "</ul>"
        if codes:
            body += f'<h2>{esc(t("codes", lg))}</h2><ul class="list">'
            for inv in codes:
                body += (f'<li>{esc(t("code_made", lg, at=fmt_ts(inv.created_at)))} · '
                         f'{esc(t("expires", lg))} {esc(fmt_ts(inv.expires_at))} '
                         + button_form("/account/codes/revoke", s.csrf, t("revoke", lg),
                                       {"id": inv.code_hash})
                         + "</li>")
            body += f'</ul><p class="muted small">{esc(t("code_lost", lg))}</p>'
        left = cfg.minis_per_account - len(homes) - len(codes)
        if left > 0:
            body += (f'<h2>{esc(t("add_home" if homes else "connect_home", lg))}</h2>'
                     f'<p>{esc(t("make_code_hint", lg))}</p>'
                     + button_form("/account/codes", s.csrf, t("make_code", lg)).replace(
                         'class="inline"', 'class="block"').replace(
                         '<button type="submit">', '<button type="submit" class="primary">'))
        body += f'<p class="muted small">{esc(t("limit_note", lg, n=cfg.minis_per_account))}</p>'
        return page(t("account", lg), body, lg, nav=user_nav(lg, s.csrf))

    @app.get("/account/password")
    async def account_password_page(request: Request) -> Response:
        lg = lang(request)
        got = await signed_in(request, "user")
        if got is None:
            return redirect("/login")
        s, account = got
        flash, s.flash = s.flash, {}
        body = f'<h1>{esc(t("change_password", lg))}</h1><p class="muted">{esc(account.email)}</p>'
        if flash.get("error"):
            body += notice(t(flash["error"], lg), "error")
        if flash.get("ok"):
            body += notice(t(flash["ok"], lg))
        body += password_form("/account/password", s.csrf, lg).split("</h2>", 1)[1]
        return page(t("change_password", lg), body, lg, nav=user_nav(lg, s.csrf))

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
        return redirect("/account/password")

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

    # The admin portal is one page per task, with a menu: an overview with what needs doing, then
    # requests, accounts, homes, invites, the log and your own login. Every POST keeps its route
    # and fields (an open tab from an older version still works) and returns to the page it came
    # from (``back``, checked against ADMIN_PAGES).

    async def admin_counts() -> dict[str, int]:
        accounts = await portal.store.list_accounts()
        return {"requests": sum(a.status == "pending" for a in accounts)}

    def admin_nav(csrf: str, current: str, counts: dict[str, int]) -> str:
        items = ""
        for path, label in ADMIN_PAGES:
            n = counts.get(path.rsplit("/", 1)[-1], 0) if path != "/admin" else 0
            badge = f' <span class="count">{n}</span>' if n else ""
            cur = ' aria-current="page"' if path == current else ""
            items += f'<a href="{path}"{cur}>{esc(label)}{badge}</a>'
        return (f'<nav class="admin" aria-label="Admin">{items}'
                f'{button_form("/logout", csrf, "Log out")}</nav>')

    def admin_flash(flash: dict[str, str]) -> str:
        body = ""
        if flash.get("error"):
            body += notice(t(flash["error"], "en"), "error")
        if flash.get("ok"):
            body += notice(t(flash["ok"], "en"))  # a text key, or a literal message
        if flash.get("code"):
            body += ('<section class="code"><h2>New invite code</h2>'
                     + code_box(flash["code"], "Invite code")
                     + '<p>Shown once. The household pastes it in the EMS at home under '
                       'Settings → Remote access.</p></section>')
        if flash.get("password"):
            body += ('<section class="code"><h2>New password for '
                     f'{esc(flash.get("for", ""))}</h2>'
                     + code_box(flash["password"], "New password")
                     + '<p>Shown once, pass it on safely. Their sessions have ended.</p>'
                       '</section>')
        return body

    def admin_view(handler: Callable[..., Awaitable[str]], path: str, title: str):
        async def view(request: Request) -> Response:
            if not admin_ip_ok(request):
                return Response(status_code=404)
            got = await signed_in(request, "admin")
            if got is None:
                return redirect("/admin/login")
            s, me = got
            flash, s.flash = s.flash, {}
            try:
                counts = await admin_counts()
                body = await handler(request, s, me)
            except StoreError:
                return page("Admin", notice(t("unavailable", "en"), "error"), "en", 503,
                            admin_nav(s.csrf, path, {}))
            return page(f"{title} · Relay admin", admin_flash(flash) + body, "en",
                        nav=admin_nav(s.csrf, path, counts))
        view.__name__ = "admin_" + (path.rsplit("/", 1)[-1] or "overview")
        app.add_api_route(path, view, methods=["GET"])

    def confirm_form(action: str, csrf: str, label: str, question: str,
                     fields: dict[str, str], back: str) -> str:
        """A destructive action behind a second click, without JavaScript."""
        inner = "".join(hidden(k, v) for k, v in {**fields, "back": back}.items())
        return (f'<details class="confirm"><summary class="danger">{esc(label)}</summary>'
                f'<form method="post" action="{esc(action)}">{hidden("csrf", csrf)}{inner}'
                f'<p>{esc(question)}</p><button type="submit" class="danger">'
                f'Yes, {esc(label.lower())}</button></form></details>')

    def back_form(action: str, csrf: str, label: str, fields: dict[str, str], back: str,
                  primary: bool = False) -> str:
        form = button_form(action, csrf, label, {**fields, "back": back})
        return form.replace('<button type="submit">', '<button type="submit" class="primary">') \
            if primary else form

    def search_form(path: str, q: str, placeholder: str) -> str:
        return (f'<form method="get" action="{path}" class="row search" role="search">'
                f'<label for="f-q" class="sr-only">Search</label>'
                f'<input id="f-q" name="q" type="search" value="{esc(q)}" '
                f'placeholder="{esc(placeholder)}"><button type="submit">Search</button></form>')

    def td(label: str, value: str) -> str:
        return f'<td data-l="{esc(label)}">{value}</td>'

    def account_state(a: Account) -> str:
        if a.status == "disabled" and a.approved_at is None:
            return "rejected"
        return a.status

    def pending_rows(pending: list[Account], csrf: str, back: str) -> str:
        if not pending:
            return '<p class="muted">Nobody is waiting.</p>'
        rows = ""
        for a in pending:
            rows += ("<tr>" + td("E-mail", esc(a.email)) + td("Name", esc(a.name) or "-")
                     + td("Signed up", esc(fmt_ts(a.created_at)))
                     + td("Action", back_form("/admin/accounts", csrf, "Approve",
                                              {"account_id": a.account_id, "action": "approve"},
                                              back, primary=True)
                          + confirm_form("/admin/accounts", csrf, "Reject",
                                         f"Turn down {a.email}? They can't log in.",
                                         {"account_id": a.account_id, "action": "reject"}, back))
                     + "</tr>")
        return ('<table class="stack"><thead><tr><th scope="col">E-mail</th>'
                '<th scope="col">Name</th><th scope="col">Signed up</th>'
                f'<th scope="col">Action</th></tr></thead><tbody>{rows}</tbody></table>')

    def matches(q: str, *values: str) -> bool:
        q = q.strip().lower()
        return not q or any(q in (v or "").lower() for v in values)

    async def overview(request: Request, s: auth.Session, me: Account) -> str:
        store = portal.store
        accounts = await store.list_accounts()
        minis = await store.list_minis()
        connected = set(portal.service.hub.connected()) if portal.service.hub else set()
        pending = [a for a in accounts if a.status == "pending"]
        active_minis = [m for m in minis if m.active]
        tiles = [(f"{len(active_minis)}", f"of {cfg.max_minis} homes"),
                 (f"{len(connected)}", "online now"),
                 (f"{sum(a.role == 'user' for a in accounts)}", "household accounts"),
                 (f"{len(pending)}", "waiting for approval")]
        body = "<h1>Overview</h1>"
        body += '<div class="tiles">' + "".join(
            f'<div><b>{esc(n)}</b><span>{esc(label)}</span></div>' for n, label in tiles) + "</div>"
        body += (f'<p class="muted">Sign-up: {esc(cfg.signup_mode)} · '
                 f'{cfg.minis_per_account} homes per account</p>')
        body += f"<h2>Waiting for approval ({len(pending)})</h2>"
        body += pending_rows(pending, s.csrf, "/admin")
        body += ('<h2>Invite a household</h2><p>Make a one-time code for someone without an '
                 'account, or <a href="/admin/invites">see all invite codes</a>.</p>'
                 + invite_form(s.csrf, "/admin"))
        return body

    def invite_form(csrf: str, back: str) -> str:
        return ('<form method="post" action="/admin/invites" class="row">'
                + hidden("csrf", csrf) + hidden("back", back)
                + field("note", "Note (who is it for)", "text", required=False)
                + field("hours", "Valid (hours)", "number", str(cfg.invite_ttl_hours))
                + '<button type="submit" class="primary">Create invite</button></form>')

    async def requests_page(request: Request, s: auth.Session, me: Account) -> str:
        pending = [a for a in await portal.store.list_accounts() if a.status == "pending"]
        return (f"<h1>Requests ({len(pending)})</h1>"
                '<p class="muted">New sign-ups wait here until you approve them.</p>'
                + pending_rows(pending, s.csrf, "/admin/requests"))

    async def accounts_page(request: Request, s: auth.Session, me: Account) -> str:
        q = request.query_params.get("q", "")[:100]
        back = "/admin/accounts"
        accounts = await portal.store.list_accounts()
        owners = await portal.owners()
        minis = {m.mini_id: m for m in await portal.store.list_minis()}
        homes_of: dict[str, int] = {}
        for mini_id, owner in owners.items():
            if mini_id in minis and minis[mini_id].active:
                homes_of[owner.account_id] = homes_of.get(owner.account_id, 0) + 1
        shown = [a for a in accounts if a.status != "pending" and matches(q, a.email, a.name)]
        body = "<h1>Accounts</h1>" + search_form(back, q, "E-mail or name")
        rows = ""
        for a in shown:
            state = account_state(a)
            action = ""
            if a.account_id != me.account_id:
                action = confirm_form("/admin/accounts", s.csrf, "Reset password",
                                      f"Give {a.email} a new password? Their sessions end.",
                                      {"account_id": a.account_id, "action": "reset_password"},
                                      back)
                if a.status == "active":
                    action += confirm_form(
                        "/admin/accounts", s.csrf, "Disable",
                        f"Disable {a.email}? Their homes lose remote access at once and stay "
                        "revoked.", {"account_id": a.account_id, "action": "disable"}, back)
                else:
                    action += back_form("/admin/accounts", s.csrf,
                                        "Approve" if state == "rejected" else "Enable",
                                        {"account_id": a.account_id, "action": "enable"}, back)
            name = f'<br><span class="muted">{esc(a.name)}</span>' if a.name else ""
            rows += ("<tr>" + td("E-mail", esc(a.email) + name) + td("Role", esc(a.role))
                     + td("Status", f'<span class="state {esc(state)}">{esc(state)}</span>')
                     + td("Homes", str(homes_of.get(a.account_id, 0)))
                     + td("Created", esc(fmt_ts(a.created_at))) + td("Action", action) + "</tr>")
        if not shown:
            return body + '<p class="muted">No accounts match.</p>'
        return body + ('<table class="stack"><thead><tr><th scope="col">Account</th>'
                       '<th scope="col">Role</th><th scope="col">Status</th>'
                       '<th scope="col">Homes</th><th scope="col">Created</th>'
                       f'<th scope="col">Action</th></tr></thead><tbody>{rows}</tbody></table>')

    async def homes_page(request: Request, s: auth.Session, me: Account) -> str:
        q = request.query_params.get("q", "")[:100]
        back = "/admin/homes"
        minis = await portal.store.list_minis()
        owners = await portal.owners()
        connected = set(portal.service.hub.connected()) if portal.service.hub else set()
        seen = portal.service.online()
        body = "<h1>Homes</h1>" + search_form(back, q, "Owner, note or home id")
        rows = ""
        for m in sorted(minis, key=lambda m: (not m.active, -m.created_at)):
            owner = owners.get(m.mini_id)
            who = owner.email if owner else (m.note or "-")
            if not matches(q, who, m.mini_id):
                continue
            state = "revoked" if not m.active else \
                "online" if m.mini_id in connected else "offline"
            last = seen.get(m.mini_id) or m.last_seen_at
            action = confirm_form("/admin/minis/revoke", s.csrf, "Revoke",
                                  f"Revoke this home of {who}? Its tunnel closes at once; it "
                                  "needs a new code to come back.", {"mini_id": m.mini_id}, back) \
                if m.active else ""
            rows += ("<tr>" + td("Owner", esc(who))
                     + td("State", f'<span class="state {state}">{state}</span>')
                     + td("Last seen", esc(fmt_ts(last)) if last else "never connected")
                     + td("Enrolled", esc(fmt_ts(m.created_at)))
                     + td("Home id", f"<code>{esc(m.mini_id)}</code>") + td("Action", action)
                     + "</tr>")
        if not rows:
            return body + '<p class="muted">No homes match.</p>'
        return body + ('<table class="stack"><thead><tr><th scope="col">Owner</th>'
                       '<th scope="col">State</th><th scope="col">Last seen</th>'
                       '<th scope="col">Enrolled</th><th scope="col">Home id</th>'
                       f'<th scope="col">Action</th></tr></thead><tbody>{rows}</tbody></table>')

    async def invites_page(request: Request, s: auth.Session, me: Account) -> str:
        back = "/admin/invites"
        invites = await portal.store.list_invites()
        by_account = {a.account_id: a for a in await portal.store.list_accounts()}
        owners = await portal.owners()
        now = portal.clock()
        body = ("<h1>Invite codes</h1><p class=\"muted\">One-time codes a household pastes in its "
                "EMS. Households make their own on their account page; make one here for someone "
                "without an account.</p>" + invite_form(s.csrf, back))
        rows = ""
        for inv in invites[:100]:
            who = by_account[inv.account_id].email if inv.account_id in by_account else inv.note
            if inv.used_at:
                owner = owners.get(inv.used_by or "")
                state = f"used by {owner.email}" if owner else f"used by home {inv.used_by or '?'}"
            else:
                state = "revoked" if inv.revoked_at else \
                    "expired" if now >= inv.expires_at else "open"
            action = confirm_form("/admin/invites/revoke", s.csrf, "Revoke",
                                  "Revoke this code? It can't be used any more.",
                                  {"id": inv.code_hash}, back) if inv.usable(now) else ""
            rows += ("<tr>" + td("For", esc(who or "-")) + td("Made", esc(fmt_ts(inv.created_at)))
                     + td("State", esc(state)) + td("Expires", esc(fmt_ts(inv.expires_at)))
                     + td("Action", action) + "</tr>")
        if not rows:
            return body + '<p class="muted">No invite codes yet.</p>'
        return body + ('<table class="stack"><thead><tr><th scope="col">For</th>'
                       '<th scope="col">Made</th><th scope="col">State</th>'
                       '<th scope="col">Expires</th><th scope="col">Action</th></tr></thead>'
                       f'<tbody>{rows}</tbody></table>')

    async def log_page(request: Request, s: auth.Session, me: Account) -> str:
        audit = await portal.store.list_audit(200)
        rows = "".join("<tr>" + td("When", esc(fmt_ts(e.ts))) + td("Who", esc(e.actor))
                       + td("What", esc(e.action)) + td("Target", esc(e.target))
                       + td("Detail", esc(e.detail)) + "</tr>" for e in audit)
        return ("<h1>Log</h1><p class=\"muted\">The last 200 actions, newest first.</p>"
                '<table class="stack"><thead><tr><th scope="col">When</th><th scope="col">Who</th>'
                '<th scope="col">What</th><th scope="col">Target</th><th scope="col">Detail</th>'
                f"</tr></thead><tbody>{rows}</tbody></table>")

    async def settings_page(request: Request, s: auth.Session, me: Account) -> str:
        return (f'<h1>Your login</h1><p class="muted">{esc(me.email)}</p>'
                + password_form("/admin/password", s.csrf, "en", totp=True))

    admin_view(overview, "/admin", "Overview")
    admin_view(requests_page, "/admin/requests", "Requests")
    admin_view(accounts_page, "/admin/accounts", "Accounts")
    admin_view(homes_page, "/admin/homes", "Homes")
    admin_view(invites_page, "/admin/invites", "Invites")
    admin_view(log_page, "/admin/log", "Log")
    admin_view(settings_page, "/admin/settings", "Your login")

    def go_back(form: dict[str, str]) -> RedirectResponse:
        back = form.get("back", "")
        return redirect(back if back in ADMIN_PATHS else "/admin")

    @app.post("/admin/password")
    @guarded("admin")
    async def admin_password(request, s, me, form) -> Response:
        await own_password(s, me, form)
        return redirect("/admin/settings")

    @app.post("/admin/accounts")
    @guarded("admin")
    async def admin_accounts(request, s, me, form) -> Response:
        account_id, action = form.get("account_id", ""), form.get("action", "")
        if action == "approve":
            await portal.approve(me, account_id)
            s.flash = {"ok": "Account approved."}
        elif action == "reject":
            await portal.reject(me, account_id)
            s.flash = {"ok": "Sign-up rejected."}
        elif action == "disable":
            n = await portal.disable(me, account_id)
            s.flash = {"ok": f"Account disabled; {n} home(s) revoked."}
        elif action == "reset_password":
            target = await portal.store.get_account(account_id)
            password = await portal.reset_password(me, account_id)
            s.flash = {"password": password, "for": target.email if target else ""}
        elif action == "enable":
            await portal.enable(me, account_id)
            s.flash = {"ok": "Account enabled."}
        else:
            s.flash = {"error": "not_found"}
        return go_back(form)

    @app.post("/admin/minis/revoke")
    @guarded("admin")
    async def admin_mini_revoke(request, s, me, form) -> Response:
        ok = await portal.service.revoke_mini(form.get("mini_id", ""), actor=portal.actor(me))
        s.flash = {"ok": "Home revoked; its tunnel is closed."} if ok else {"error": "not_found"}
        return go_back(form)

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
        return go_back(form)

    @app.post("/admin/invites/revoke")
    @guarded("admin")
    async def admin_invite_revoke(request, s, me, form) -> Response:
        target = form.get("id", "")
        try:
            ok = await portal.service.revoke_invite(target, actor=portal.actor(me))
        except ValueError:
            ok = False
        s.flash = {"ok": "Invite revoked."} if ok else {"error": "not_found"}
        return go_back(form)
