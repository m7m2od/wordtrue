"""Wordtrue's HTTP and WebSocket API, and the dashboard.

People sign in to the dashboard (see auth.py). Apps call a deployment with a key.
"""
import asyncio
import csv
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

import httpx
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, db, jobs, sso, usage
from .auth import record
from .audio import MAX_SECONDS, RATE, BadAudio, TurnDetector, decode
from .contexts import RECIPES, sample
from .demo import save_clip
from .engine import engine, prompt_for
from .turns import finished

MAX_UPLOAD = 25 * 1024 * 1024
MAX_LIVE = int(os.environ.get("WORDTRUE_MAX_LIVE", 16))  # live sockets, and separately file requests, at one time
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
    usage.start()
    yield


app = FastAPI(title="Wordtrue", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Together these stop other websites from driving the dashboard through the user's browser.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", *auth.HOSTS])


def same_origin(headers):
    origin = headers.get("origin")
    return origin is None or urlsplit(origin).netloc == headers.get("host")


OPEN = ("/api/session", "/api/login", "/api/join", "/api/sso/start", "/api/sso/callback")
ADMIN = ("/api/people", "/api/activity", "/api/deployments", "/api/models")


def role_for(method, path):
    """The smallest role that may do this. Reading is for everybody, except the lists of people and activity."""
    if path.startswith("/api/people") or path.startswith("/api/activity"):
        return "admin"
    if method == "GET":
        return "editor" if path.endswith("/download") else "viewer"
    if path in ("/api/logout", "/api/password", "/api/context-sample"):
        return "viewer"
    if path.endswith("/compare"):
        return "editor"
    if path.startswith(ADMIN) or (method == "DELETE" and path.startswith("/api/datasets")):
        return "admin"
    return "editor"


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method not in ("GET", "HEAD") and not same_origin(request.headers):
        return JSONResponse({"detail": "Requests from other websites are not allowed."}, 403)
    path = request.url.path
    auth.address.set(request.client.host if request.client else "")
    if path.startswith("/api/") and path not in OPEN:
        user = auth.who(request.cookies.get(auth.COOKIE))
        if not user:
            return JSONResponse({"detail": "Sign in first."}, 401)
        if not auth.may(user["role"], role_for(request.method, path)):
            return JSONResponse({"detail": f"Your role is {user['role']}. Ask an admin to do this."}, 403)
        auth.person.set(user)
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
    return JSONResponse({"detail": "That name or email is already used. Choose another one."}, 409)


@app.exception_handler(BadAudio)
async def bad_audio(_, e):
    return JSONResponse({"detail": str(e)}, 422)


def need(table, id):
    row = db.one(f"SELECT * FROM {table} WHERE id=?", id)
    if not row:
        raise HTTPException(404, f"There is no {'person' if table == 'users' else table[:-1]} with the id {id}.")
    return row


def clean_terms(terms):
    out = list(dict.fromkeys(t.strip() for t in terms if t.strip()))
    if len(out) > 2000 or any(len(t) > 100 for t in out):
        raise HTTPException(422, "Use at most 2000 terms, each up to 100 characters.")
    return out


Name = Field(min_length=1, max_length=80)


Password = Field(min_length=12, max_length=200)
Role = Field(pattern="^(viewer|editor|admin)$")


class LoginIn(BaseModel):
    email: str = Field("admin", max_length=200)
    password: str = Field(max_length=200)


class JoinIn(BaseModel):
    token: str = Field(max_length=100)
    password: str = Password


class PasswordIn(BaseModel):
    old: str = Field(max_length=200)
    new: str = Password


class PersonIn(BaseModel):
    name: str = Name
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+$")
    role: str = Role


class PersonPatch(BaseModel):
    role: str | None = Field(None, pattern="^(viewer|editor|admin)$")
    active: bool | None = None


class KeyIn(BaseModel):
    name: str = Name
    per_minute: int = Field(120, ge=1, le=100000)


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
    active: bool | None = None
    model_id: str | None = None
    silence_ms: int | None = Field(None, ge=200, le=5000)
    max_terms: int | None = Field(None, ge=0, le=500)
    alert_fail_pct: int | None = Field(None, ge=0, le=100)
    alert_ms: int | None = Field(None, ge=50, le=60000)


class SampleIn(BaseModel):
    transcript: str = Field(max_length=500)
    catalogue: list[str] = Field(max_length=200)
    count: int = Field(8, ge=1, le=50)


@app.get("/healthz")
def health():
    db.one("SELECT 1")
    return {"ok": True, "model_ready": engine.ready, "model_loaded": engine.model is not None}


def sign_in(response, request, user):
    response.set_cookie(auth.COOKIE, auth.start_session(user["id"]), max_age=auth.LIFETIME, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")
    return response


@app.get("/api/session")
def session_now(request: Request):
    """What the sign-in page needs to know."""
    return {"me": auth.who(request.cookies.get(auth.COOKIE)), "sign_in": auth.required(), "sso": auth.sso_on()}


@app.post("/api/login")
def login(body: LoginIn, request: Request):
    if auth.too_many(("from", auth.address.get()), 10) or auth.too_many(("to", body.email.strip().lower()), 30):
        raise HTTPException(429, "Too many tries. Wait one minute.")
    user = auth.check_login(body.email, body.password)
    if not user:
        raise HTTPException(401, "That email or password is wrong.")
    record("Signed in", by=user)
    return sign_in(JSONResponse({"ok": True}), request, user)


@app.post("/api/join")
def join(body: JoinIn, request: Request):
    if auth.too_many(("from", auth.address.get()), 10):
        raise HTTPException(429, "Too many tries. Wait one minute.")
    user = auth.accept(body.token, body.password)
    if not user:
        raise HTTPException(404, "This link was used already or is too old. Ask an admin for a new one.")
    record("Chose a password", by=user)
    return sign_in(JSONResponse({"ok": True}), request, user)


@app.post("/api/password")
def change_password(body: PasswordIn, request: Request):
    me = auth.person.get()
    if not me["id"]:
        raise HTTPException(409, "Nobody is signed in. Add yourself on the Team page first.")
    if auth.too_many(("from", auth.address.get()), 10):
        raise HTTPException(429, "Too many tries. Wait one minute.")
    if not auth.check_login(me["email"], body.old):
        raise HTTPException(422, "Your old password is wrong.")
    auth.set_password(me["id"], body.new)
    record("Changed their password")
    return sign_in(JSONResponse({"ok": True}), request, me)


@app.post("/api/logout")
def logout(request: Request):
    db.run("DELETE FROM sessions WHERE token_hash=?", auth.digest(request.cookies.get(auth.COOKIE, "")))
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE)
    return response


@app.get("/api/sso/start")
def sso_start(request: Request):
    if not auth.sso_on():
        raise HTTPException(404, "Company sign-in is not set up.")
    try:
        state, url = sso.start(str(request.url_for("sso_callback")))
    except (sso.Refused, httpx.HTTPError, KeyError, ValueError):
        return RedirectResponse("/app/#denied/unavailable", 303)
    response = RedirectResponse(url, 303)
    # "lax", because the browser comes back from another website.
    response.set_cookie("wordtrue_sso", state, max_age=600, httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/api/sso")
    return response


@app.get("/api/sso/callback")
def sso_callback(request: Request, state: str = "", code: str = ""):
    if not auth.sso_on():
        raise HTTPException(404, "Company sign-in is not set up.")
    try:
        email = sso.finish(state, request.cookies.get("wordtrue_sso"), code, str(request.url_for("sso_callback")))
    except (sso.Refused, httpx.HTTPError):
        return RedirectResponse("/app/#denied/failed", 303)
    user = db.one("SELECT * FROM users WHERE email=? AND active=1", email)
    if not user:
        return RedirectResponse("/app/#denied/unknown", 303)
    record("Signed in with the company account", by=user)
    response = sign_in(RedirectResponse("/app/", 303), request, user)
    response.delete_cookie("wordtrue_sso", path="/api/sso")
    return response


@app.get("/api/people")
def people():
    return db.rows("""SELECT id, name, email, role, active, last_seen, created, password_hash IS NOT NULL has_password,
                      COALESCE(invite_expires, 0) > ? invited FROM users ORDER BY created""", time.time())


def keep_an_admin(id):
    """Never leave Wordtrue without an admin who can sign in."""
    if not db.one("SELECT 1 FROM users WHERE role='admin' AND active=1 AND id<>? AND (password_hash IS NOT NULL OR ?)", id, auth.sso_on()):
        raise HTTPException(409, "This is the only admin who can sign in. Make another admin first.")


@app.post("/api/people")
def add_person(body: PersonIn):
    if not auth.required() and body.role != "admin":
        raise HTTPException(422, "The first person must be an admin.")
    id, email = db.new_id("user"), body.email.strip().lower()
    db.insert("users", id=id, name=body.name.strip(), email=email, role=body.role, created=time.time())
    record("Added a person", email, body.role)
    return {"id": id, "token": auth.invite(id)}


@app.patch("/api/people/{id}")
def change_person(id: str, body: PersonPatch):
    user = need("users", id)
    changes = {k: int(v) if k == "active" else v for k, v in body.model_dump(exclude_none=True).items()}
    if not changes:
        raise HTTPException(422, "Nothing to change.")
    if user["role"] == "admin" and user["active"] and (changes.get("role", "admin") != "admin" or changes.get("active") == 0):
        keep_an_admin(id)
    db.update("users", id, **changes)
    if changes.get("active") == 0:
        db.run("DELETE FROM sessions WHERE user_id=?", id)
        db.update("users", id, invite_hash=None, invite_expires=None)
    record("Changed a person", user["email"], ", ".join(f"{'can sign in' if k == 'active' else k}: {('no', 'yes')[v] if k == 'active' else v}" for k, v in changes.items()))
    return {"ok": True}


@app.post("/api/people/{id}/link")
def person_link(id: str):
    user = need("users", id)
    if not user["active"]:
        raise HTTPException(409, "This person cannot sign in. Turn their access on first.")
    record("Made a sign-in link", user["email"])
    return {"token": auth.invite(id)}


@app.get("/api/activity")
def activity(before: int = 2 ** 62, limit: int = 50):
    return db.rows("SELECT * FROM activity WHERE id<? ORDER BY id DESC LIMIT ?", before, max(1, min(limit, 200)))


@app.get("/api/overview")
def overview():
    return {
        "model_ready": engine.ready, "device": engine.device,
        "datasets": db.rows("""SELECT d.*, COUNT(c.id) clips, COALESCE(SUM(c.seconds),0) seconds,
            COALESCE(SUM(c.reviewed),0) reviewed, COALESCE(SUM(c.split='test'),0) test
            FROM datasets d LEFT JOIN clips c ON c.dataset_id=d.id GROUP BY d.id ORDER BY d.created DESC"""),
        "models": db.rows("SELECT * FROM models ORDER BY created"),
        "jobs": db.rows("SELECT * FROM jobs ORDER BY created DESC LIMIT 100"),
        "deployments": db.rows("SELECT * FROM deployments ORDER BY created DESC"),
        "alerts": db.rows("SELECT * FROM alerts WHERE closed IS NULL ORDER BY opened DESC"),
        # All deployments together, one number per hour, oldest first.
        "day_start": usage.first_start(3600, 24),
        "day": [n["n"] for n in db.rows("""WITH RECURSIVE h(i) AS (SELECT 0 UNION ALL SELECT i+1 FROM h WHERE i<23)
            SELECT (SELECT COUNT(*) FROM events WHERE at>?+h.i*3600 AND at<=?+(h.i+1)*3600) n FROM h ORDER BY i""", *[usage.first_start(3600, 24)] * 2)],
        "recipes": RECIPES, "me": auth.person.get(), "sign_in": auth.required(), "alerts_go_out": bool(os.environ.get("WORDTRUE_ALERT_URL")),
    }


@app.post("/api/demo")
def make_demo():
    if not shutil.which("say"):
        raise HTTPException(422, "The demo voices need macOS. Import your own audio instead.")
    record("Started recording demo calls")
    return {"job_id": jobs.submit("demo", "Record demo calls", {})}


@app.post("/api/datasets")
def add_dataset(body: DatasetIn):
    id = db.new_id("ds")
    db.insert("datasets", id=id, name=body.name.strip(), language=body.language,
              catalogue=clean_terms(body.catalogue), created=time.time())
    record("Created a dataset", body.name.strip())
    return {"id": id}


@app.put("/api/datasets/{id}/catalogue")
def set_catalogue(id: str, body: CatalogueIn):
    ds, terms = need("datasets", id), clean_terms(body.catalogue)
    db.update("datasets", id, catalogue=terms)
    record("Changed a term list", ds["name"], f"{len(ds['catalogue'])} to {len(terms)} terms")
    return {"ok": True}


def not_in_use(id):
    """Jobs name datasets and models inside their settings, so look there before deleting one."""
    if db.one("SELECT 1 FROM jobs WHERE status IN('queued','running') AND instr(params, ?)", json.dumps(id)):
        raise HTTPException(409, "A job is using this. Wait for it, or cancel it first.")


@app.delete("/api/datasets/{id}")
def delete_dataset(id: str):
    ds = need("datasets", id)
    not_in_use(id)
    if db.one("SELECT 1 FROM deployments WHERE dataset_id=?", id):
        raise HTTPException(409, "A deployment keeps live audio here. Delete that deployment first.")
    gone = db.rows("SELECT id FROM clips WHERE dataset_id=?", id)
    # Old benchmark results hold what callers said, so they go too.
    db.run("DELETE FROM outputs WHERE clip_id IN (SELECT id FROM clips WHERE dataset_id=?)", id)
    db.run("DELETE FROM datasets WHERE id=?", id)
    for c in gone:
        db.audio_path(c["id"]).unlink(missing_ok=True)
    record("Deleted a dataset", ds["name"], f"{len(gone)} clips")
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
    ds = need("datasets", id)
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
    record("Imported audio", ds["name"], f"{len(audio)} clips")
    return {"imported": len(audio), "with_transcript": sum(bool(texts.get(n)) for n, _ in audio)}


@app.get("/api/clips/{id}/audio")
def clip_audio(id: str):
    need("clips", id)
    return FileResponse(db.audio_path(id), media_type="audio/wav")


@app.put("/api/clips/{id}")
def review(id: str, body: ReviewIn):
    need("clips", id)
    record("Checked a transcript", id)
    extra = {k: v for k, v in (("split", body.split), ("context", body.context and clean_terms(body.context))) if v is not None}
    db.update("clips", id, transcript=body.transcript.strip(), reviewed=1, **extra)
    return {"ok": True}


@app.delete("/api/clips/{id}")
def delete_clip(id: str):
    need("clips", id)
    db.run("DELETE FROM outputs WHERE clip_id=?", id)
    db.run("DELETE FROM clips WHERE id=?", id)
    db.audio_path(id).unlink(missing_ok=True)
    record("Deleted a clip", id)
    return {"ok": True}


@app.post("/api/label")
def label(body: LabelIn):
    ds = need("datasets", body.dataset_id)
    need("models", body.model_id)
    record("Started drafts", ds["name"])
    return {"job_id": jobs.submit("label", f"Draft transcripts for {ds['name']}", body.model_dump())}


@app.post("/api/benchmarks")
def benchmark(body: BenchmarkIn):
    need("datasets", body.dataset_id)
    ids = list(dict.fromkeys(body.model_ids))
    for m in ids:
        need("models", m)
    record("Started a benchmark", body.name)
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
    record("Started training", body.name)
    return {"job_id": jobs.submit("training", body.name, {**body.model_dump(exclude={"name"}), "mix": RECIPES[body.recipe]})}


@app.get("/api/jobs/{id}")
def job(id: str):
    return need("jobs", id)


@app.post("/api/jobs/{id}/cancel")
def cancel(id: str):
    found = need("jobs", id)
    if not db.run("UPDATE jobs SET status='cancelled', ended=? WHERE id=? AND status IN('queued','running')", time.time(), id):
        raise HTTPException(409, "This job has already ended.")
    record("Cancelled a job", found["name"])
    return {"ok": True}


@app.post("/api/models")
def add_api_model(body: ApiModelIn):
    id = db.new_id("model")
    db.insert("models", id=id, name=body.name, kind="api", params=body.model_dump(exclude={"name"}), created=time.time())
    record("Added an outside service", body.name, urlsplit(body.url).netloc)
    return {"id": id}


@app.delete("/api/models/{id}")
def delete_model(id: str):
    model = need("models", id)
    if model["kind"] == "base":
        raise HTTPException(422, "The open model is the starting point for all others, so it stays.")
    not_in_use(id)
    if db.one("SELECT 1 FROM deployments WHERE model_id=?", id):
        raise HTTPException(409, "A deployment uses this model. Delete that deployment first.")
    db.run("DELETE FROM models WHERE id=?", id)
    shutil.rmtree(db.DATA / "adapters" / id, ignore_errors=True)
    (db.DATA / "adapters" / f"{id}.zip").unlink(missing_ok=True)
    record("Deleted a model", model["name"])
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
    record("Downloaded a model", model["name"])
    return FileResponse(archive, filename=f"{id}.zip")


@app.post("/api/context-sample")
def context_sample(body: SampleIn):
    rng, out = random.Random(), []
    for _ in range(body.count):
        kind, terms = sample(body.transcript, clean_terms(body.catalogue), RECIPES["contextual"], rng)
        out.append({"kind": kind, "terms": terms, "prompt": prompt_for(terms)})
    return out


def new_key(deployment_id, name, per_minute=120):
    key, id = "wordtrue_" + secrets.token_urlsafe(24), db.new_id("key")
    db.insert("keys", id=id, deployment_id=deployment_id, name=name.strip(), key_hash=auth.digest(key), ending=key[-4:],
              per_minute=per_minute, created=time.time())
    return {"key_id": id, "key": key}


def deployable(model_id):
    model = need("models", model_id)
    if model["kind"] == "api":
        raise HTTPException(422, "Outside services are for comparison only. Deploy the open model or one you trained.")
    return model


@app.post("/api/deployments")
def deploy(body: DeploymentIn):
    model = deployable(body.model_id)
    if body.dataset_id:
        need("datasets", body.dataset_id)
    id = db.new_id("dep")
    db.insert("deployments", id=id, created=time.time(), **body.model_dump())
    record("Deployed a model", body.name, model["name"])
    jobs.warm([model])
    return {"id": id, **new_key(id, "First key")}


@app.patch("/api/deployments/{id}")
def change_deployment(id: str, body: DeploymentPatch):
    """Change the model or the settings. The address and the keys stay the same."""
    dep, changes = need("deployments", id), body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, "Nothing to change.")
    detail = [f"{k.replace('_', ' ')}: {v}" for k, v in changes.items() if k not in ("active", "model_id")]
    if "model_id" in changes:
        new, old = deployable(changes["model_id"]), db.one("SELECT name FROM models WHERE id=?", dep["model_id"])
        detail.insert(0, f"model: {old['name'] if old else 'deleted'} to {new['name']}")
    if "active" in changes:
        changes["active"] = int(changes["active"])
        detail.insert(0, "resumed" if changes["active"] else "paused")
    db.update("deployments", id, **changes)
    if "model_id" in changes:
        jobs.warm([new])
    record("Changed a deployment", dep["name"], ", ".join(detail))
    return {"ok": True}


@app.delete("/api/deployments/{id}")
def delete_deployment(id: str):
    dep = need("deployments", id)
    db.run("DELETE FROM deployments WHERE id=?", id)
    record("Deleted a deployment", dep["name"])
    return {"ok": True}


@app.post("/api/deployments/{id}/compare")
def compare(id: str, audio: UploadFile = File(), terms: str = Form("", max_length=20000)):
    """Read one recording with this deployment's model and with the open model. Nothing is kept, and usage does not count it."""
    dep = need("deployments", id)
    x, words, out = decode(audio.file.read()), check_terms(dep, terms.split(",")), []
    with slot("files"):
        for m in dict.fromkeys(["base", dep["model_id"]]):
            model, t = need("models", m), time.perf_counter()
            text, sure = engine.transcribe_live(x, words, dep["language"], jobs.adapter_of(model))
            out.append({"model": model["name"], "text": text, "confidence": round(sure, 3), "took_ms": round((time.perf_counter() - t) * 1000)})
    return {"seconds": round(len(x) / RATE, 2), "terms": words, "results": out}


@app.get("/api/deployments/{id}/keys")
def list_keys(id: str):
    need("deployments", id)
    return db.rows("""SELECT k.id, k.name, k.ending, k.per_minute, k.last_used, k.created, COUNT(e.at) calls, COALESCE(SUM(e.seconds), 0) seconds
        FROM keys k LEFT JOIN events e ON e.key_id=k.id AND e.at>? WHERE k.deployment_id=? GROUP BY k.id ORDER BY k.created""",
                   time.time() - 30 * 86400, id)


@app.post("/api/deployments/{id}/keys")
def add_key(id: str, body: KeyIn):
    dep = need("deployments", id)
    made = new_key(id, body.name, body.per_minute)
    record("Made a key", dep["name"], body.name.strip())
    return made


@app.delete("/api/deployments/{id}/keys/{key_id}")
def delete_key(id: str, key_id: str):
    """The key stops working at once."""
    dep, key = need("deployments", id), db.one("SELECT * FROM keys WHERE id=? AND deployment_id=?", key_id, id)
    if not key:
        raise HTTPException(404, "There is no such key.")
    db.run("DELETE FROM keys WHERE id=?", key_id)
    record("Deleted a key", dep["name"], key["name"])
    return {"ok": True}


@app.get("/api/deployments/{id}/usage")
def deployment_usage(id: str, days: int = 7):
    need("deployments", id)
    if days not in (1, 7, 30):
        raise HTTPException(422, "Choose 1, 7 or 30 days.")
    return usage.report(id, days)


# Public API of a deployment

@contextmanager
def slot(kind):
    """Refuse work we cannot do soon, instead of letting callers wait in a long line."""
    if busy[kind] >= MAX_LIVE:
        raise HTTPException(503, "Wordtrue is busy. Try again in a moment.", {"Retry-After": "2"})
    busy[kind] += 1
    try:
        yield
    finally:
        busy[kind] -= 1


def authorise(deployment_id, header):
    """Return the deployment, with the key that was used in dep["key"]."""
    scheme, _, secret = (header or "").partition(" ")
    # Looking up a hash is safe here: the key is random, so its hash tells an attacker nothing useful.
    key = scheme.lower() == "bearer" and db.one("SELECT * FROM keys WHERE key_hash=? AND deployment_id=?", auth.digest(secret), deployment_id)
    if not key:
        raise HTTPException(401, "The deployment id or key is wrong.")
    return {**need("deployments", deployment_id), "key": key}


def count_call(dep, kind):
    """Apply the key's limit. Also stops a live session whose key was deleted or whose deployment was paused."""
    key = db.one("SELECT k.per_minute, d.active FROM keys k JOIN deployments d ON d.id=k.deployment_id WHERE k.id=?", dep["key"]["id"])
    if not key:
        raise HTTPException(401, "This key was deleted.")
    if not key["active"]:
        raise HTTPException(409, "This deployment is paused.")
    if auth.too_many(("key", dep["key"]["id"]), key["per_minute"]):
        # Write down one refusal a second at most, so a runaway app cannot fill the disk.
        if not auth.too_many(("refused", dep["key"]["id"], int(time.time())), 1):
            usage.note(dep["id"], dep["key"]["id"], kind, 429, error="Over the limit of this key")
        raise HTTPException(429, f"This key may send {key['per_minute']} requests a minute.", {"Retry-After": "10"})
    db.update("keys", dep["key"]["id"], last_used=time.time())


def check_terms(dep, terms):
    if not isinstance(terms, list) or not all(isinstance(t, str) for t in terms):
        raise HTTPException(422, "terms must be a list of strings.")
    terms = clean_terms(terms)
    if len(terms) > dep["max_terms"]:
        raise HTTPException(422, f"This deployment accepts at most {dep['max_terms']} terms.")
    return terms


def transcribe_live(dep, x, terms, kind=None):
    """kind is "file" or "live" for a call that counts, None for a partial."""
    t = time.perf_counter()
    text, sure = engine.transcribe_live(x, terms, dep["language"], jobs.adapter_of(need("models", dep["model_id"])))
    took = time.perf_counter() - t
    if kind:
        usage.note(dep["id"], dep["key"]["id"], kind, 200, len(x) / RATE, round(took * 1000))
        db.run("UPDATE deployments SET calls=calls+1, seconds=seconds+?, busy_seconds=busy_seconds+? WHERE id=?",
               len(x) / RATE, took, dep["id"])
    return {"text": text, "confidence": round(sure, 3), "seconds": round(len(x) / RATE, 2), "took_ms": round(took * 1000)}


@app.post("/v1/{deployment_id}/transcribe")
def transcribe(deployment_id: str, request: Request, audio: UploadFile = File(), terms: str = Form("[]")):
    dep = authorise(deployment_id, request.headers.get("authorization"))
    count_call(dep, "file")
    try:
        try:
            parsed = json.loads(terms)
        except ValueError as e:
            raise HTTPException(422, "terms must be a JSON list of strings.") from e
        with slot("files"):
            return transcribe_live(dep, decode(audio.file.read()), check_terms(dep, parsed), "file")
    except Exception as e:
        status, text = (e.status_code, e.detail) if isinstance(e, HTTPException) else (422, str(e)) if isinstance(e, BadAudio) else (500, type(e).__name__)
        usage.note(dep["id"], dep["key"]["id"], "file", status, error=text)
        raise


@app.websocket("/v1/{deployment_id}/stream")
async def stream(ws: WebSocket, deployment_id: str):
    """JSON in text frames, 16 kHz mono int16 audio in binary frames. See docs/API.md for the messages."""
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
    detector = dep = None
    chunks, talking, turn_terms, terms, partial, sent_at, turn = [], False, [], [], None, 0, 0

    async def partial_text(x, number, words):
        result = await asyncio.to_thread(transcribe_live, dep, x, words)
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
            count_call(dep, "live")
            result = await asyncio.to_thread(transcribe_live, dep, x, used, "live")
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
        if dep and not known and not isinstance(e, (ValueError, KeyError, asyncio.TimeoutError)):
            usage.note(dep["id"], dep["key"]["id"], "live", 500, error=type(e).__name__)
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
    host = os.environ.get("WORDTRUE_HOST", "127.0.0.1")
    db.init()
    auth.setup(host)
    # Trust "this was https" only from proxies named in FORWARDED_ALLOW_IPS (uvicorn reads it; default: this computer).
    uvicorn.run(app, host=host, port=int(os.environ.get("WORDTRUE_PORT", 8420)), timeout_graceful_shutdown=20,
                ws_max_size=RATE * 2 * 10, limit_concurrency=200)


if __name__ == "__main__":
    main()
