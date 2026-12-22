"""Exercise the browser and the Mini on the public app, without contacting Tibber."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest

from .test_push import Env

PATH = "/v1/tibber"
URL = "https://relay.example.test" + PATH
START = {"action": "start", "client_id": "test", "challenge": "x" * 43}


def confirm(env, session, first):
    proof = re.search('name="confirm" value="([a-zA-Z0-9_-]+)"', first.text)[1]
    form = {"state": session["state"], "confirm": proof}
    assert session["check"] in first.text

    def submit(values):
        return env.client.post(URL + "/confirm", data=values, follow_redirects=False)

    assert not submit({**form, "confirm": "x" * 43}).is_redirect
    approved = submit(form)
    assert approved.status_code == 303
    assert not submit(form).is_redirect
    return approved.headers["location"]


def test_mini_and_browser_bound_single_delivery(cfg, store):
    env = Env(cfg, store)
    sender, other = env.enroll(), env.enroll()
    assert env.client.post(PATH, json=START).status_code >= 400
    session = env.call(sender, "POST", PATH, START).json()
    poll = {"action": "poll", "state": session["state"]}

    def visit(path, data):
        return env.client.get(URL + path, params=data, follow_redirects=False)

    assert not visit("/start", {**session, "ticket": "wrong"}).is_redirect
    first = visit("/start", session)
    assert 'name="confirm"' not in visit("/start", session).text
    assert (
        visit("/return", {"state": session["state"], "code": "premature"}).headers["location"]
        == PATH + "/failed"
    )
    assert "Secure" in first.headers["set-cookie"] and "HttpOnly" in first.headers["set-cookie"]
    url = urlsplit(confirm(env, session, first))
    assert url.hostname == "thewall.tibber.com"
    params = parse_qs(url.query)
    assert params["redirect_uri"] == [URL + "/return"]
    assert set(params["scope"][0].split()) == {
        "openid",
        "profile",
        "email",
        "offline_access",
        "data-api-user-read",
        "data-api-homes-read",
        "data-api-vehicles-read",
    }
    assert params["code_challenge"] == [START["challenge"]]
    assert params["code_challenge_method"] == ["S256"] and "ticket" not in params
    query = {"state": session["state"], "code": "private-code"}
    assert visit("/return", {**query, "state": "other"}).headers["location"] == PATH + "/failed"
    assert (
        visit("/return", {**query, "code": ["one", "two"]}).headers["location"] == PATH + "/failed"
    )
    assert env.call(sender, "POST", PATH, poll).json() == {"waiting": True}
    reply = visit("/return", query)
    assert reply.headers["location"] == PATH + "/done"
    assert reply.headers["cache-control"] == "no-store"
    assert reply.headers["referrer-policy"] == "no-referrer"
    assert visit("/return", query).headers["location"] == PATH + "/failed"
    assert env.call(other, "POST", PATH, poll).status_code == 410
    assert env.call(sender, "POST", PATH, poll).json() == {"code": "private-code"}
    assert env.call(sender, "POST", PATH, poll).status_code == 410


@pytest.mark.parametrize("reason", ["cancel", "denied", "missing_cookie", "timeout", "late_pickup"])
def test_failed_handoff(cfg, store, reason):
    env = Env(cfg, store)
    mini = env.enroll()
    session = env.call(mini, "POST", PATH, START).json()
    poll = {"action": "poll", "state": session["state"]}
    confirm(env, session, env.client.get(URL + "/start", params=session, follow_redirects=False))
    if reason == "timeout":
        env.clock.t += 601
    if reason == "cancel":
        env.call(mini, "POST", PATH, {**poll, "action": "cancel"})
    if reason == "missing_cookie":
        env.client.cookies.clear()
    result = {"error": "access_denied"} if reason == "denied" else {"code": "secret"}
    env.client.get(
        URL + "/return", params={"state": session["state"], **result}, follow_redirects=False
    )
    if reason == "late_pickup":
        env.clock.t += 121
    reply = env.call(mini, "POST", PATH, poll, ts=int(env.clock()))
    if reason == "missing_cookie":
        assert reply.json() == {"waiting": True}
    elif reason == "denied":
        assert reply.json() == {"denied": True}
    else:
        assert reply.status_code == 410


def test_invalid_start_and_rate_limit(cfg, store):
    env = Env(cfg, store)
    mini = env.enroll()
    for change in ({"client_id": "unexpected&redirect_uri=x"}, {"challenge": "short"}):
        assert env.call(mini, "POST", PATH, {**START, **change}).status_code == 400
    for _ in range(10):
        assert env.call(mini, "POST", PATH, START).is_success
    assert env.call(mini, "POST", PATH, START).status_code == 429


def test_retry_delivery_only_with_original_mini_and_receipt(cfg, store):
    env = Env(cfg, store)
    mini, other = env.enroll(), env.enroll()
    session = env.call(mini, "POST", PATH, START).json()
    confirm(env, session, env.client.get(URL + "/start", params=session, follow_redirects=False))
    env.client.get(URL + "/return", params={"state": session["state"], "code": "private"})
    poll = {"action": "poll", "state": session["state"], "receipt": "r" * 43}
    reply = env.call(mini, "POST", PATH, poll)
    assert reply.json() == {"code": "private"} and reply.headers["cache-control"] == "no-store"
    assert env.call(other, "POST", PATH, poll).status_code == 410
    assert env.call(mini, "POST", PATH, {**poll, "receipt": "x" * 43}).status_code == 410
    assert env.call(mini, "POST", PATH, poll).json() == reply.json()
    assert env.call(mini, "POST", PATH, {**poll, "action": "cancel"}).is_success
    assert env.call(mini, "POST", PATH, poll).status_code == 410
