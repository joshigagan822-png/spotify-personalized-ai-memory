"""Keep the existing SQLite schema and on-disk data compatible."""
import sqlite3
from pathlib import Path
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parents[1]

def connect(filename):
    if filename != ":memory:":
        Path(filename).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(filename, timeout=1.5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=1500; PRAGMA secure_delete=ON;")
    return db

@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise

def initialize(filename):
    db = connect(filename)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            migration = (ROOT / "drizzle/0000_pilot.sql").read_text(encoding="utf-8")
            db.executescript("BEGIN IMMEDIATE;\n" + migration + "\nPRAGMA user_version=1; COMMIT;")
        elif version != 1:
            raise RuntimeError(f"Unsupported schema version {version}")
        db.execute("CREATE TABLE IF NOT EXISTS accounts(email TEXT PRIMARY KEY, subject TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, hash TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS recovery_keys(subject TEXT PRIMARY KEY, digest TEXT NOT NULL)")
        from .memory_graph import initialize_graph
        initialize_graph(db)
    finally:
        db.close()
