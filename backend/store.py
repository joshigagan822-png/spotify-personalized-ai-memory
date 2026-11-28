"""Workspace documents, session tokens and rate limits."""
import hashlib
import json
import re
import secrets
import time

from .database import transaction

class ApiError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status

def ensure(condition, message, status=422):
    if not condition:
        raise ApiError(message, status)

def blank():
    return dict(version=2, artists=[], terms=[], votes={}, samples=[], paused=False, feeds=0)

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def now_ms():
    return int(time.time() * 1000)

def session_for(headers, db):
    bearer = headers.get("authorization")
    cookie = re.search(r"(?:^|;\s*)lm_session=([a-f\d]{64})(?:;|$)", headers.get("cookie", ""))
    tab = headers.get("x-listening-session")
    if tab and not re.fullmatch(r"[a-f\d]{64}", tab):
        return None
    match = re.fullmatch(r"Bearer ([a-f\d]{64})", bearer) if bearer else cookie
    raw = tab or (match.group(1) if match else None)
    if not raw:
        return None
    return db.execute("SELECT * FROM sessions WHERE digest=? AND expires>?", (digest(raw), now_ms())).fetchone()

def issue_session(db, workspace, subject, reviewer, state):
    raw = secrets.token_hex(32)
    with transaction(db):
        db.execute("INSERT OR IGNORE INTO workspaces(id,subject_id,document) VALUES(?,?,?)", (workspace, subject, json.dumps(state)))
        db.execute("INSERT INTO sessions(digest,workspace_id,reviewer,expires) VALUES(?,?,?,?)", (digest(raw), workspace, reviewer, now_ms()+86400000))
    return raw

def limit(db, scope, maximum):
    minute = now_ms() // 60000
    row = db.execute("""INSERT INTO rate_windows(scope,minute,uses) VALUES(?,?,1)
        ON CONFLICT(scope) DO UPDATE SET uses=CASE WHEN minute=excluded.minute THEN uses+1 ELSE 1 END,
        minute=excluded.minute RETURNING uses""", (scope, minute)).fetchone()
    ensure(row["uses"] <= maximum, "rate_limit", 429)

def key(item):
    return item["type"] + ":" + item["id"]
