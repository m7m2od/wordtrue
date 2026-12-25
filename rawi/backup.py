"""Save everything to one zip file: uv run python -m rawi.backup rawi-backup.zip"""
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

from . import db


def save(target):
    target = Path(target)
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as z:
        # SQLite's own backup gives a whole copy even while Rawi is writing.
        source, copy = sqlite3.connect(db.DATA / "rawi.db"), sqlite3.connect(Path(tmp) / "rawi.db")
        source.backup(copy)
        source.close()
        copy.close()
        z.write(Path(tmp) / "rawi.db", "rawi.db")
        for folder in ("audio", "adapters"):
            for f in sorted((db.DATA / folder).rglob("*")):
                if f.is_file() and f.suffix != ".zip":
                    z.write(f, f.relative_to(db.DATA))
    return target


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print("Saved", save(sys.argv[1]))
