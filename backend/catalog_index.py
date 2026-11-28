"""Read-only full-text search of the existing recording catalog."""
import sqlite3
import unicodedata
from pathlib import Path

INDEX = Path(__file__).with_name("catalog-index.sqlite")

def search_indexed_tracks(query, offset=0):
    if not INDEX.exists():
        return None
    normalized = unicodedata.normalize("NFKC", query)
    words = "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in normalized).split()[:16]
    if not words:
        return dict(tracks=[], hasNext=False)
    match = " AND ".join('"' + word + '"*' for word in words)
    db = sqlite3.connect(INDEX.resolve().as_uri()+"?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        rows = db.execute("""SELECT t.id,t.title,t.artist,'track' AS type
            FROM lookup JOIN tracks t ON t.rowid=lookup.rowid
            WHERE lookup MATCH ?
            ORDER BY (t.normalized=?) DESC,t.popularity DESC,bm25(lookup),t.id
            LIMIT 11 OFFSET ?""", (match, unicodedata.normalize("NFKD", query).lower().strip(), offset)).fetchall()
        return dict(tracks=[dict(row) for row in rows[:10]], hasNext=len(rows)>10)
    finally:
        db.close()
