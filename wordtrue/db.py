import contextlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

DATA = Path(os.environ.get("WORDTRUE_DATA", Path(__file__).parent.parent / "data"))
JSON_FIELDS = {"context", "catalogue", "peaks", "params", "progress", "result", "metrics"}

VERSION = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, language TEXT NOT NULL,
  catalogue TEXT NOT NULL DEFAULT '[]', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS clips(id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
  split TEXT NOT NULL, condition TEXT NOT NULL DEFAULT 'unknown', source TEXT NOT NULL, speaker TEXT,
  seconds REAL NOT NULL, peaks TEXT NOT NULL, transcript TEXT, draft TEXT, confidence REAL,
  context TEXT NOT NULL DEFAULT '[]', reviewed INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS clips_by_dataset ON clips(dataset_id, split, reviewed);
CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
  params TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL,
  params TEXT NOT NULL, progress TEXT NOT NULL DEFAULT '{}', result TEXT, error TEXT,
  created REAL NOT NULL, started REAL, ended REAL);
CREATE TABLE IF NOT EXISTS outputs(job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, model_id TEXT NOT NULL,
  with_context INTEGER NOT NULL, clip_id TEXT NOT NULL, text TEXT NOT NULL, metrics TEXT NOT NULL,
  PRIMARY KEY(job_id, model_id, with_context, clip_id));
CREATE TABLE IF NOT EXISTS deployments(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, model_id TEXT NOT NULL,
  language TEXT NOT NULL, silence_ms INTEGER NOT NULL, max_terms INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  dataset_id TEXT, calls INTEGER NOT NULL DEFAULT 0, seconds REAL NOT NULL DEFAULT 0,
  busy_seconds REAL NOT NULL DEFAULT 0, created REAL NOT NULL, alert_fail_pct INTEGER NOT NULL DEFAULT 5,
  alert_ms INTEGER NOT NULL DEFAULT 2000);
CREATE TABLE IF NOT EXISTS keys(id TEXT PRIMARY KEY, deployment_id TEXT NOT NULL REFERENCES deployments(id) ON DELETE CASCADE,
  name TEXT NOT NULL, key_hash TEXT UNIQUE NOT NULL, ending TEXT NOT NULL, per_minute INTEGER NOT NULL DEFAULT 120,
  last_used REAL, created REAL NOT NULL, UNIQUE(deployment_id, name));
CREATE TABLE IF NOT EXISTS events(at REAL NOT NULL, deployment_id TEXT NOT NULL REFERENCES deployments(id) ON DELETE CASCADE,
  key_id TEXT, kind TEXT NOT NULL, status INTEGER NOT NULL, seconds REAL NOT NULL, took_ms INTEGER NOT NULL, error TEXT);
CREATE INDEX IF NOT EXISTS events_by_deployment ON events(deployment_id, at);
CREATE TABLE IF NOT EXISTS alerts(id TEXT PRIMARY KEY, deployment_id TEXT NOT NULL REFERENCES deployments(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, detail TEXT NOT NULL, opened REAL NOT NULL, closed REAL);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, role TEXT NOT NULL,
  password_hash TEXT, invite_hash TEXT, invite_expires REAL, active INTEGER NOT NULL DEFAULT 1, last_seen REAL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, user_id TEXT, who TEXT NOT NULL,
  action TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL, address TEXT NOT NULL);
"""


def new_id(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@contextmanager
def connect():
    con = sqlite3.connect(DATA / "wordtrue.db", timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def take_over_old_name():
    """The product was called Rawi until December 2026. Move its data file to the new name once."""
    old, new = DATA / "rawi.db", DATA / "wordtrue.db"
    if old.exists() and not new.exists():
        with contextlib.closing(sqlite3.connect(old)) as con:
            # Leaving WAL mode writes everything into the one file. It fails while another program has the file open.
            con.execute("PRAGMA journal_mode=DELETE")
        old.rename(new)


def init():
    (DATA / "audio").mkdir(parents=True, exist_ok=True)
    (DATA / "adapters").mkdir(exist_ok=True)
    take_over_old_name()
    with connect() as con:
        con.execute("PRAGMA journal_mode=WAL")
        # When a table changes: raise VERSION and add the ALTER statements for older files here.
        found = con.execute("PRAGMA user_version").fetchone()[0]
        if found > VERSION:
            raise SystemExit("This data was written by a newer Wordtrue. Update Wordtrue, then start it again.")
        if found == 1:
            with contextlib.closing(sqlite3.connect(DATA / f"wordtrue-before-v{VERSION}.db")) as copy:
                con.backup(copy)
        con.executescript(SCHEMA)
        if found == 1:  # keys got their own table, so that each app can have one
            con.execute("""INSERT INTO keys(id, deployment_id, name, key_hash, ending, created)
                           SELECT 'key_' || substr(id, 5), id, 'First key', key_hash, '', created FROM deployments""")
            con.execute("ALTER TABLE deployments DROP COLUMN key_hash")
            con.execute("ALTER TABLE deployments ADD COLUMN alert_fail_pct INTEGER NOT NULL DEFAULT 5")
            con.execute("ALTER TABLE deployments ADD COLUMN alert_ms INTEGER NOT NULL DEFAULT 2000")
        con.execute(f"PRAGMA user_version={VERSION}")
        con.execute("INSERT OR IGNORE INTO models VALUES('base','Qwen3-ASR 0.6B','base','{}',?)", (time.time(),))
        con.execute("UPDATE jobs SET status='failed', error='The server stopped while this job was running. Start it again.',"
                    " ended=? WHERE status='running'", (time.time(),))


def _out(row):
    return {k: json.loads(v) if k in JSON_FIELDS and v is not None else v for k, v in dict(row).items()}


def rows(sql, *args):
    with connect() as con:
        return [_out(r) for r in con.execute(sql, args)]


def one(sql, *args):
    found = rows(sql, *args)
    return found[0] if found else None


def run(sql, *args):
    with connect() as con:
        return con.execute(sql, args).rowcount


def insert(table, **values):
    """`table` and the column names come from our code, never from a request."""
    values = {k: json.dumps(v) if k in JSON_FIELDS and v is not None else v for k, v in values.items()}
    run(f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' * len(values))})", *values.values())


def update(table, id, **values):
    values = {k: json.dumps(v) if k in JSON_FIELDS and v is not None else v for k, v in values.items()}
    return run(f"UPDATE {table} SET {','.join(k + '=?' for k in values)} WHERE id=?", *values.values(), id)


def audio_path(clip_id):
    return DATA / "audio" / f"{clip_id}.wav"
