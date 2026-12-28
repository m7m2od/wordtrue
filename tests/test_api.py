import io
import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from wordtrue import db, jobs, server
from wordtrue.audio import RATE


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(jobs, "start", lambda: None)
    monkeypatch.setattr(server, "finished", lambda x: 0.0)
    monkeypatch.setattr(server.engine, "transcribe", lambda a, c, *_: [(f"heard {' '.join(t)}".strip(), .9) for t in c])
    with TestClient(server.app, base_url="http://localhost") as c:
        yield c


def wav(seconds=1.0, rate=RATE):
    out = io.BytesIO()
    sf.write(out, .2 * np.sin(np.arange(int(seconds * rate)) * .2), rate, format="WAV")
    return out.getvalue()


def run_next():
    """Run one queued job without the worker thread."""
    job = db.one("SELECT * FROM jobs WHERE status='queued'")
    return jobs.WORK[job["kind"]](job, lambda **p: db.update("jobs", job["id"], progress=p))


def test_import_review_benchmark(client):
    ds = client.post("/api/datasets", json={"name": "a", "catalogue": ["Lorvex", " Lorvex ", ""]}).json()["id"]
    assert client.post("/api/datasets", json={"name": "a"}).status_code == 409
    files = [("files", ("1.wav", wav())), ("files", ("2.wav", wav(rate=8000))), ("files", ("t.csv", b"file,transcript\n1.wav,heard lorvex\n"))]
    r = client.post(f"/api/datasets/{ds}/clips", files=files, data={"split": "test"}).json()
    assert r == {"imported": 2, "with_transcript": 1}
    assert client.post(f"/api/datasets/{ds}/clips", files=[("files", ("x.wav", b"no"))]).status_code == 422

    client.post("/api/label", json={"dataset_id": ds})
    assert run_next() == {"labelled": 1}
    db.run("DELETE FROM jobs")
    todo = client.get(f"/api/datasets/{ds}/clips?status=review").json()["clips"]
    assert len(todo) == 1 and todo[0]["draft"] == "heard" and abs(todo[0]["seconds"] - 1) < .01
    client.put(f"/api/clips/{todo[0]['id']}", json={"transcript": "heard lorvex", "context": ["Lorvex", "Norvax"]})

    client.post("/api/benchmarks", json={"name": "b", "dataset_id": ds, "model_ids": ["base"]})
    result = run_next()
    listed, plain = result["runs"]
    assert listed["invented_rate"] == 1.0 and plain["invented_rate"] is None and plain["b_wer"] == 1.0
    assert client.delete(f"/api/clips/{todo[0]['id']}").json() == {"ok": True}
    assert not db.audio_path(todo[0]["id"]).exists()


def test_other_websites_are_refused(client):
    assert client.post("/api/demo", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/overview", headers={"Host": "evil.example"}).status_code == 400


def deploy(client, **kw):
    return client.post("/api/deployments", json={"name": "d", "model_id": "base", "max_terms": 2, **kw}).json()


def test_http_deployment(client):
    d = deploy(client)
    url, good = f"/v1/{d['id']}/transcribe", {"Authorization": f"Bearer {d['key']}"}
    call = lambda headers=good, terms='["Lorvex"]': client.post(url, headers=headers, files={"audio": wav()}, data={"terms": terms})
    assert call().json()["text"] == "heard Lorvex"
    assert call({"Authorization": "Bearer nope"}).status_code == 401 and call({}).status_code == 401
    assert call(terms='["a","b","c"]').status_code == 422 and call(terms="{").status_code == 422
    assert d["key"] not in str(client.get("/api/overview").json())
    client.patch(f"/api/deployments/{d['id']}", json={"active": False})
    assert call().status_code == 409


def test_live_turns_and_consent(client):
    ds = client.post("/api/datasets", json={"name": "live"}).json()["id"]
    d = deploy(client, dataset_id=ds, silence_ms=700)
    tone, quiet = (.2 * np.sin(np.arange(RATE) * .2) * 32767).astype("<i2").tobytes(), bytes(RATE * 2)
    for keep in (False, True):
        with client.websocket_connect(f"ws://localhost/v1/{d['id']}/stream") as ws:
            ws.send_json({"type": "session.start", "key": d["key"], "terms": ["Lorvex"], "keep_audio": keep})
            assert ws.receive_json()["type"] == "session.ready"
            for part in (quiet, tone, quiet):
                ws.send_bytes(part)
            seen = [ws.receive_json()]
            while seen[-1]["type"] != "turn.final":
                seen.append(ws.receive_json())
            assert seen[0]["type"] == "turn.started" and seen[-1]["text"] == "heard Lorvex" and seen[-1]["reason"] == "silence"
        assert client.get(f"/api/datasets/{ds}/clips").json()["total"] == int(keep)


def test_live_errors(client):
    d = deploy(client)
    with client.websocket_connect(f"ws://localhost/v1/{d['id']}/stream") as ws:
        ws.send_json({"type": "session.start", "key": "wrong"})
        assert ws.receive_json()["type"] == "error"
    with client.websocket_connect(f"ws://localhost/v1/{d['id']}/stream") as ws:
        ws.send_json({"type": "session.start", "key": d["key"], "turns": "manual"})
        ws.receive_json()
        ws.send_json({"type": "turn.start", "terms": ["Norvax"]})
        assert ws.receive_json()["type"] == "turn.started"
        ws.send_bytes(bytes(RATE))
        ws.send_json({"type": "turn.end"})
        while (m := ws.receive_json())["type"] != "turn.final":
            pass
        assert m["text"] == "heard Norvax" and m["reason"] == "client"
        ws.send_text("not json")
        assert ws.receive_json()["type"] == "error"


PW = "a long password"


@pytest.fixture
def fast(monkeypatch):
    """Cheap password hashing, and no memory of earlier tries."""
    from wordtrue import auth
    real = auth.hashlib.scrypt
    monkeypatch.setattr(auth.hashlib, "scrypt", lambda *a, **k: real(*a, **{**k, "n": 2, "p": 1}))
    auth.tries.clear()
    yield auth
    auth.tries.clear()


def add(client, email, role):
    r = client.post("/api/people", json={"name": email, "email": email, "role": role})
    assert r.status_code == 200, r.text
    return r.json()


def login(client, email, password=PW):
    client.cookies.clear()
    return client.post("/api/login", json={"email": email, "password": password}).status_code


def test_people_and_roles(client, fast):
    assert client.post("/api/people", json={"name": "x", "email": "x@x.co", "role": "viewer"}).status_code == 422  # first must be admin
    boss = add(client, "boss@x.co", "admin")
    assert client.get("/api/overview").status_code == 200  # nobody can sign in yet, so this computer is still trusted
    assert client.post("/api/join", json={"token": boss["token"], "password": "short"}).status_code == 422
    assert client.post("/api/join", json={"token": boss["token"], "password": PW}).status_code == 200
    assert client.get("/api/session").json()["me"]["role"] == "admin"
    seen, edit = add(client, "seen@x.co", "viewer"), add(client, "edit@x.co", "editor")
    for p in (seen, edit):
        client.post("/api/join", json={"token": p["token"], "password": PW})
    client.cookies.clear()
    assert client.post("/api/join", json={"token": seen["token"], "password": PW}).status_code == 404  # a link works once
    assert client.get("/api/overview").status_code == 401 and client.get("/healthz").status_code == 200
    assert client.get("/").status_code == 200

    assert login(client, "seen@x.co") == 200
    assert client.get("/api/overview").status_code == 200 and client.get("/api/people").status_code == 403
    assert client.post("/api/datasets", json={"name": "no"}).status_code == 403
    assert client.get("/api/models/base/download").status_code == 403
    assert login(client, "EDIT@x.co") == 200
    ds = client.post("/api/datasets", json={"name": "yes"}).json()["id"]
    assert client.delete(f"/api/datasets/{ds}").status_code == 403 and client.get("/api/activity").status_code == 403
    assert client.post("/api/deployments", json={"name": "d", "model_id": "base"}).status_code == 403
    old = client.cookies.get("wordtrue_session")

    assert login(client, "boss@x.co") == 200
    assert client.patch(f"/api/people/{boss['id']}", json={"role": "viewer"}).status_code == 409  # the only admin
    assert client.patch(f"/api/people/{edit['id']}", json={"active": False}).status_code == 200
    log = client.get("/api/activity").json()
    assert log[0]["action"] == "Changed a person" and log[0]["who"] == "boss@x.co"
    assert any(x["action"] == "Created a dataset" and x["who"] == "edit@x.co" for x in log)
    client.cookies.clear()
    client.cookies.set("wordtrue_session", old)
    assert client.get("/api/overview").status_code == 401  # access ended at once
    assert login(client, "edit@x.co") == 401


def test_password_change_and_limits(client, fast):
    client.post("/api/join", json={"token": add(client, "boss@x.co", "admin")["token"], "password": PW})
    old = client.cookies.get("wordtrue_session")
    assert client.post("/api/password", json={"old": "wrong", "new": "another password"}).status_code == 422
    assert client.post("/api/password", json={"old": PW, "new": "another password"}).status_code == 200
    assert client.get("/api/overview").status_code == 200
    client.cookies.clear()
    client.cookies.set("wordtrue_session", old)
    assert client.get("/api/overview").status_code == 401  # other sessions end
    fast.tries.clear()
    codes = [login(client, "boss@x.co", "guess") for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_never_open_to_others_without_sign_in(client, fast, monkeypatch):
    for name in ("WORDTRUE_PASSWORD", "WORDTRUE_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    fast.setup("127.0.0.1")
    with pytest.raises(SystemExit):
        fast.setup("0.0.0.0")
    monkeypatch.setenv("WORDTRUE_PASSWORD", "short")
    with pytest.raises(SystemExit):
        fast.setup("0.0.0.0")
    monkeypatch.setenv("WORDTRUE_PASSWORD", PW)
    fast.setup("0.0.0.0")
    assert login(client, "admin") == 200


def test_company_sign_in(client, fast, monkeypatch):
    import types
    from urllib.parse import parse_qs, urlsplit
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec
    from wordtrue import sso
    ours, theirs = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setenv("WORDTRUE_OIDC_ISSUER", "https://id.test")
    monkeypatch.setenv("WORDTRUE_OIDC_CLIENT_ID", "wordtrue")
    monkeypatch.setattr(sso, "provider", lambda: {"issuer": "https://id.test", "authorization_endpoint": "https://id.test/a", "token_endpoint": "t", "jwks_uri": "k"})
    monkeypatch.setattr(sso, "keys", lambda url: types.SimpleNamespace(get_signing_key_from_jwt=lambda t: types.SimpleNamespace(key=ours.public_key())))
    db.insert("users", id="user_1", name="Boss", email="boss@x.co", role="admin", created=1)

    def go(signer=ours, keep_cookie=True, **change):
        client.cookies.clear()
        asked = parse_qs(urlsplit(client.get("/api/sso/start", follow_redirects=False).headers["location"]).query)
        claims = {"iss": "https://id.test", "aud": "wordtrue", "sub": "1", "iat": time.time(), "exp": time.time() + 60,
                  "nonce": asked["nonce"][0], "email": "Boss@x.co", "email_verified": True, **change}
        monkeypatch.setattr(sso.httpx, "post", lambda *a, **k: types.SimpleNamespace(status_code=200, json=lambda: {"id_token": jwt.encode(claims, signer, "ES256")}))
        if not keep_cookie:
            client.cookies.clear()
        r = client.get("/api/sso/callback", params={"state": asked["state"][0], "code": "c"}, follow_redirects=False)
        return r.headers["location"], client.get("/api/overview").status_code

    assert go() == ("/app/", 200)
    assert go(email="other@x.co") == ("/app/#denied/unknown", 401)
    for bad in ({"signer": theirs}, {"aud": "another app"}, {"iss": "https://evil.test"}, {"nonce": "x"}, {"exp": 1},
                {"email_verified": False}, {"keep_cookie": False}):
        assert go(**bad) == ("/app/#denied/failed", 401), bad


def send(client, d, key=None):
    return client.post(f"/v1/{d['id']}/transcribe", headers={"Authorization": f"Bearer {key or d['key']}"}, files={"audio": wav()})


def test_keys_and_delete(client):
    ds = client.post("/api/datasets", json={"name": "gone"}).json()["id"]
    client.post(f"/api/datasets/{ds}/clips", files=[("files", ("1.wav", wav()))])
    clip = client.get(f"/api/datasets/{ds}/clips").json()["clips"][0]["id"]
    d, other = deploy(client, dataset_id=ds), client.post("/api/deployments", json={"name": "other", "model_id": "base"}).json()
    app = client.post(f"/api/deployments/{d['id']}/keys", json={"name": "phone app", "per_minute": 2}).json()
    assert [send(client, d, app["key"]).status_code for _ in range(3)] == [200, 200, 429]
    assert send(client, d).status_code == 200  # another key has its own limit
    assert send(client, d, other["key"]).status_code == 401  # a key opens one deployment only
    listed = client.get(f"/api/deployments/{d['id']}/keys").json()
    assert [k["name"] for k in listed] == ["First key", "phone app"] and app["key"] not in str(listed)
    client.delete(f"/api/deployments/{d['id']}/keys/{app['key_id']}")
    assert send(client, d, app["key"]).status_code == 401

    assert client.delete(f"/api/datasets/{ds}").status_code == 409  # the deployment still writes to it
    assert client.delete("/api/models/base").status_code == 422
    client.delete(f"/api/deployments/{d['id']}")
    assert send(client, d).status_code == 401
    job = client.post("/api/label", json={"dataset_id": ds}).json()["job_id"]
    assert client.delete(f"/api/datasets/{ds}").status_code == 409  # a job still reads it
    client.post(f"/api/jobs/{job}/cancel")
    assert client.delete(f"/api/datasets/{ds}").json() == {"deleted_clips": 1}
    assert not db.audio_path(clip).exists()


def test_change_model_keeps_the_key(client, monkeypatch):
    db.insert("models", id="model_2", name="new", kind="adapter", created=1)
    d, used = deploy(client), []
    monkeypatch.setattr(server.engine, "transcribe", lambda a, c, lang, adapter: used.append(adapter) or [("x", .9)])
    send(client, d)
    assert client.patch(f"/api/deployments/{d['id']}", json={"model_id": "model_2"}).status_code == 200
    assert send(client, d).status_code == 200 and used[0] is None and used[1].endswith("model_2")
    assert client.get("/api/activity").json()[0]["detail"] == "model: Qwen3-ASR 0.6B to new"
    assert client.delete("/api/models/model_2").status_code == 409


def test_usage_and_alerts(client, monkeypatch):
    from wordtrue import usage
    said, d = [], deploy(client)
    monkeypatch.setattr(usage, "tell", said.append)
    for _ in range(5):
        send(client, d)
    client.post(f"/v1/{d['id']}/transcribe", headers={"Authorization": f"Bearer {d['key']}"}, files={"audio": b"no"})
    usage.check()
    assert not said  # a caller's own mistake is not an alert
    monkeypatch.setattr(server.engine, "transcribe", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        send(client, d)
    r = client.get(f"/api/deployments/{d['id']}/usage?days=1").json()
    assert (r["total"]["ok"], r["total"]["refused"], r["total"]["failed"]) == (5, 1, 1)
    assert sum(b["ok"] for b in r["buckets"]) == 5 and len(r["errors"]) == 2
    usage.check()
    usage.check()
    assert len(said) == 1 and len(client.get("/api/overview").json()["alerts"]) == 1  # one message, not one a minute
    db.run("UPDATE events SET at=at-3600")
    usage.check()
    assert len(said) == 2 and not client.get("/api/overview").json()["alerts"]


def test_old_data_is_upgraded(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(db, "DATA", tmp_path)
    con = sqlite3.connect(tmp_path / "rawi.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE deployments(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, model_id TEXT NOT NULL,
      language TEXT NOT NULL, silence_ms INTEGER NOT NULL, max_terms INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1,
      dataset_id TEXT, key_hash TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0, seconds REAL NOT NULL DEFAULT 0,
      busy_seconds REAL NOT NULL DEFAULT 0, created REAL NOT NULL)""")
    from wordtrue.auth import digest
    con.execute("INSERT INTO deployments VALUES('dep_1','old','base','English',700,50,1,NULL,?,7,1,1,1)", (digest("wordtrue_old"),))
    con.execute("PRAGMA user_version=1")
    con.commit()
    con.close()
    db.init()
    db.init()  # a second start changes nothing
    dep = server.authorise("dep_1", "Bearer wordtrue_old")
    assert dep["calls"] == 7 and dep["alert_ms"] == 2000 and dep["key"]["name"] == "First key"
    assert (tmp_path / "wordtrue-before-v2.db").exists() and not (tmp_path / "rawi.db").exists()


def test_busy(client, monkeypatch):
    d = deploy(client)
    monkeypatch.setattr(server, "MAX_LIVE", 0)
    r = client.post(f"/v1/{d['id']}/transcribe", headers={"Authorization": f"Bearer {d['key']}"}, files={"audio": wav()})
    assert r.status_code == 503
    with client.websocket_connect(f"ws://localhost/v1/{d['id']}/stream") as ws:
        assert ws.receive_json()["type"] == "error"


def test_compare(client):
    d = deploy(client)
    r = client.post(f"/api/deployments/{d['id']}/compare", files={"audio": wav()}, data={"terms": "Lorvex, Norvax"}).json()
    assert r["terms"] == ["Lorvex", "Norvax"] and [x["text"] for x in r["results"]] == ["heard Lorvex Norvax"]
    assert client.get("/api/overview").json()["deployments"][0]["calls"] == 0


def test_calls_that_wait_are_read_together(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from wordtrue.engine import Engine
    e, sizes, go = Engine(), [], threading.Event()

    def fake(audios, contexts, language, adapter):
        go.wait(5)
        sizes.append((len(audios), adapter))
        if any(len(a) == 13 for a in audios):
            raise ValueError("bad clip")
        return [(c[0], .9) for c in contexts]
    monkeypatch.setattr(e, "transcribe", fake)
    ask = lambda i: e.transcribe_live(np.zeros(13 if i == 7 else 100), [str(i)], "English", "b" if i == 5 else "a")
    with ThreadPoolExecutor(12) as pool:
        calls = [pool.submit(ask, i) for i in range(12)]
        while len(e.waiting) < 12:
            time.sleep(.01)
        go.set()
        for i, c in enumerate(calls):  # everybody gets their own answer, and only the bad clip fails
            if i == 7:
                with pytest.raises(ValueError):
                    c.result(5)
            else:
                assert c.result(5) == (str(i), .9)
    assert not e.waiting and max(n for n, _ in sizes) > 1 and (1, "b") in sizes


def test_backup(client, tmp_path, monkeypatch):
    import zipfile
    from wordtrue import backup
    ds = client.post("/api/datasets", json={"name": "b"}).json()["id"]
    client.post(f"/api/datasets/{ds}/clips", files=[("files", ("1.wav", wav()))])
    saved = backup.save(tmp_path / "b.zip")
    names = zipfile.ZipFile(saved).namelist()
    assert "wordtrue.db" in names and sum(n.startswith("audio/") for n in names) == 1 and "session.key" not in names
    with pytest.raises(SystemExit):
        backup.restore(saved)  # there is data here
    monkeypatch.setattr(db, "DATA", tmp_path / "new")
    assert backup.restore(saved) == "1 clips and 1 models"


def test_backup_before_first_wordtrue_start(tmp_path, monkeypatch):
    from wordtrue import backup
    monkeypatch.setattr(db, "DATA", tmp_path / "data")
    db.init()
    db.insert("datasets", id="ds_1", name="calls", language="English", created=1)
    (db.DATA / "wordtrue.db").rename(db.DATA / "rawi.db")

    saved = backup.save(tmp_path / "before.zip")
    assert not (db.DATA / "wordtrue.db").exists()
    db.init()  # The first start must still pick up the old database.
    assert db.one("SELECT name FROM datasets WHERE id='ds_1'") == {"name": "calls"}

    monkeypatch.setattr(db, "DATA", tmp_path / "restored")
    backup.restore(saved)
    assert db.one("SELECT name FROM datasets WHERE id='ds_1'") == {"name": "calls"}


def test_backup_without_database(tmp_path, monkeypatch):
    from wordtrue import backup
    monkeypatch.setattr(db, "DATA", tmp_path)
    with pytest.raises(SystemExit):
        backup.save(tmp_path / "empty.zip")
    assert not list(tmp_path.iterdir())
