"""One real loopback session with synthetic data. No Docker or live Core."""

import base64
import http.client
import threading
from urllib.parse import urlencode

from ems.supervisor import recovery_server as server


def test_recovery_portal(tmp_path, monkeypatch):
    codes, applied = [], []
    state = dict(available=True, idle=True, stopped=True, label="Gestopt")
    monkeypatch.setattr(server, "report", lambda home: state)
    info = dict(version="1.0", created=1, samples=42, settings=2)
    monkeypatch.setattr(server.recovery, "preview", lambda home, path, key: {"info": info})
    monkeypatch.setattr(
        server.recovery,
        "restore",
        lambda home, path, key, approved: applied.append(path.read_bytes()),
    )
    with server.Portal(tmp_path, tmp_path, codes.append) as portal:
        thread = threading.Thread(target=portal.serve_forever)
        thread.start()

        def send(path, origin=portal.origin, body=None, **fields):
            conn = http.client.HTTPConnection(portal.host, timeout=3)
            headers = {"Origin": origin}
            if body is None:
                body = urlencode(fields)
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                headers.update(
                    {"Content-Type": "application/octet-stream", "X-EMS-Session": portal.session}
                )
            conn.request("POST", path, body, headers)
            res = conn.getresponse()
            result = res.read()
            conn.close()
            if res.status == 200:
                assert res.getheader("Cache-Control") == "no-store"
                assert "frame-ancestors 'none'" in res.getheader("Content-Security-Policy")
            return res.status, result

        try:
            code = portal.login
            assert send("/login", origin="https://example.invalid", code=code)[0] == 403
            assert send("/diagnostics")[0] == 403
            assert send("/upload", body=b"fixture")[0] == 403
            assert b"Back-up maken" in send("/login", code=code)[1]
            assert send("/login", code=code)[0] == 403
            session = portal.session
            assert send("/upload", body=b"fixture")[0] == 204
            key = base64.urlsafe_b64encode(bytes(32)).decode()[:-1]
            assert b"HERSTEL" in send("/preview", session=session, key=key)[1]
            confirm = codes[-1].split()[-1]
            assert confirm.encode() not in send("/diagnostics", session=session)[1]
            assert (
                b"Herstel voltooid"
                in send("/apply", session=session, code=confirm, confirm="HERSTEL")[1]
            )
            send("/apply", session=session, code=confirm, confirm="HERSTEL")
            assert applied == [b"fixture"] and not portal.upload.exists()

            def rollback(home, path, key):
                path.write_bytes(b"previous")
                return {"info": dict(info, rollback_at=1), "previous": {"sequence": 1}}

            monkeypatch.setattr(server.recovery, "preview_rollback", rollback)
            assert b"TERUG" in send("/rollback", session=session)[1]
            confirm = codes[-1].split()[-1]
            send("/apply", session=session, code=confirm, confirm="HERSTEL")
            assert applied == [b"fixture"]
            send("/rollback", session=session)
            confirm = codes[-1].split()[-1]
            send("/apply", session=session, code=confirm, confirm="TERUG")
            assert applied == [b"fixture", b"previous"]
            portal.until = 0
            assert send("/diagnostics", session=session)[0] == 403
        finally:
            portal.shutdown()
            thread.join()
