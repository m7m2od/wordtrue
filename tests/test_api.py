import io
import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from rawi import db, jobs, server
from rawi.audio import RATE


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


def test_sign_in(client, monkeypatch):
    from rawi import auth
    monkeypatch.setenv("RAWI_PASSWORD", "a long password")
    auth.failures.clear()
    assert client.get("/api/overview").status_code == 401 and client.delete("/api/clips/x").status_code == 401
    assert client.get("/").status_code == 200 and client.get("/healthz").json()["ok"]
    client.cookies.set("rawi_session", "9999999999.bad")
    assert client.get("/api/overview").status_code == 401
    client.cookies.clear()
    assert client.post("/api/login", json={"password": "a long password"}).status_code == 200
    assert client.get("/api/overview").status_code == 200
    monkeypatch.setenv("RAWI_PASSWORD", "another password")  # a new password ends old sessions
    assert client.get("/api/overview").status_code == 401
    codes = [client.post("/api/login", json={"password": "guess"}).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    auth.failures.clear()


def test_never_open_to_others_without_password(monkeypatch):
    from rawi import auth
    monkeypatch.delenv("RAWI_PASSWORD", raising=False)
    auth.check_settings("127.0.0.1")
    with pytest.raises(SystemExit):
        auth.check_settings("0.0.0.0")


def test_replace_key_and_delete(client):
    ds = client.post("/api/datasets", json={"name": "gone"}).json()["id"]
    client.post(f"/api/datasets/{ds}/clips", files=[("files", ("1.wav", wav()))])
    clip = client.get(f"/api/datasets/{ds}/clips").json()["clips"][0]["id"]
    d = deploy(client, dataset_id=ds)
    call = lambda key: client.post(f"/v1/{d['id']}/transcribe", headers={"Authorization": f"Bearer {key}"}, files={"audio": wav()}).status_code
    new = client.post(f"/api/deployments/{d['id']}/key").json()["key"]
    assert call(d["key"]) == 401 and call(new) == 200
    assert client.delete(f"/api/datasets/{ds}").status_code == 409  # the deployment still writes to it
    assert client.delete("/api/models/base").status_code == 422
    client.delete(f"/api/deployments/{d['id']}")
    assert call(new) == 401
    job = client.post("/api/label", json={"dataset_id": ds}).json()["job_id"]
    assert client.delete(f"/api/datasets/{ds}").status_code == 409  # a job still reads it
    client.post(f"/api/jobs/{job}/cancel")
    assert client.delete(f"/api/datasets/{ds}").json() == {"deleted_clips": 1}
    assert not db.audio_path(clip).exists()


def test_busy(client, monkeypatch):
    d = deploy(client)
    monkeypatch.setattr(server, "MAX_LIVE", 0)
    r = client.post(f"/v1/{d['id']}/transcribe", headers={"Authorization": f"Bearer {d['key']}"}, files={"audio": wav()})
    assert r.status_code == 503
    with client.websocket_connect(f"ws://localhost/v1/{d['id']}/stream") as ws:
        assert ws.receive_json()["type"] == "error"


def test_backup(client, tmp_path):
    import zipfile
    from rawi import backup
    ds = client.post("/api/datasets", json={"name": "b"}).json()["id"]
    client.post(f"/api/datasets/{ds}/clips", files=[("files", ("1.wav", wav()))])
    names = zipfile.ZipFile(backup.save(tmp_path / "b.zip")).namelist()
    assert "rawi.db" in names and sum(n.startswith("audio/") for n in names) == 1 and "session.key" not in names
