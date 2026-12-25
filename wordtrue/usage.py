"""What each deployment did, and alerts when it goes wrong. Holds no audio and no transcripts."""
import os
import threading
import time
import traceback

import httpx

from . import db

KEEP_DAYS = int(os.environ.get("WORDTRUE_KEEP_DAYS", 90))
WINDOW, FEWEST = 600, 5  # alerts look at the last 10 minutes, and need at least 5 calls


def note(dep_id, key_id, kind, status, seconds=0.0, took_ms=0, error=None):
    db.insert("events", at=time.time(), deployment_id=dep_id, key_id=key_id, kind=kind, status=status,
              seconds=seconds, took_ms=took_ms, error=error)


def middle(values, share):
    values = sorted(values)
    return values[min(len(values) - 1, int(share * len(values)))] if values else None


def first_start(size, count):
    """Start of the first bar. Bars begin on a full hour, or at midnight on this server."""
    t = time.localtime()
    end = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour + 1 if size == 3600 else 24, 0, 0, 0, 0, -1))
    return end - size * count


def report(dep_id, days):
    # shortcut: reads every event in the period; keep hourly totals when one deployment passes about a million calls a month.
    size, count = (3600, 24) if days == 1 else (86400, days)
    start = first_start(size, count)
    events = db.rows("SELECT at,key_id,status,seconds,took_ms FROM events WHERE deployment_id=? AND at>?", dep_id, start)
    groups = [[] for _ in range(count)]
    for e in events:
        groups[min(count - 1, int((e["at"] - start) / size))].append(e)

    def sums(es):
        good = [e["took_ms"] for e in es if e["status"] < 400]
        return {"ok": len(good), "refused": sum(400 <= e["status"] < 500 for e in es), "failed": sum(e["status"] >= 500 for e in es),
                "seconds": sum(e["seconds"] for e in es), "p50": middle(good, .5), "p95": middle(good, .95)}
    return {"days": days, "size": size, "total": sums(events),
            "buckets": [{"at": start + i * size, **sums(g)} for i, g in enumerate(groups)],
            "errors": db.rows("""SELECT e.at, e.kind, e.status, e.error, k.name key_name FROM events e LEFT JOIN keys k ON k.id=e.key_id
                                 WHERE e.deployment_id=? AND e.at>? AND e.status>=400 ORDER BY e.at DESC LIMIT 25""", dep_id, start),
            "alerts": db.rows("SELECT * FROM alerts WHERE deployment_id=? ORDER BY opened DESC LIMIT 25", dep_id)}


def tell(text):
    url = os.environ.get("WORDTRUE_ALERT_URL")
    if url:
        try:
            httpx.post(url, json={"text": text}, timeout=10).raise_for_status()
        except httpx.HTTPError as e:
            print("Wordtrue could not send an alert:", type(e).__name__)  # the address can hold a secret, so do not print it


def check():
    """Open an alert when a limit is passed. Close it when things are normal again."""
    for d in db.rows("SELECT * FROM deployments WHERE active=1"):
        es = db.rows("SELECT status, took_ms FROM events WHERE deployment_id=? AND at>?", d["id"], time.time() - WINDOW)
        good = [e["took_ms"] for e in es if e["status"] < 400]
        share, slow = 100 * sum(e["status"] >= 500 for e in es) / max(1, len(es)), middle(good, .95) or 0
        for kind, bad, enough, text in (
                ("failures", share > d["alert_fail_pct"], len(es) >= FEWEST, f"{share:.0f}% of calls failed in the last 10 minutes"),
                ("slow", slow > d["alert_ms"], len(good) >= FEWEST, f"1 in 20 answers took longer than {slow:.0f} ms in the last 10 minutes")):
            live = db.one("SELECT * FROM alerts WHERE deployment_id=? AND kind=? AND closed IS NULL", d["id"], kind)
            if bad and enough and not live:
                db.insert("alerts", id=db.new_id("alert"), deployment_id=d["id"], kind=kind, detail=text, opened=time.time())
                tell(f"Wordtrue alert, {d['name']}: {text}.")
            elif live and not bad:
                db.update("alerts", live["id"], closed=time.time())
                tell(f"Wordtrue, {d['name']}: back to normal.")


def loop():
    cleaned = 0
    while True:
        try:
            check()
            if time.time() - cleaned > 86400:
                db.run("DELETE FROM events WHERE at<?", time.time() - KEEP_DAYS * 86400)
                cleaned = time.time()
        except Exception:
            traceback.print_exc()  # one bad round must not stop later alerts
        time.sleep(60)


def start():
    threading.Thread(target=loop, daemon=True, name="wordtrue-alerts").start()
