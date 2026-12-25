"""Rawi's HTTP and WebSocket API, and the dashboard.

The dashboard uses one password (see auth.py). Each deployment has its own key.
"""
import asyncio
import csv
import hashlib
import hmac
import io
import json
import os
import random
import secrets
import shutil
import sqlite3
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, db, jobs
from .audio import MAX_SECONDS, RATE, BadAudio, TurnDetector, decode
from .contexts import RECIPES, sample
from .demo import save_clip
from .engine import engine, prompt_for
from .turns import finished

MAX_UPLOAD = 25 * 1024 * 1024
MAX_LIVE = int(os.environ.get("RAWI_MAX_LIVE", 16))  # live sockets, and separately file requests, at one time
STATIC = Path(__file__).parent / "static"
HEADERS = {
    "Cache-Control": "no-cache",  # else browsers keep an old dashboard after an update
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
}
busy = {"files": 0, "sockets": 0}


@asynccontextmanager
async def lifespan(_):
    db.init()
    jobs.start()
    yield


app = FastAPI(title="Rawi", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Together these stop other websites from driving the dashboard through the user's browser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", *auth.HOSTS])


def same_origin(headers):
    origin = headers.get("origin")
    return origin is None or urlsplit(origin).netloc == headers.get("host")


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method not in ("GET", "HEAD") and not same_origin(request.headers):
        return JSONResponse({"detail": "Requests from other websites are not allowed."}, 403)
    if request.url.path.startswith("/api/") and request.url.path != "/api/login" and not auth.signed_in(request.cookies.get(auth.COOKIE)):
        return JSONResponse({"detail": "Sign in first."}, 401)
    if "transfer-encoding" in request.headers:
        return JSONResponse({"detail": "Send a Content-Length header with the upload."}, 411)
    if int(request.headers.get("content-length") or 0) > MAX_UPLOAD:
        return JSONResponse({"detail": "Upload is larger than 25 MB. Send fewer files at a time."}, 413)
    response = await call_next(request)
    for name, value in HEADERS.items():
        response.headers.setdefault(name, value)
    return response


@app.exception_handler(sqlite3.IntegrityError)
async def duplicate(_, __):
    return JSONResponse({"detail": "That name is already used. Choose another one."}, 409)


@app.exception_handler(BadAudio)
async def bad_audio(_, e):
    return JSONResponse({"detail": str(e)}, 422)


def need(table, id):
    row = db.one(f"SELECT * FROM {table} WHERE id=?", id)
    if not row:
        raise HTTPException(404, f"There is no {table[:-1]} with the id {id}.")
    return row


def clean_terms(terms):
    out = list(dict.fromkeys(t.strip() for t in terms if t.strip()))
    if len(out) > 2000 or any(len(t) > 100 for t in out):
        raise HTTPException(422, "Use at most 2000 terms, each up to 100 characters.")
    return out


Name = Field(min_length=1, max_length=80)


class LoginIn(BaseModel):
    password: str = Field(max_length=500)


class DatasetIn(BaseModel):
    name: str = Name
    language: str = "English"
    catalogue: list[str] = []


class CatalogueIn(BaseModel):
    catalogue: list[str]


class ReviewIn(BaseModel):
    transcript: str = Field(max_length=5000)
    context: list[str] | None = None
    split: str | None = Field(None, pattern="^(train|test)$")


class LabelIn(BaseModel):
    dataset_id: str
    model_id: str = "base"


class BenchmarkIn(BaseModel):
    name: str = Name
    dataset_id: str
    model_ids: list[str] = Field(min_length=1, max_length=8)


class TrainingIn(BaseModel):
    name: str = Name
    dataset_id: str
    recipe: str = "contextual"
    epochs: int = Field(2, ge=1, le=20)
    lr: float = Field(1e-4, gt=0, le=1e-2)
    seed: int = 0


class ApiModelIn(BaseModel):
    name: str = Name
    url: str = Field(pattern="^https?://")
    model: str = Name
    key_env: str = Field(pattern="^[A-Z][A-Z0-9_]*$")


class DeploymentIn(BaseModel):
    name: str = Name
    model_id: str
    language: str = "English"
    silence_ms: int = Field(1500, ge=200, le=5000)
    max_terms: int = Field(50, ge=0, le=500)
    dataset_id: str | None = None


class DeploymentPatch(BaseModel):
    active: bool


class SampleIn(BaseModel):
    transcript: str = Field(max_length=500)
    catalogue: list[str] = Field(max_length=200)
    count: int = Field(8, ge=1, le=50)


@app.get("/healthz")
def health():
    db.one("SELECT 1")
    return {"ok": True, "model_ready": engine.ready}


@app.post("/api/login")
def login(body: LoginIn, request: Request):
    good = auth.try_password(body.password)
    if good is None:
        raise HTTPException(429, "Too many wrong passwords. Wait one minute.")
    if not good:
        raise HTTPException(401, "That password is wrong.")
    response = JSONResponse({"ok": True})
    response.set_cookie(auth.COOKIE, auth.new_session(), max_age=auth.LIFETIME, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    return response


@app.post("/api/logout")
def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE)
    return response


@app.get("/api/overview")
def overview():
    return {
        "model_ready": engine.ready, "device": engine.device,
        "datasets": db.rows("""SELECT d.*, COUNT(c.id) clips, COALESCE(SUM(c.seconds),0) seconds,
            COALESCE(SUM(c.reviewed),0) reviewed, COALESCE(SUM(c.split='test'),0) test
            FROM datasets d LEFT JOIN clips c ON c.dataset_id=d.id GROUP BY d.id ORDER BY d.created DESC"""),
        "models": db.rows("SELECT * FROM models ORDER BY created"),
        "jobs": db.rows("SELECT * FROM jobs ORDER BY created DESC LIMIT 100"),
        "deployments": db.rows("""SELECT id,name,model_id,language,silence_ms,max_terms,active,dataset_id,calls,seconds,
            busy_seconds,created FROM deployments ORDER BY created DESC"""),
        "recipes": RECIPES, "has_password": bool(auth.password()),
    }


@app.post("/api/demo")
def make_demo():
    if not shutil.which("say"):
        raise HTTPException(422, "The demo voices need macOS. Import your own audio instead.")
    return {"job_id": jobs.submit("demo", "Record demo calls", {})}


@app.post("/api/datasets")
def add_dataset(body: DatasetIn):
    id = db.new_id("ds")
    db.insert("datasets", id=id, name=body.name.strip(), language=body.language,
              catalogue=clean_terms(body.catalogue), created=time.time())
    return {"id": id}


@app.put("/api/datasets/{id}/catalogue")
def set_catalogue(id: str, body: CatalogueIn):
    need("datasets", id)
    db.update("datasets", id, catalogue=clean_terms(body.catalogue))
    return {"ok": True}


def not_in_use(id):
    """Jobs name datasets and models inside their settings, so look there before deleting one."""
    if db.one("SELECT 1 FROM jobs WHERE status IN('queued','running') AND instr(params, ?)", json.dumps(id)):
        raise HTTPException(409, "A job is using this. Wait for it, or cancel it first.")


@app.delete("/api/datasets/{id}")
def delete_dataset(id: str):
    need("datasets", id)
    not_in_use(id)
    if db.one("SELECT 1 FROM deployments WHERE dataset_id=?", id):
        raise HTTPException(409, "A deployment keeps live audio here. Delete that deployment first.")
    gone = db.rows("SELECT id FROM clips WHERE dataset_id=?", id)
    # Old benchmark results hold what callers said, so they go too.
    db.run("DELETE FROM outputs WHERE clip_id IN (SELECT id FROM clips WHERE dataset_id=?)", id)
    db.run("DELETE FROM datasets WHERE id=?", id)
    for c in gone:
        db.audio_path(c["id"]).unlink(missing_ok=True)
    return {"deleted_clips": len(gone)}


@app.get("/api/datasets/{id}/clips")
def clips(id: str, status: str = "", split: str = "", condition: str = "", offset: int = 0, limit: int = 50):
    need("datasets", id)
    where, args = ["dataset_id=?"], [id]
    if status in ("review", "done"):
        where.append(f"reviewed={int(status == 'done')}")
    for column, value in (("split", split), ("condition", condition)):
        if value:
            where.append(f"{column}=?")
            args.append(value)
    sql = " FROM clips WHERE " + " AND ".join(where)
    # Hardest first: drafts the model was least sure about come to the top of the review list.
    return {"total": db.one("SELECT COUNT(*) n" + sql, *args)["n"],
            "clips": db.rows("SELECT *" + sql + " ORDER BY reviewed, confidence IS NULL, confidence, created, id LIMIT ? OFFSET ?",
                             *args, max(1, min(limit, 200)), max(0, offset))}


@app.post("/api/datasets/{id}/clips")
def upload(id: str, files: list[UploadFile] = File(), split: str = Form("train", pattern="^(train|test)$")):
    """Audio files, plus an optional CSV with the columns: file, transcript."""
    need("datasets", id)
    texts, audio = {}, []
    for f in files:
        raw = f.file.read()
        if (f.filename or "").lower().endswith(".csv"):
            try:
                texts |= {r["file"]: r["transcript"] for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))}
            except (KeyError, UnicodeDecodeError) as e:
                raise HTTPException(422, "The CSV needs two columns named file and transcript.") from e
        else:
            try:
                audio.append((f.filename, decode(raw)))
            except BadAudio as e:
                raise HTTPException(422, f"{f.filename}: {e} Nothing was imported.") from e
    for name, x in audio:
        text = (texts.get(name) or "").strip() or None
        save_clip(id, x, split=split, source="upload", speaker=name, transcript=text, reviewed=int(bool(text)))
    return {"imported": len(audio), "with_transcript": sum(bool(texts.get(n)) for n, _ in audio)}


@app.get("/api/clips/{id}/audio")
def clip_audio(id: str):
    need("clips", id)
    return FileResponse(db.audio_path(id), media_type="audio/wav")


@app.put("/api/clips/{id}")
def review(id: str, body: ReviewIn):
    need("clips", id)
    extra = {k: v for k, v in (("split", body.split), ("context", body.context and clean_terms(body.context))) if v is not None}
    db.update("clips", id, transcript=body.transcript.strip(), reviewed=1, **extra)
    return {"ok": True}


@app.delete("/api/clips/{id}")
def delete_clip(id: str):
    need("clips", id)
    db.run("DELETE FROM outputs WHERE clip_id=?", id)
    db.run("DELETE FROM clips WHERE id=?", id)
    db.audio_path(id).unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/label")
def label(body: LabelIn):
    ds = need("datasets", body.dataset_id)
    need("models", body.model_id)
    return {"job_id": jobs.submit("label", f"Draft transcripts for {ds['name']}", body.model_dump())}


@app.post("/api/benchmarks")
def benchmark(body: BenchmarkIn):
    need("datasets", body.dataset_id)
    ids = list(dict.fromkeys(body.model_ids))
    for m in ids:
        need("models", m)
    return {"job_id": jobs.submit("benchmark", body.name, {"dataset_id": body.dataset_id, "model_ids": ids})}


@app.get("/api/benchmarks/{id}/clips")
def benchmark_clips(id: str):
    need("jobs", id)
    found = {}
    for r in db.rows("""SELECT o.*, c.transcript, c.context, c.condition, c.seconds, c.peaks FROM outputs o
                        JOIN clips c ON c.id=o.clip_id WHERE o.job_id=?""", id):
        clip = found.setdefault(r["clip_id"], {k: r[k] for k in ("clip_id", "transcript", "context", "condition", "seconds", "peaks")} | {"outputs": []})
        clip["outputs"].append({k: r[k] for k in ("model_id", "with_context", "text", "metrics")})
    return sorted(found.values(), key=lambda c: -sum(o["metrics"]["errors"] + 5 * o["metrics"]["invented"] for o in c["outputs"]))


@app.post("/api/trainings")
def training(body: TrainingIn):
    need("datasets", body.dataset_id)
    if body.recipe not in RECIPES:
        raise HTTPException(422, f"Choose one of these recipes: {', '.join(RECIPES)}.")
    if db.one("SELECT 1 FROM models WHERE name=?", body.name):
        raise HTTPException(409, "A model with that name exists. Choose another name.")
    return {"job_id": jobs.submit("training", body.name, {**body.model_dump(exclude={"name"}), "mix": RECIPES[body.recipe]})}


@app.get("/api/jobs/{id}")
def job(id: str):
    return need("jobs", id)


@app.post("/api/jobs/{id}/cancel")
def cancel(id: str):
    need("jobs", id)
    if not db.run("UPDATE jobs SET status='cancelled', ended=? WHERE id=? AND status IN('queued','running')", time.time(), id):
        raise HTTPException(409, "This job has already ended.")
    return {"ok": True}


@app.post("/api/models")
def add_api_model(body: ApiModelIn):
    id = db.new_id("model")
    db.insert("models", id=id, name=body.name, kind="api", params=body.model_dump(exclude={"name"}), created=time.time())
    return {"id": id}


@app.delete("/api/models/{id}")
def delete_model(id: str):
    if need("models", id)["kind"] == "base":
        raise HTTPException(422, "The open model is the starting point for all others, so it stays.")
    not_in_use(id)
    if db.one("SELECT 1 FROM deployments WHERE model_id=?", id):
        raise HTTPException(409, "A deployment uses this model. Delete that deployment first.")
    db.run("DELETE FROM models WHERE id=?", id)
    shutil.rmtree(db.DATA / "adapters" / id, ignore_errors=True)
    (db.DATA / "adapters" / f"{id}.zip").unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/models/{id}/download")
def download(id: str):
    model = need("models", id)
    if model["kind"] != "adapter":
        raise HTTPException(422, "Only models you trained can be downloaded.")
    folder = db.DATA / "adapters" / id
    archive = folder.with_suffix(".zip")
    if not archive.exists():
        shutil.make_archive(str(folder), "zip", folder)
    return FileResponse(archive, filename=f"{id}.zip")


@app.post("/api/context-sample")
def context_sample(body: SampleIn):
    rng, out = random.Random(), []
    for _ in range(body.count):
        kind, terms = sample(body.transcript, clean_terms(body.catalogue), RECIPES["contextual"], rng)
        out.append({"kind": kind, "terms": terms, "prompt": prompt_for(terms)})
    return out


def new_key():
    key = "rawi_" + secrets.token_urlsafe(24)
    return key, hashlib.sha256(key.encode()).hexdigest()


@app.post("/api/deployments")
def deploy(body: DeploymentIn):
    if need("models", body.model_id)["kind"] == "api":
        raise HTTPException(422, "Outside services are for comparison only. Deploy the open model or one you trained.")
    if body.dataset_id:
        need("datasets", body.dataset_id)
    (key, key_hash), id = new_key(), db.new_id("dep")
    db.insert("deployments", id=id, key_hash=key_hash, created=time.time(), **body.model_dump())
    return {"id": id, "key": key}


@app.patch("/api/deployments/{id}")
def switch(id: str, body: DeploymentPatch):
    need("deployments", id)
    db.update("deployments", id, active=int(body.active))
    return {"ok": True}


@app.post("/api/deployments/{id}/key")
def replace_key(id: str):
    """The old key stops working at once."""
    need("deployments", id)
    key, key_hash = new_key()
    db.update("deployments", id, key_hash=key_hash)
    return {"id": id, "key": key}


@app.delete("/api/deployments/{id}")
def delete_deployment(id: str):
    need("deployments", id)
    db.run("DELETE FROM deployments WHERE id=?", id)
    return {"ok": True}


# Public API of a deployment

@contextmanager
def slot(kind):
    """Refuse work we cannot do soon, instead of letting callers wait in a long line."""
    if busy[kind] >= MAX_LIVE:
        raise HTTPException(503, "Rawi is busy. Try again in a moment.", {"Retry-After": "2"})
    busy[kind] += 1
    try:
        yield
    finally:
        busy[kind] -= 1


def authorise(deployment_id, header):
    dep = db.one("SELECT * FROM deployments WHERE id=?", deployment_id)
    scheme, _, key = (header or "").partition(" ")
    good = dep and scheme.lower() == "bearer" and hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), dep["key_hash"])
    if not good:
        raise HTTPException(401, "The deployment id or key is wrong.")
    return dep


def check_terms(dep, terms):
    if not isinstance(terms, list) or not all(isinstance(t, str) for t in terms):
        raise HTTPException(422, "terms must be a list of strings.")
    terms = clean_terms(terms)
    if len(terms) > dep["max_terms"]:
        raise HTTPException(422, f"This deployment accepts at most {dep['max_terms']} terms.")
    return terms


def transcribe_live(dep, x, terms, count=True):
    t = time.perf_counter()
    text, sure = engine.transcribe([x], [terms], dep["language"], jobs.adapter_of(need("models", dep["model_id"])))[0]
    took = time.perf_counter() - t
    if count:
        db.run("UPDATE deployments SET calls=calls+1, seconds=seconds+?, busy_seconds=busy_seconds+? WHERE id=?",
               len(x) / RATE, took, dep["id"])
    return {"text": text, "confidence": round(sure, 3), "seconds": round(len(x) / RATE, 2), "took_ms": round(took * 1000)}


@app.post("/v1/{deployment_id}/transcribe")
def transcribe(deployment_id: str, request: Request, audio: UploadFile = File(), terms: str = Form("[]")):
    dep = authorise(deployment_id, request.headers.get("authorization"))
    if not dep["active"]:
        raise HTTPException(409, "This deployment is paused.")
    try:
        parsed = json.loads(terms)
    except ValueError as e:
        raise HTTPException(422, "terms must be a JSON list of strings.") from e
    with slot("files"):
        return transcribe_live(dep, decode(audio.file.read()), check_terms(dep, parsed))


@app.websocket("/v1/{deployment_id}/stream")
async def stream(ws: WebSocket, deployment_id: str):
    """JSON in text frames, 16 kHz mono int16 audio in binary frames. See README for the messages."""
    if not same_origin(ws.headers):
        return await ws.close(1008)
    await ws.accept()
    try:
        with slot("sockets"):
            await session(ws, deployment_id)
    except HTTPException as e:
        await ws.send_json({"type": "error", "message": e.detail})
        await ws.close(1013)


async def session(ws, deployment_id):
    detector = None
    chunks, talking, turn_terms, terms, partial, sent_at, turn = [], False, [], [], None, 0, 0

    async def partial_text(x, number, words):
        result = await asyncio.to_thread(transcribe_live, dep, x, words, False)
        if talking and number == turn:
            await ws.send_json({"type": "turn.partial", "turn": number, "text": result["text"]})

    async def finish(reason):
        nonlocal chunks, talking, partial, turn_terms
        talking = False
        if partial:
            await partial
        x = np.concatenate(chunks) if chunks else np.zeros(0, "float32")
        used, chunks, partial, turn_terms = terms + turn_terms, [], None, []
        if len(x) < RATE // 10:
            result = {"text": "", "confidence": 0, "seconds": len(x) / RATE, "took_ms": 0}
        else:
            result = await asyncio.to_thread(transcribe_live, dep, x, used)
            if keep and dep["dataset_id"]:
                await asyncio.to_thread(save_clip, dep["dataset_id"], x, split="train", source="live", speaker=dep["name"],
                                        draft=result["text"], confidence=result["confidence"], context=used)
        await ws.send_json({"type": "turn.final", "turn": turn, "reason": reason, **result})

    async def begin():
        nonlocal talking, turn, sent_at
        talking, turn, sent_at = True, turn + 1, time.monotonic()
        await ws.send_json({"type": "turn.started", "turn": turn})

    try:
        hello = await asyncio.wait_for(ws.receive_json(), 10)
        # Browsers cannot set headers on a WebSocket, so the key may also come in the first message.
        dep = authorise(deployment_id, ws.headers.get("authorization") or f"Bearer {hello.get('key', '')}")
        if not dep["active"]:
            raise HTTPException(409, "This deployment is paused.")
        mode, keep = hello.get("turns", "auto"), hello.get("keep_audio") is True
        if hello.get("type") != "session.start" or mode not in ("auto", "manual"):
            raise HTTPException(422, "Start with session.start and turns set to auto or manual.")
        terms = check_terms(dep, hello.get("terms", []))
        detector = TurnDetector(dep["silence_ms"])
        await ws.send_json({"type": "session.ready", "sample_rate": RATE, "turns": mode, "max_turn_seconds": MAX_SECONDS})
        while True:
            msg = await asyncio.wait_for(ws.receive(), 60)
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                if len(msg["bytes"]) % 2 or len(msg["bytes"]) > RATE * 2 * 10:
                    raise HTTPException(422, "Send int16 audio in frames of at most 10 seconds.")
                x = np.frombuffer(msg["bytes"], "<i2").astype("float32") / 32768
                if mode == "auto":
                    for event, frame in detector.feed(x):
                        if event == "start":
                            await begin()
                        chunks.append(frame)
                        if event == "end":
                            await finish("silence")
                        elif event == "pause" and await asyncio.to_thread(finished, np.concatenate(chunks)) > .5:
                            detector.talking = False
                            await finish("complete")
                elif talking:
                    chunks.append(x)
                size = sum(map(len, chunks))
                if talking and size > MAX_SECONDS * RATE:
                    detector.talking = False
                    await finish("too_long")
                # shortcut: a partial re-reads the whole turn; reuse the decoder state when turns get long.
                elif talking and size > RATE // 2 and (partial is None or partial.done()) and time.monotonic() - sent_at > .6:
                    if partial:
                        partial.result()
                    sent_at = time.monotonic()
                    partial = asyncio.create_task(partial_text(np.concatenate(chunks), turn, terms + turn_terms))
            else:
                event = json.loads(msg["text"])
                kind = event.get("type") if isinstance(event, dict) else None
                if kind == "turn.start" and mode == "manual" and not talking:
                    extra = check_terms(dep, event.get("terms", []))
                    check_terms(dep, terms + extra)
                    turn_terms = extra
                    await begin()
                elif kind == "turn.end" and talking:
                    detector.talking = False
                    await finish("client")
                elif kind == "turn.end" and mode == "auto":
                    pass  # the turn already ended by silence
                elif kind != "keepalive":
                    raise HTTPException(422, f"The message {kind!r} is not allowed here.")
    except WebSocketDisconnect:
        pass
    except Exception as e:
        known = isinstance(e, HTTPException)
        text = e.detail if known else "No message for 60 seconds." if isinstance(e, asyncio.TimeoutError) else \
            "Messages must be valid JSON." if isinstance(e, (ValueError, KeyError)) else "Something failed on the server."
        try:
            await ws.send_json({"type": "error", "message": text})
            await ws.close(1008 if known or isinstance(e, (ValueError, KeyError, asyncio.TimeoutError)) else 1011)
        except RuntimeError:
            pass  # the client has already left
    finally:
        if partial:
            partial.cancel()


app.mount("/", StaticFiles(directory=STATIC, html=True))  # the landing page; the dashboard is in /app/


def main():
    import uvicorn
    host = os.environ.get("RAWI_HOST", "127.0.0.1")
    auth.check_settings(host)
    # Trust "this was https" only from proxies named in FORWARDED_ALLOW_IPS (uvicorn reads it; default: this computer).
    uvicorn.run(app, host=host, port=int(os.environ.get("RAWI_PORT", 8420)), timeout_graceful_shutdown=20,
                ws_max_size=RATE * 2 * 10, limit_concurrency=200)


if __name__ == "__main__":
    main()
