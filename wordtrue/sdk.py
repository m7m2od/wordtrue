"""Python client.

    from wordtrue.sdk import Wordtrue
    r = Wordtrue()
    job = r.train("clinic-v1", dataset_id="ds_...")
    r.wait(job)
"""
import json
import os
import time
from pathlib import Path

import httpx


class Wordtrue:
    def __init__(self, url=None, email=None, password=None):
        """These can also come from the environment variables WORDTRUE_URL, WORDTRUE_EMAIL and WORDTRUE_PASSWORD."""
        self.http = httpx.Client(base_url=url or os.environ.get("WORDTRUE_URL", "http://127.0.0.1:8420"), timeout=120)
        password = password or os.environ.get("WORDTRUE_PASSWORD")
        if password:
            self._call("POST", "/api/login", json={"email": email or os.environ.get("WORDTRUE_EMAIL", "admin"), "password": password})

    def _call(self, method, path, **kw):
        r = self.http.request(method, path, **kw)
        if r.is_error:
            try:
                detail = r.json()["detail"]
            except (ValueError, KeyError):
                detail = r.text
            raise RuntimeError(f"{r.status_code}: {detail}")
        return r.json()

    def overview(self):
        return self._call("GET", "/api/overview")

    def create_dataset(self, name, terms=(), language="English"):
        return self._call("POST", "/api/datasets", json={"name": name, "catalogue": list(terms), "language": language})["id"]

    def upload(self, dataset_id, paths, split="train"):
        files = [("files", (Path(p).name, Path(p).read_bytes())) for p in paths]
        return self._call("POST", f"/api/datasets/{dataset_id}/clips", files=files, data={"split": split})

    def clips(self, dataset_id, **filters):
        return self._call("GET", f"/api/datasets/{dataset_id}/clips", params=filters)["clips"]

    def label(self, dataset_id, model_id="base"):
        return self._call("POST", "/api/label", json={"dataset_id": dataset_id, "model_id": model_id})["job_id"]

    def benchmark(self, name, dataset_id, model_ids):
        return self._call("POST", "/api/benchmarks", json={"name": name, "dataset_id": dataset_id, "model_ids": model_ids})["job_id"]

    def train(self, name, dataset_id, recipe="contextual", epochs=2, lr=1e-4):
        return self._call("POST", "/api/trainings", json={"name": name, "dataset_id": dataset_id, "recipe": recipe,
                                                         "epochs": epochs, "lr": lr})["job_id"]

    def job(self, job_id):
        return self._call("GET", f"/api/jobs/{job_id}")

    def wait(self, job_id, every=2):
        while (job := self.job(job_id))["status"] in ("queued", "running"):
            time.sleep(every)
        if job["status"] != "done":
            raise RuntimeError(f"{job['name']}: {job['status']}. {job['error'] or ''}")
        return job["result"]

    def deploy(self, name, model_id, **options):
        """Return {"id", "key"}. The key is shown only this once."""
        return self._call("POST", "/api/deployments", json={"name": name, "model_id": model_id, **options})

    def transcribe(self, deployment_id, key, path, terms=()):
        return self._call("POST", f"/v1/{deployment_id}/transcribe", headers={"Authorization": f"Bearer {key}"},
                          files={"audio": Path(path).read_bytes()}, data={"terms": json.dumps(list(terms))})
