"""The web portal: self sign-up, household accounts and the admin portal."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from ems_relay.api import public_app
from ems_relay.config import RelayConfig
from ems_relay.portal import auth
from ems_relay.portal.accounts import Portal
from ems_relay.service import RelayService

from .conftest import MiniKey, run

ORIGIN = "https://relay.example.test"
SETUP = "s" * 40
PASSWORD = "correct horse battery"


def make_app(cfg, store, **over):
    cfg = RelayConfig(**{**cfg.__dict__, "admin_setup_token": SETUP, **over})
    service = RelayService(cfg, store)
    portal = Portal(service)
    return service, portal, public_app(service, portal)


@pytest.fixture
def env(cfg, store):
    service, portal, app = make_app(cfg, store)
    return service, portal, app


def client(app) -> TestClient:
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN},
                      follow_redirects=False)


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def shown_code(html: str) -> str:
    """The once-shown code: a read-only field on the account and admin pages."""
    return re.search(r'<input class="code" type="text" readonly value="([A-Za-z0-9_-]+)"',
                     html).group(1)


def signup(c, email="anna@example.test", password=PASSWORD, **extra):
    return c.post("/signup", data={"email": email, "name": "Anna", "password": password,
                                   "password2": password, **extra})


def login(c, email="anna@example.test", password=PASSWORD):
    return c.post("/login", data={"email": email, "password": password})


def make_admin(portal) -> tuple[str, str]:
    secret = auth.new_totp_secret()
    run(portal.create_admin("root@example.test", PASSWORD, secret))
    return "root@example.test", secret


def admin_login(c, portal, secret, now=None):
    code = auth.totp_now(secret, now)
    return c.post("/admin/login", data={"email": "root@example.test", "password": PASSWORD,
                                        "code": code})


# primitives ----------------------------------------------------------------------------------

def test_password_hash_and_totp():
    h = auth.hash_password(PASSWORD)
    assert h.startswith("scrypt$") and PASSWORD not in h
    assert auth.verify_password(PASSWORD, h)
    assert not auth.verify_password("wrong password!", h)
    assert not auth.verify_password(PASSWORD, "garbage")
    # RFC 6238 test vector (SHA-1, 8 digits → last 6 of 94287082 at t=59)
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert auth.totp_now(secret, 59) == "287082"
    assert auth.totp_match(secret, "287082", now=59 + 30) is not None  # one step of drift
    assert auth.totp_match(secret, "287082", now=59 + 95) is None
    assert auth.totp_match(secret, "abc", now=59) is None


def test_sessions_expire():
    now = [1000.0]
    s = auth.Sessions(clock=lambda: now[0])
    a = s.create("acc", "admin")
    assert s.get(a.token) is a
    now[0] += 31 * 60  # admin idle timeout is 30 min
    assert s.get(a.token) is None
    u = s.create("acc", "user")
    now[0] += 6 * 86400
    assert s.get(u.token) is u
    s.drop_account("acc")
    assert s.get(u.token) is None


# sign-up -----------------------------------------------------------------------------------

def test_signup_needs_approval_then_codes_enrol_a_home(env):
    service, portal, app = env
    c = client(app)
    r = signup(c)
    assert r.status_code == 201 and "approved" in r.text
    assert login(c).status_code == 303
    page = c.get("/account")
    assert "waiting for approval" in page.text and "/account/codes" not in page.text
    # a pending account can't make a code, even by posting directly
    c.post("/account/codes", data={"csrf": csrf_of(page.text)})
    assert "not approved" in c.get("/account").text

    account = run(service.store.get_account_by_email("anna@example.test"))
    _, admin_secret = make_admin(portal)
    run(portal.approve(run(service.store.get_account_by_email("root@example.test")),
                       account.account_id))

    page = c.get("/account")
    r = c.post("/account/codes", data={"csrf": csrf_of(page.text)})
    assert r.status_code == 303 and r.headers["location"] == "/account"
    page = c.get("/account")
    code = shown_code(page.text)
    assert "Settings → Remote access" in page.text
    assert code not in c.get("/account").text  # shown once

    mini = MiniKey()
    enrolled = c.post("/v1/enroll", json=mini.enroll_body(code))
    assert enrolled.status_code == 201
    mini_id = enrolled.json()["mini_id"]
    page = c.get("/account")
    assert f"{mini_id}.home.example.test" in page.text and "offline" in page.text

    # remove the home: the Mini is revoked
    r = c.post("/account/homes/remove", data={"csrf": csrf_of(page.text), "mini_id": mini_id})
    assert r.status_code == 303
    assert not run(service.store.get_mini(mini_id)).active


def test_signup_open_mode_and_limit(cfg, store):
    service, portal, app = make_app(cfg, store, signup_mode="open", minis_per_account=1)
    c = client(app)
    assert "ready" in signup(c).text
    login(c)
    page = c.get("/account")
    c.post("/account/codes", data={"csrf": csrf_of(page.text)})
    page = c.get("/account")
    assert "/account/codes\"" not in page.text  # the button is gone at the limit
    c.post("/account/codes", data={"csrf": csrf_of(page.text)})
    assert "reached the number of homes" in c.get("/account").text
    # revoke the open code: room again
    inv = run(store.list_invites())[0]
    page = c.get("/account")
    c.post("/account/codes/revoke", data={"csrf": csrf_of(page.text), "id": inv.code_hash})
    assert not run(store.list_invites())[0].usable(service.clock())


def test_signup_off_and_validation(cfg, store):
    _, _, app = make_app(cfg, store, signup_mode="off")
    c = client(app)
    assert c.get("/signup").status_code == 404
    assert signup(c).status_code == 400
    _, _, app = make_app(cfg, store)
    c = client(app)
    assert signup(c, email="not-an-address").status_code == 400
    assert signup(c, password="short").status_code == 400
    r = c.post("/signup", data={"email": "a@example.test", "password": PASSWORD,
                                "password2": PASSWORD + "x"})
    assert r.status_code == 400 and "differ" in r.text


def test_duplicate_signup_looks_the_same(env):
    service, _, app = env
    c = client(app)
    first, second = signup(c), signup(c, password="another password here")
    assert first.status_code == second.status_code == 201
    assert first.text == second.text
    assert len(run(service.store.list_accounts())) == 1


def test_dutch_pages(env):
    _, _, app = env
    c = client(app)
    r = c.get("/signup", headers={"Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8"})
    assert 'lang="nl"' in r.text and "Account aanmaken" in r.text


def test_names_are_escaped(env):
    service, portal, app = env
    _, secret = make_admin(portal)
    run(portal.signup("evil@example.test", PASSWORD, "<script>alert(1)</script>", "1.2.3.4"))
    a = client(app)
    admin_login(a, portal, secret)
    page = a.get("/admin").text
    assert "<script>" not in page and "&lt;script&gt;" in page


# login and protection ------------------------------------------------------------------------

def test_login_lockout_and_uniform_errors(cfg, store):
    service, portal, app = make_app(cfg, store, signup_mode="open")
    c = client(app)
    signup(c)
    unknown = login(c, email="nobody@example.test")
    wrong = login(c, password="wrong password!!")
    assert unknown.status_code == wrong.status_code == 401
    assert "E-mail address or password is wrong" in unknown.text
    for _ in range(4):
        login(c, password="wrong password!!")
    r = login(c)  # 5 failures for this address: locked, even with the right password
    assert r.status_code == 429


def test_posts_need_same_origin_and_csrf(cfg, store):
    service, portal, app = make_app(cfg, store, signup_mode="open")
    c = client(app)
    r = TestClient(app, base_url=ORIGIN).post("/signup", data={"email": "a@example.test"})
    assert r.status_code == 400  # no Origin
    r = c.post("/signup", data={"email": "a@example.test"}, headers={"Origin": "https://evil"})
    assert r.status_code == 400
    # "Origin: null" (a referrer policy or privacy setting hid it): Sec-Fetch-Site decides.
    r = c.post("/signup", data={"email": "a@example.test"},
               headers={"Origin": "null", "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 400
    r = c.post("/signup", data={"email": "a@example.test"}, headers={"Origin": "null"})
    assert r.status_code == 400  # no Sec-Fetch-Site either
    r = c.post("/signup", data={"email": "nul@example.test", "name": "Nul", "password": PASSWORD,
                                "password2": PASSWORD},
               headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 201
    assert run(store.get_account_by_email("nul@example.test")) is not None
    signup(c)
    login(c)
    assert c.post("/account/codes", data={"csrf": "forged"}).status_code == 400
    assert c.post("/account/codes", data={}).status_code == 400
    assert run(store.list_invites()) == []


def test_pages_have_strict_headers(env):
    _, _, app = env
    r = client(app).get("/")
    csp = r.headers["content-security-policy"]
    assert "script-src" not in csp and "default-src 'none'" in csp and "style-src 'self'" in csp
    assert r.headers["cache-control"] == "no-store"
    # Not "no-referrer": that makes browsers send "Origin: null" on every form post.
    assert r.headers["referrer-policy"] == "same-origin"
    assert client(app).get("/static/relay.css").headers["content-type"].startswith("text/css")


def test_session_cookie_flags(cfg, store):
    _, _, app = make_app(cfg, store, signup_mode="open")
    c = client(app)
    signup(c)
    cookie = login(c).headers["set-cookie"]
    assert cookie.startswith("__Host-relay_session=")
    for flag in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"):
        assert flag.lower() in cookie.lower()


# admin -------------------------------------------------------------------------------------

def test_first_admin_setup_with_token_and_totp(env):
    service, portal, app = env
    c = client(app)
    assert c.get("/admin/login").headers["location"] == "/admin/setup"
    page = c.get("/admin/setup")
    secret = re.search(r'name="secret" value="([A-Z2-7]+)"', page.text).group(1)
    form = {"secret": secret, "email": "root@example.test", "password": PASSWORD,
            "password2": PASSWORD, "code": auth.totp_now(secret)}
    assert c.post("/admin/setup", data={**form, "token": "x" * 40}).status_code == 400
    assert c.post("/admin/setup", data={**form, "token": SETUP,
                                        "code": "000000"}).status_code == 400
    r = c.post("/admin/setup", data={**form, "token": SETUP})
    assert r.status_code == 303
    # closed for good once an admin exists
    assert c.get("/admin/setup").status_code == 404
    assert c.post("/admin/setup", data={**form, "token": SETUP}).status_code == 404
    # password alone is not enough; the TOTP code works once
    no_code = c.post("/admin/login", data={"email": "root@example.test", "password": PASSWORD})
    assert no_code.status_code == 401
    assert admin_login(c, portal, secret).status_code == 303
    assert "Relay admin" in c.get("/admin").text
    again = client(app)
    assert admin_login(again, portal, secret).status_code == 401  # replayed code


def test_setup_without_token_is_off(cfg, store):
    _, _, app = make_app(cfg, store, admin_setup_token="")
    assert client(app).get("/admin/setup").status_code == 404


def test_admin_approves_disables_and_revokes(env):
    service, portal, app = env
    _, secret = make_admin(portal)
    user = client(app)
    signup(user)
    login(user)
    a = client(app)
    admin_login(a, portal, secret)
    page = a.get("/admin").text
    assert "anna@example.test" in page and "Waiting for approval (1)" in page
    account = run(service.store.get_account_by_email("anna@example.test"))
    a.post("/admin/accounts", data={"csrf": csrf_of(page), "account_id": account.account_id,
                                    "action": "approve"})
    assert run(service.store.get_account(account.account_id)).status == "active"

    # the household enrols a home, then the admin disables the account
    upage = user.get("/account")
    user.post("/account/codes", data={"csrf": csrf_of(upage.text)})
    code = shown_code(user.get("/account").text)
    mini_id = client(app).post("/v1/enroll", json=MiniKey().enroll_body(code)).json()["mini_id"]
    user.post("/account/codes", data={"csrf": csrf_of(user.get("/account").text)})  # open code
    assert mini_id in a.get("/admin/homes").text
    page = a.get("/admin/accounts").text
    r = a.post("/admin/accounts", data={"csrf": csrf_of(page), "account_id": account.account_id,
                                        "action": "disable", "back": "/admin/accounts"})
    assert r.status_code == 303 and r.headers["location"] == "/admin/accounts"
    assert "1 home(s) revoked" in a.get("/admin/accounts").text
    assert not run(service.store.get_mini(mini_id)).active
    assert not any(i.usable(service.clock()) for i in run(service.store.list_invites()))
    assert user.get("/account").headers["location"] == "/login"  # signed out
    assert login(user).status_code == 401 and "disabled" in login(user).text

    # an admin can't use the household pages and vice versa
    assert a.get("/account").status_code == 303
    assert user.get("/admin").status_code == 303


def test_admin_invites_and_password_reset(env):
    service, portal, app = env
    _, secret = make_admin(portal)
    run(portal.signup("anna@example.test", PASSWORD, "", "1.2.3.4"))
    a = client(app)
    admin_login(a, portal, secret)
    page = a.get("/admin").text
    a.post("/admin/invites", data={"csrf": csrf_of(page), "note": "for Bob", "hours": "48"})
    page = a.get("/admin").text
    assert "New invite code" in page and len(shown_code(page)) > 20
    page = a.get("/admin/invites").text
    assert "for Bob" in page
    inv = run(service.store.list_invites())[0]
    a.post("/admin/invites/revoke", data={"csrf": csrf_of(page), "id": inv.code_hash})
    assert run(service.store.list_invites())[0].revoked_at is not None

    account = run(service.store.get_account_by_email("anna@example.test"))
    page = a.get("/admin").text
    a.post("/admin/accounts", data={"csrf": csrf_of(page), "account_id": account.account_id,
                                    "action": "reset_password"})
    shown = a.get("/admin").text
    assert "New password for anna@example.test" in shown
    assert login(client(app), password=shown_code(shown)).status_code == 303


def test_admin_changes_own_password_with_code(env):
    import time
    _, portal, app = env
    _, secret = make_admin(portal)
    now = [time.time()]
    portal.clock = lambda: now[0]  # each TOTP code works once: step the clock per code

    def step() -> float:
        now[0] += auth.TOTP_STEP
        return now[0]

    def code() -> str:
        return auth.totp_now(secret, step())

    a, other = client(app), client(app)
    assert admin_login(a, portal, secret, now[0]).status_code == 303
    assert admin_login(other, portal, secret, step()).status_code == 303  # a second session
    page = a.get("/admin/settings").text
    assert 'action="/admin/password"' in page
    assert 'name="new2"' in page and 'name="code"' in page.split('action="/admin/password"')[1]
    new = "a brand new passphrase"

    def change(old, new1, new2, totp):
        a.post("/admin/password", data={"csrf": csrf_of(a.get("/admin").text), "old": old,
                                        "new": new1, "new2": new2, "code": totp})
        return a.get("/admin/settings").text

    wrong = "The current password or the authenticator code is wrong."
    assert wrong in change("wrong password!!", new, new, code())
    assert wrong in change(PASSWORD, new, new, "000000")
    assert "The two passwords differ." in change(PASSWORD, new, new + "x", code())
    assert "at least 12 characters" in change(PASSWORD, "short", "short", code())
    assert "Password changed." in change(PASSWORD, new, new, code())
    assert a.get("/admin").status_code == 200  # this session stays
    assert other.get("/admin").status_code == 303  # the other one ended
    assert run(portal.store.list_audit(5))[0].action == "account.password_changed"
    stored = run(portal.store.get_account_by_email("root@example.test")).password_hash
    assert auth.verify_password(new, stored) and not auth.verify_password(PASSWORD, stored)
    assert admin_login(client(app), portal, secret, step()).status_code == 401  # old password
    r = client(app).post("/admin/login", data={"email": "root@example.test", "password": new,
                                               "code": code()})
    assert r.status_code == 303


def test_admin_password_change_is_throttled(env):
    _, portal, app = env
    _, secret = make_admin(portal)
    a = client(app)
    admin_login(a, portal, secret)
    for _ in range(6):  # five wrong, then the sixth is refused
        a.post("/admin/password", data={"csrf": csrf_of(a.get("/admin").text),
                                        "old": "wrong password!!", "new": "a brand new one!",
                                        "new2": "a brand new one!", "code": "000000"})
    assert "Too many attempts" in a.get("/admin").text
    stored = run(portal.store.get_account_by_email("root@example.test")).password_hash
    assert auth.verify_password(PASSWORD, stored)
    # without the CSRF token the form is refused outright
    r = a.post("/admin/password", data={"old": PASSWORD, "new": "x" * 20, "new2": "x" * 20})
    assert r.status_code == 400


def test_household_changes_own_password(cfg, store):
    _, portal, app = make_app(cfg, store, signup_mode="open")
    c, other = client(app), client(app)
    signup(c)
    login(c)
    login(other)
    new = "a brand new passphrase"

    def change(old, new1, new2):
        c.post("/account/password", data={"csrf": csrf_of(c.get("/account").text), "old": old,
                                          "new": new1, "new2": new2})
        return c.get("/account").text

    assert "The two passwords differ." in change(PASSWORD, new, "other passphrase")
    c.headers["Accept-Language"] = "nl"
    assert "De twee wachtwoorden verschillen." in change(PASSWORD, new, "other passphrase")
    assert "Het huidige wachtwoord klopt niet." in change("wrong password!!", new, new)
    assert "Wachtwoord gewijzigd." in change(PASSWORD, new, new)
    assert c.get("/account").status_code == 200  # this session stays
    assert other.get("/account").status_code == 303  # the other one ended
    assert login(client(app)).status_code == 401  # the old password
    assert login(client(app), password=new).status_code == 303


def test_household_password_change_is_throttled(cfg, store):
    _, portal, app = make_app(cfg, store, signup_mode="open")
    c = client(app)
    signup(c)
    login(c)
    new = "a brand new passphrase"
    for _ in range(5):  # a stolen session cannot guess the current password
        c.post("/account/password", data={"csrf": csrf_of(c.get("/account").text),
                                          "old": "wrong password!!", "new": new, "new2": new})
    c.post("/account/password", data={"csrf": csrf_of(c.get("/account").text),
                                      "old": PASSWORD, "new": new, "new2": new})
    assert "Too many attempts" in c.get("/account").text
    stored = run(portal.store.get_account_by_email("anna@example.test")).password_hash
    assert auth.verify_password(PASSWORD, stored)  # unchanged


def test_admin_ip_allowlist(cfg, store):
    import ipaddress

    _, portal, app = make_app(cfg, store,
                              admin_allow=(ipaddress.ip_network("10.0.0.0/8"),))
    c = client(app)
    assert c.get("/admin").status_code == 404
    assert c.get("/admin/login").status_code == 404
    assert c.get("/signup").status_code == 200  # the household pages stay public


def test_admin_pages_reject_and_return(env):
    service, portal, app = env
    _, secret = make_admin(portal)
    run(portal.signup("anna@example.test", PASSWORD, "Anna", "1.2.3.4"))
    run(portal.signup("bob@example.test", PASSWORD, "", "1.2.3.4"))
    a = client(app)
    admin_login(a, portal, secret)
    for path in ("/admin", "/admin/requests", "/admin/accounts", "/admin/homes",
                 "/admin/invites", "/admin/log", "/admin/settings"):
        r = a.get(path)
        assert r.status_code == 200, path
        assert f'href="{path}" aria-current="page"' in r.text
    assert '<span class="count">2</span>' in a.get("/admin").text  # the menu counts requests
    page = a.get("/admin/requests").text
    assert '<details class="confirm"><summary class="danger">Reject</summary>' in page
    assert 'data-l="E-mail"' in page  # labelled cells for the stacked phone layout

    anna = run(service.store.get_account_by_email("anna@example.test"))
    r = a.post("/admin/accounts", data={"csrf": csrf_of(page), "account_id": anna.account_id,
                                        "action": "reject", "back": "/admin/requests"})
    assert r.headers["location"] == "/admin/requests"
    stored = run(service.store.get_account(anna.account_id))
    assert stored.status == "disabled" and stored.approved_at is None  # no new status stored
    assert run(service.store.list_audit(1))[0].action == "account.rejected"
    accounts = a.get("/admin/accounts").text
    assert '<span class="state rejected">rejected</span>' in accounts
    assert ">Approve</button>" in accounts  # a rejected sign-up can still be let in
    # rejecting twice, or an active account, is refused
    a.post("/admin/accounts", data={"csrf": csrf_of(accounts), "account_id": anna.account_id,
                                    "action": "reject"})
    assert "not waiting for approval" in a.get("/admin").text

    # an old open tab: "disable" on a pending sign-up still works, and back is checked
    bob = run(service.store.get_account_by_email("bob@example.test"))
    r = a.post("/admin/accounts", data={"csrf": csrf_of(accounts), "account_id": bob.account_id,
                                        "action": "disable", "back": "https://evil.example/"})
    assert r.headers["location"] == "/admin"
    assert run(service.store.get_account(bob.account_id)).status == "disabled"
    assert "bob@example.test" in a.get("/admin/accounts", params={"q": "bob"}).text
    assert "anna@example.test" not in a.get("/admin/accounts", params={"q": "bob"}).text


def test_account_page_steps_and_confirmed_removal(cfg, store):
    service, portal, app = make_app(cfg, store, signup_mode="open")
    c = client(app)
    signup(c)
    login(c)
    page = c.get("/account").text
    assert '<ol class="steps">' in page and "Make a connection code" in page
    assert c.get("/account/password").status_code == 200
    c.post("/account/codes", data={"csrf": csrf_of(page)})
    code = shown_code(c.get("/account").text)
    mini_id = client(app).post("/v1/enroll", json=MiniKey().enroll_body(code)).json()["mini_id"]
    page = c.get("/account").text
    assert "Never connected yet" in page and "63f6" not in page
    assert '<details class="confirm"><summary class="danger">Remove</summary>' in page
    assert run(service.store.get_mini(mini_id)).active
