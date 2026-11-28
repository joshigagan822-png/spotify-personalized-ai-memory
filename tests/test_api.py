import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from backend.database import initialize
from backend.ranking import ranking, metrics
from backend.store import blank, key
from server import create_app

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    app = create_app(str(tmp_path/"test.sqlite"), spotify_search=lambda *args: dict(available=False, tracks=[]))
    # Avoid external metadata refresh in deterministic API tests.
    monkeypatch.setattr("backend.routes.Catalog.refresh", lambda self: None)
    with TestClient(app) as c:
        yield c

def post(client, path, data):
    response = client.post("/v1/"+path, json=data)
    assert response.status_code == 200, response.text
    return response.json()

def test_account_memory_and_isolation(client):
    email = "a@example.test"
    credentials = dict(email=email, password="local-test-password")
    post(client, "signup", credentials)
    post(client, "memory", dict(action="artists", artists=["Shreya Ghoshal", "Sonu Nigam"]))
    first_cookie = client.cookies.get("lm_session")
    client.cookies.clear()
    post(client, "login", credentials)
    assert client.get("/v1/state").json()["artists"] == ["Shreya Ghoshal", "Sonu Nigam"]
    second_cookie = client.cookies.get("lm_session")
    client.cookies.clear()
    post(client, "guest", {})
    assert client.get("/v1/state").json()["artists"] == []
    client.cookies.clear()
    post(client, "signup", dict(email="b@example.test", password="pass"))
    post(client, "memory", dict(action="artists", artists=["Arijit Singh"]))
    other = post(client, "feed", dict(type="track"))
    client.cookies.clear()
    client.cookies.set("lm_session", second_cookie)
    baseline = post(client, "feed", dict(type="track"))
    assert baseline["items"][0]["artist"] != other["items"][0]["artist"]
    chosen = baseline["items"][0]["key"]
    post(client, "rate", dict(key=chosen, batch=baseline["batch"], choice="less"))
    after = post(client, "feed", dict(type="track"))
    assert [i["key"] for i in after["items"]].index(chosen)>4
    post(client, "memory", dict(action="undo", key=chosen))
    assert post(client, "feed", dict(type="track"))["items"][0]["key"] == chosen
    assert first_cookie != second_cookie

def test_password_recovery(client):
    email = "reset@example.test"
    assert client.post("/v1/signup", json=dict(email=email,password="abc")).status_code == 422
    code = post(client, "signup", dict(email=email,password="abcd"))["recoveryCode"]
    data = dict(email=email,password="wxyz",code=code)
    assert client.post("/v1/reset-password",json=dict(data,code="invalid")).status_code == 400
    assert post(client,"reset-password",data)["recoveryCode"] != code
    assert client.post("/v1/reset-password",json=data).status_code == 400
    assert client.get("/v1/state").status_code == 401
    assert client.post("/v1/login",json=dict(email=email,password="abcd")).status_code == 401
    post(client,"login",dict(email=email,password="wxyz"))

def test_pause_clear_remember_feedback(client):
    post(client,"guest",{})
    post(client,"feed",dict(q="Ek Chumma",remember=True))
    assert client.get("/v1/state").json()["terms"] == ["Ek Chumma"]
    post(client,"memory",dict(action="pause",paused=True))
    result = post(client,"feed",dict(q="Arijit",remember=True))
    assert result["batch"] is None
    assert client.get("/v1/state").json()["terms"] == ["Ek Chumma"]
    post(client,"memory",dict(action="clear"))
    state = client.get("/v1/state").json()
    assert state["paused"] and not state["terms"] and not state["votes"]

def test_frontend_and_origin(client):
    assert client.get("/").status_code == 200
    assert client.get("/app.js").status_code == 200
    assert client.get("/style.css").status_code == 200
    assert client.get("/health/ready").json() == {"status":"ready"}
    assert client.post("/v1/guest",json={},headers={"Origin":"https://other.example"}).status_code == 403
    assert client.post("/v1/guest",content="{}").status_code == 415
    assert client.get("/v1/state").status_code == 401

def test_legacy_database_compatibility(tmp_path, monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    filename = str(tmp_path/"legacy.sqlite")
    initialize(filename)
    salt = "00112233445566778899aabbccddeeff"
    # This fixture is generated with the same scrypt parameters as Node.
    password_hash = hashlib.scrypt(b"old-password",salt=salt.encode(),n=16384,r=8,p=1,dklen=64).hex()
    db = sqlite3.connect(filename)
    db.execute("INSERT INTO accounts VALUES(?,?,?,?)",("old@example.test","old-user",salt,password_hash))
    state = dict(blank(), artists=["Sonu Nigam"], terms=["Ek Chumma"])
    db.execute("INSERT INTO workspaces(id,subject_id,document) VALUES(?,?,?)",("account/old-user","old-user",json.dumps(state)))
    db.commit()
    db.close()
    with TestClient(create_app(filename)) as c:
        post(c,"login",dict(email="old@example.test",password="old-password"))
        result = c.get("/v1/state").json()
        assert result["artists"] == ["Sonu Nigam"] and result["terms"] == ["Ek Chumma"]

def test_ranking():
    items = json.loads((Path(__file__).resolve().parents[1]/"backend/featured.json").read_text())
    tracks = [x for x in items if x["type"]=="track"]
    target = tracks[-1]
    state = dict(blank(),artists=[target["artist"]])
    before = ranking(tracks,state,{})["cards"]
    assert before[0]["key"]==key(target)
    state["votes"][key(target)] = dict(choice="less")
    assert ranking(tracks,state,{})["cards"][-1]["key"]==key(target)
    state["votes"].clear()
    assert ranking(tracks,state,{})["cards"]==before
    assert metrics([])[0]["hit"] is None
