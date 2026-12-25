"""One worker thread runs jobs in order. shortcut: one machine, one job; use a real queue when there are more GPUs."""
import os
import shutil
import threading
import time
import traceback

import httpx
import numpy as np

from . import db, demo
from .audio import RATE, decode
from .engine import engine
from .metrics import paired_bootstrap, score, summary

wake = threading.Event()
BATCH = 8


def submit(kind, name, params):
    job_id = db.new_id(kind[:5])
    db.insert("jobs", id=job_id, kind=kind, name=name, status="queued", params=params, created=time.time())
    wake.set()
    return job_id


def cancelled(job_id):
    return db.one("SELECT status FROM jobs WHERE id=?", job_id)["status"] == "cancelled"


def adapter_of(model):
    return str(db.DATA / "adapters" / model["id"]) if model["kind"] == "adapter" else None


def warm(models):
    """Load these models now, so that the first caller does not wait for it."""
    def load():
        for m in models:
            try:
                engine.transcribe([np.zeros(RATE, "float32")], [[]], "English", adapter_of(m))
            except Exception:
                traceback.print_exc()  # the first real call shows the problem to its caller
    if engine.ready:
        threading.Thread(target=load, daemon=True, name="wordtrue-warm").start()


def transcribe_with(model, clips, contexts, language):
    if model["kind"] == "api":
        return [(call_api(model, c, t), None) for c, t in zip(clips, contexts)]
    return engine.transcribe([decode(str(db.audio_path(c["id"]))) for c in clips], contexts, language, adapter_of(model))


def call_api(model, clip, terms):
    """Any service with an OpenAI-style /audio/transcriptions address. The key stays in an environment variable."""
    p = model["params"]
    key = os.environ.get(p["key_env"])
    if not key:
        raise RuntimeError(f"Set the environment variable {p['key_env']} and restart Wordtrue to use {model['name']}.")
    data = {"model": p["model"], "response_format": "json"}
    if terms:
        data["prompt"] = ", ".join(terms)
    with open(db.audio_path(clip["id"]), "rb") as f:
        r = httpx.post(p["url"], headers={"Authorization": f"Bearer {key}"}, data=data,
                       files={"file": ("clip.wav", f, "audio/wav")}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"{model['name']} answered with status {r.status_code}.")
    return r.json()["text"]


def do_demo(job, step):
    return {"dataset_id": demo.build(on_step=step, cancelled=lambda: cancelled(job["id"]))}


def do_label(job, step):
    ds = db.one("SELECT * FROM datasets WHERE id=?", job["params"]["dataset_id"])
    model = db.one("SELECT * FROM models WHERE id=?", job["params"]["model_id"])
    clips = db.rows("SELECT id FROM clips WHERE dataset_id=? AND reviewed=0", ds["id"])
    for i in range(0, len(clips), BATCH):
        if cancelled(job["id"]):
            return None
        part = clips[i:i + BATCH]
        for c, (text, sure) in zip(part, transcribe_with(model, part, [[]] * len(part), ds["language"])):
            db.run("UPDATE clips SET draft=?, confidence=? WHERE id=? AND reviewed=0", text, sure, c["id"])
        step(step=min(i + BATCH, len(clips)), total=len(clips))
    return {"labelled": len(clips)}


def do_benchmark(job, step):
    p = job["params"]
    ds = db.one("SELECT * FROM datasets WHERE id=?", p["dataset_id"])
    clips = db.rows("SELECT * FROM clips WHERE dataset_id=? AND split='test' AND reviewed=1 ORDER BY id", ds["id"])
    if not clips:
        raise RuntimeError("This dataset has no reviewed test clips.")
    models = [db.one("SELECT * FROM models WHERE id=?", m) for m in p["model_ids"]]
    modes = [1, 0] if any(c["context"] for c in clips) else [0]
    total, done, runs, kept = len(clips) * len(models) * len(modes), 0, [], {}
    for model in models:
        for mode in modes:
            scored, busy = [], 0.0
            for i in range(0, len(clips), BATCH):
                if cancelled(job["id"]):
                    return None
                part = clips[i:i + BATCH]
                t = time.perf_counter()
                texts = transcribe_with(model, part, [c["context"] if mode else [] for c in part], ds["language"])
                busy += time.perf_counter() - t
                for c, (text, _) in zip(part, texts):
                    # Without a list the model cannot invent from it, but B-WER still looks at the same words.
                    m = score(c["transcript"], text, c["context"])
                    if not mode:
                        m.update(has_distractor=0, invented=0, dump=0, invented_terms=[])
                    scored.append(m)
                    db.insert("outputs", job_id=job["id"], model_id=model["id"], with_context=mode,
                              clip_id=c["id"], text=text, metrics=m)
                done += len(part)
                step(step=done, total=total)
            kept[model["id"], mode] = scored
            runs.append({"model_id": model["id"], "model": model["name"], "with_context": mode, **summary(scored),
                         "speed": sum(c["seconds"] for c in clips) / busy})
    versus, first = [], models[0]["id"]
    for model in models[1:]:
        for mode in modes:
            for name in ("wer", "b_wer", "invented_rate", "intact"):
                ci = paired_bootstrap(kept[first, mode], kept[model["id"], mode], name)
                if ci:
                    versus.append({"model_id": model["id"], "with_context": mode, "metric": name, **ci})
    return {"runs": runs, "versus": versus, "clips": len(clips)}


def do_training(job, step):
    p = job["params"]
    ds = db.one("SELECT * FROM datasets WHERE id=?", p["dataset_id"])
    clips = db.rows("SELECT id, transcript FROM clips WHERE dataset_id=? AND split='train' AND reviewed=1 ORDER BY id", ds["id"])
    if len(clips) < 8:
        raise RuntimeError("Training needs at least 8 reviewed training clips.")
    if p["mix"]["none"] < 1 and len(ds["catalogue"]) < 4:
        raise RuntimeError("Contextual training needs at least 4 terms in the dataset's term list.")
    for c in clips:
        c["audio"] = decode(str(db.audio_path(c["id"])))
    model_id, losses, seen = db.new_id("model"), [], {"none": 0, "distractors": 0, "oracle": 0}
    out = db.DATA / "adapters" / model_id

    def on_step(loss, kinds, **rest):
        losses.append(round(loss, 4))
        for k in kinds:
            seen[k] += 1
        step(**rest, losses=losses, kinds=seen)

    try:
        finished = engine.train(clips, ds["catalogue"], p["mix"], str(out), ds["language"], p["epochs"], p["lr"],
                                seed=p["seed"], on_step=on_step, cancelled=lambda: cancelled(job["id"]))
        if not finished:
            return None
        db.insert("models", id=model_id, name=job["name"], kind="adapter", created=time.time(),
                  params={"job_id": job["id"], "recipe": p["recipe"], "dataset_id": ds["id"], "clips": len(clips)})
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    return {"model_id": model_id, "clips": len(clips), "final_loss": losses[-1]}


WORK = {"demo": do_demo, "label": do_label, "benchmark": do_benchmark, "training": do_training}


def loop():
    while True:
        wake.clear()
        job = db.one("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1")
        if not job:
            wake.wait(5)
            continue
        if not db.run("UPDATE jobs SET status='running', started=? WHERE id=? AND status='queued'", time.time(), job["id"]):
            continue
        values = {}
        try:
            result = WORK[job["kind"]](job, lambda **progress: db.update("jobs", job["id"], progress=progress))
            if result is not None:
                values = {"status": "done", "result": result}
        except Exception as e:
            traceback.print_exc()
            values = {"status": "failed", "error": str(e) or type(e).__name__}
        db.update("jobs", job["id"], ended=time.time(), **values)


def start():
    warm(db.rows("SELECT * FROM models WHERE id IN (SELECT model_id FROM deployments WHERE active=1)"))
    threading.Thread(target=loop, daemon=True, name="wordtrue-jobs").start()
