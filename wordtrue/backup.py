"""Save everything to one zip file, or put it back into an empty data folder.

    uv run python -m wordtrue.backup save wordtrue-backup.zip
    uv run python -m wordtrue.backup restore wordtrue-backup.zip
"""
import contextlib
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

from . import db


def save(target):
    target = Path(target)
    # Before the first Wordtrue start, creating wordtrue.db would hide the old database from migration.
    database = db.DATA / "wordtrue.db"
    if not database.exists():
        database = db.DATA / "rawi.db"
    if not database.is_file():
        raise SystemExit(f"No Wordtrue or Rawi database found in {db.DATA}. Nothing was saved.")
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as z:
        # SQLite's own backup gives a whole copy even while Wordtrue is writing.
        with contextlib.closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source, \
                contextlib.closing(sqlite3.connect(Path(tmp) / "wordtrue.db")) as copy:
            source.backup(copy)
        z.write(Path(tmp) / "wordtrue.db", "wordtrue.db")
        for folder in ("audio", "adapters"):
            for f in sorted((db.DATA / folder).rglob("*")):
                if f.is_file() and f.suffix != ".zip":
                    z.write(f, f.relative_to(db.DATA))
    return target


def restore(source):
    """Never writes over data that is there."""
    if db.DATA.exists() and any(db.DATA.iterdir()):
        raise SystemExit(f"{db.DATA} is not empty. Stop Wordtrue, move that folder away, then try again.")
    with zipfile.ZipFile(source) as z:
        if broken := z.testzip():
            raise SystemExit(f"The backup is damaged at {broken}. Nothing was restored.")
        if not {"wordtrue.db", "rawi.db"} & set(z.namelist()):
            raise SystemExit("This is not a Wordtrue backup. Nothing was restored.")
        db.DATA.mkdir(parents=True, exist_ok=True)
        z.extractall(db.DATA)
    db.init()
    lost = sum(not db.audio_path(c["id"]).exists() for c in db.rows("SELECT id FROM clips"))
    if db.one("PRAGMA integrity_check")["integrity_check"] != "ok" or lost:
        raise SystemExit(f"The data came back, but it is not complete. Clips without audio: {lost}.")
    return f"{db.one('SELECT COUNT(*) n FROM clips')['n']} clips and {db.one('SELECT COUNT(*) n FROM models')['n']} models"


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("save", "restore"):
        sys.exit(__doc__)
    print(*(("Saved", save(sys.argv[2])) if sys.argv[1] == "save" else ("Restored", restore(sys.argv[2]))))
