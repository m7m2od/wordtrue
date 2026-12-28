"""Repeat the accuracy benchmark in the README: record, train twice, compare. macOS only, because the voices come from it.

    uv run python benchmarks/run.py my-results.json

It works in a temporary folder and does not touch your own data.
"""
import json
import os
import platform
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).parent.parent


def export(job_id):
    """Everything needed to check the scores: the totals, and what each model wrote for each clip."""
    from wordtrue import db
    job = db.one("SELECT * FROM jobs WHERE id=?", job_id)
    clips = {c["id"]: {"said": c["transcript"], "list": c["context"], "sound": c["condition"], "voice": c["speaker"],
                       "with_list": {}, "without_list": {}}
             for c in db.rows("SELECT * FROM clips WHERE dataset_id=? AND split='test' AND reviewed=1 ORDER BY id",
                              job["params"]["dataset_id"])}
    names = {r["model_id"]: r["model"] for r in job["result"]["runs"]}
    for o in db.rows("SELECT * FROM outputs WHERE job_id=?", job_id):
        clips[o["clip_id"]]["with_list" if o["with_context"] else "without_list"][names[o["model_id"]]] = o["text"]
    return {**job["result"], "outputs": list(clips.values())}


def main(out):
    from wordtrue import db, demo, jobs
    from wordtrue.contexts import RECIPES

    def run(kind, name, **params):
        print(name, flush=True)
        job_id = jobs.submit(kind, name, params)
        while (job := db.one("SELECT * FROM jobs WHERE id=?", job_id))["status"] in ("queued", "running"):
            time.sleep(1)
        if job["status"] != "done":
            sys.exit(f"{name}: {job['error']}")
        return job_id, job["result"]

    db.init()
    print("Record 640 clips", flush=True)
    dataset_id = demo.build(train=480, test=160, inbox=0)
    jobs.start()
    models = ["base"]
    for recipe, mix in RECIPES.items():
        _, result = run("training", f"{recipe.capitalize()} training", dataset_id=dataset_id, recipe=recipe, mix=mix,
                        epochs=3, lr=1e-4, seed=0)
        models.append(result["model_id"])
    job_id, result = run("benchmark", "Benchmark", dataset_id=dataset_id, model_ids=models)
    setup = {"system": platform.platform(), **{p: version(p) for p in ("torch", "transformers", "peft")}}
    out.write_text(json.dumps({"setup": setup, **export(job_id)}, indent=1, ensure_ascii=False) + "\n")
    percent = lambda x: "-" if x is None else f"{x:.1%}"
    for r in result["runs"]:
        print(f"{r['model']:22} {'with list' if r['with_context'] else 'no list':10} words wrong {percent(r['wer']):6} "
              f"listed terms wrong {percent(r['b_wer']):6} invented {percent(r['invented_rate'])}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.path.insert(0, str(ROOT))
    target = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory() as folder:
        os.environ["WORDTRUE_DATA"] = folder  # before wordtrue is imported
        main(target)
