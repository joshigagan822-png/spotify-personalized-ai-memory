"""Same-origin JSON API for the existing Spotify Memory frontend."""
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .accounts import account_session, issue_recovery, reset_password
from .catalog_index import search_indexed_tracks
from .database import transaction
from .ranking import ranking, metrics
from .spotify import oembed
from .store import blank, ensure, issue_session, key, limit, session_for

PICKS = json.loads(Path(__file__).with_name("featured.json").read_text(encoding="utf-8"))
KINDS = ("track", "episode", "playlist")
LINK = re.compile(r"^(?:https://open\.spotify\.com/(?:intl-[a-z-]+/)?|spotify:)(track|episode|playlist)[/:]([a-zA-Z0-9]{22})(?:[?#].*)?$")

class Catalog:
    def __init__(self):
        self.featured = PICKS
        self.refresh_time = 0
        self.lock = threading.Lock()

    def refresh(self):
        with self.lock:
            if time.time() - self.refresh_time < 3600:
                return
            self.refresh_time = time.time()
        def update(item):
            try:
                data = oembed(item["type"], item["id"])
                if data.get("title"):
                    return dict(item, title=data["title"], image=data.get("thumbnail_url"))
            except Exception:
                pass
            return next((x for x in self.featured if x["id"] == item["id"]), item)
        def work():
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.featured = list(pool.map(update, PICKS))
        threading.Thread(target=work, daemon=True).start()

def read(db, workspace, featured):
    old = json.loads(db.execute("SELECT document FROM workspaces WHERE id=?", (workspace,)).fetchone()["document"])
    if old.get("version") == 2:
        return old
    state = blank()
    state["paused"] = old.get("control") == "paused" or old.get("consent") == "revoked"
    for memory in old.get("memories", []):
        entity = memory.get("entity_id", "")
        if memory.get("status") == "active" and memory.get("memory_type") == "explicit_preference" and re.fullmatch(r"artist_\d+", entity):
            index = int(entity[7:])-1
            artist = PICKS[index]["artist"] if 0 <= index < len(PICKS) else None
            if artist and artist not in state["artists"]:
                state["artists"].append(artist)
    for k, choice in old.get("trackVotes", {}).items():
        item = None
        if k.startswith("spotify:"):
            item = next((t for t in featured if t["id"] == k[8:]), None)
        else:
            try:
                index = int(k.split("_")[1])-1
                item = PICKS[index] if 0 <= index < len(PICKS) else None
            except (IndexError, ValueError):
                pass
        if item:
            state["votes"][key(item)] = dict(choice=choice, title=item["title"])
    return state

def save(db, workspace, state):
    db.execute("UPDATE workspaces SET document=?,revision=revision+1 WHERE id=?", (json.dumps(state, ensure_ascii=False), workspace))

def cookie(token, age, secure):
    return {"Set-Cookie": f"lm_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}" + ("; Secure" if secure else "")}

def memory_action(state, body):
    action = body.get("action")
    if action == "artists":
        artists = body.get("artists")
        ensure(isinstance(artists, list) and len(artists) <= 3 and all(isinstance(a, str) and a.strip() and len(a) <= 80 for a in artists), "choose_up_to_three_artists")
        state["artists"] = list(dict.fromkeys(a.strip() for a in artists))
    elif action == "pause":
        state["paused"] = bool(body.get("paused"))
    elif action == "forget":
        state["terms"] = [q for q in state["terms"] if q != body.get("term")]
    elif action == "undo":
        state["votes"].pop(body.get("key"), None)
        state["samples"] = [x for x in state["samples"] if x["key"] != body.get("key")]
    elif action == "clear":
        state = dict(blank(), paused=state["paused"])
    else:
        ensure(False, "unknown_action")
    state.pop("batch", None)
    return state

def feed(db, workspace, state, body, catalog, spotify_search):
    q = str(body.get("q") or "").strip()[:512]
    types = [body["type"]] if body.get("type") in KINDS else list(KINDS)
    try:
        offset = float(body.get("offset") or 0)
    except (ValueError, TypeError):
        offset = -1
    ensure(offset.is_integer() and 0 <= offset <= 1000 and offset % 10 == 0, "invalid_page") if isinstance(offset,float) else ensure(False,"invalid_page")
    offset = int(offset)
    link = LINK.fullmatch(q)
    request = q
    if not request and not state["paused"]:
        request = (state["artists"][state["feeds"] % len(state["artists"])] if state["artists"] else "") or (state["terms"][0] if state["terms"] else "")
    request = request or "Indian"
    catalog.refresh()
    direct = None
    if link and link[1] in types:
        kind, item_id = link.groups()
        direct = next((x for x in catalog.featured if x["id"] == item_id and x["type"] == kind), None)
        if not direct:
            try:
                meta = oembed(kind, item_id)
                direct = dict(type=kind, id=item_id, title=meta["title"], artist="Spotify", image=meta.get("thumbnail_url"))
            except Exception:
                pass
    if link:
        remote = []
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            remote = list(pool.map(lambda kind: spotify_search(request, kind, offset), types))
    indexed = None
    if q and not link and "track" in types:
        i = types.index("track")
        if not remote[i].get("available"):
            indexed = search_indexed_tracks(q, offset)
            if indexed is not None:
                remote[i] = dict(indexed, available=False)
    local = [] if offset else [t for t in catalog.featured if t["type"] in types and
        (not q or q.lower() in (t["title"]+" "+t["artist"]+" "+(t.get("aliases") or "")).lower())]
    combined = local + [t for r in remote for t in r["tracks"]] + ([direct] if direct else [])
    items = list({key(t):t for t in combined}.values())
    with transaction(db):
        state = read(db, workspace, catalog.featured)
        counts = json.loads(db.execute("""SELECT json_group_object(k,n) c FROM
            (SELECT v.key k,count(*) n FROM workspaces w,json_each(w.document,'$.votes') v
             WHERE json_extract(v.value,'$.choice')='more' GROUP BY v.key)""").fetchone()["c"])
        ranked = ranking(items, blank() if state["paused"] else state, counts, 0 if q else int(time.time()//3600))
        if not state["paused"]:
            state["feeds"] += 1
            if q and not link and body.get("remember"):
                state["terms"] = ([q] + [x for x in state["terms"] if x != q])[:12]
            state["batch"] = dict(id=str(uuid.uuid4()), orders=ranked["orders"], titles={key(t):t["title"] for t in items})
            save(db, workspace, state)
    return dict(items=ranked["cards"], batch=None if state["paused"] else state["batch"]["id"],
        direct=bool(direct), indexed=indexed is not None,
        hasNext=bool(q and offset < 1000 and any(r.get("hasNext") for r in remote)),
        search=any(r.get("available") for r in remote))

def rate(state, body):
    batch = state.get("batch") or {}
    item = body.get("key")
    choice = body.get("choice")
    ensure(not state["paused"] and batch.get("id") == body.get("batch") and item in batch.get("titles", {}), "refresh_results", 409)
    ensure(choice in ("more", "less"), "invalid_choice")
    if item not in state["votes"] and choice == "more" and item.startswith("track:"):
        state["samples"] = (state["samples"] + [dict(key=item, ranks=[1+order.index(item) for order in batch["orders"]])])[-500:]
    if choice == "less":
        state["samples"] = [x for x in state["samples"] if x["key"] != item]
    state["votes"][item] = dict(choice=choice, title=batch["titles"][item])

def handle(db, path, method, headers, body, origin, catalog, spotify_search):
    post = method == "POST"
    ensure(not headers.get("origin") or headers["origin"] == origin, "origin_not_allowed", 403)
    secure = origin.startswith("https:")
    if post and path == "/v1/reset-password":
        return dict(recoveryCode=reset_password(db, body)), 200, {}
    if post and path in ("/v1/signup", "/v1/login", "/v1/guest"):
        recovery = None
        if path == "/v1/guest":
            limit(db, "guest-entry", 120)
            uid = str(uuid.uuid4())
            token = issue_session(db, "guest/"+uid, uid, uid, blank())
        else:
            token = account_session(db, path[4:], body)
            email = str(body.get("email")).strip().lower()
            subject = db.execute("SELECT subject FROM accounts WHERE email=?", (email,)).fetchone()["subject"]
            recovery = issue_recovery(db, subject)
        return dict(ok=True, recoveryCode=recovery), 200, cookie(token, 86400, secure)
    session = session_for(headers, db)
    ensure(session and session["workspace_id"].startswith(("guest/", "account/")), "sign_in_required", 401)
    workspace = session["workspace_id"]
    limit(db, workspace, 240)
    if post and path == "/v1/mcp-memory":
        ensure(headers.get("authorization","").startswith("Bearer ") and not headers.get("x-listening-session"),"bearer_required",401)
        from .memory_tools import execute
        return execute(db,workspace,body,catalog.featured), 200, {}
    if post and path == "/v1/logout":
        db.execute("DELETE FROM sessions WHERE digest=?", (session["digest"],))
        return {}, 200, cookie("", 0, secure)
    if not post and path == "/v1/state":
        state = read(db, workspace, catalog.featured)
        return dict(guest=workspace.startswith("guest/"), artists=state["artists"], terms=state["terms"],
            votes=state["votes"], paused=state["paused"], feeds=state["feeds"], quality=metrics(state["samples"]),
            options=list(dict.fromkeys(t["artist"] for t in PICKS if t["type"]=="track"))), 200, {}
    if post and path == "/v1/feed":
        return feed(db, workspace, read(db, workspace, catalog.featured), body, catalog, spotify_search), 200, {}
    if post and path in ("/v1/memory", "/v1/rate"):
        with transaction(db):
            state = read(db, workspace, catalog.featured)
            if path == "/v1/memory":
                state = memory_action(state, body)
            else:
                rate(state, body)
            save(db, workspace, state)
            from .memory_graph import sync_safely
            sync_safely(db, workspace, state, clear=path=="/v1/memory" and body.get("action")=="clear")
        return dict(ok=True), 200, {}
    return dict(error="unknown_route"), 404, {}
