"""Print aggregate account-level ranking metrics from a local database."""
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.ranking import metrics

path = Path(os.getenv("DATABASE_PATH", "runtime/memory.sqlite"))
listeners, samples = 0, []
if path.exists():
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
    try:
        for (document,) in db.execute("SELECT document FROM workspaces WHERE id LIKE 'account/%'"):
            state = json.loads(document)
            if state.get("version")==2 and state.get("samples"):
                listeners += 1
                samples.extend(state["samples"])
    finally:
        db.close()
print(json.dumps(dict(listeners=listeners, results=metrics(samples)), indent=2))
