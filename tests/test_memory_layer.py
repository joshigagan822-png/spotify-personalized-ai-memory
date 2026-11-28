import json
import os
import sqlite3
import sys
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from backend.memory_embeddings import embed, cosine
from server import create_app

@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL",raising=False)
    monkeypatch.setattr("backend.routes.Catalog.refresh",lambda self:None)
    database=tmp_path/"test.sqlite"
    app=create_app(str(database),spotify_search=lambda *args:dict(available=False,tracks=[]))
    with TestClient(app) as client:
        yield client,database

def guest(client):
    client.cookies.clear()
    response=client.post("/v1/guest",json={})
    assert response.status_code==200,response.text
    return client.cookies.get("lm_session")

def tool(client, token, name, **args):
    return client.post("/v1/mcp-memory",json={"tool":name,"arguments":args},
        headers={"Authorization":"Bearer "+token})

def test_live_memory_graph_and_isolation(app_client):
    client,db=app_client
    first=guest(client)
    assert client.post("/v1/memory",json={"action":"artists","artists":["Arijit Singh"]}).status_code==200
    response=tool(client,first,"search_memory",query="Arijit")
    assert response.status_code==200,response.text
    item=response.json()["memory_data"][0]
    assert item["fact"]=="Arijit Singh" and item["source"]=="explicit_artist_selection"
    assert item["source_event"].startswith("live:revision:")
    second=guest(client)
    assert tool(client,second,"search_memory",query="Arijit").json()["memory_data"]==[]
    assert tool(client,second,"delete_memory",memory_id=item["memory_id"]).status_code==404
    assert tool(client,second,"explain_memory_use",memory_id=item["memory_id"]).status_code==404
    assert tool(client,first,"correct_memory",memory_id=item["memory_id"],replacement="Sonu Nigam").status_code==200
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT valid_to,fact_key,node_id FROM memory_edges WHERE id=?",(item["memory_id"],)).fetchone()[1:]==(None,None)
        assert conn.execute("SELECT count(*) FROM memory_vectors WHERE memory_id=?",(item["memory_id"],)).fetchone()[0]==0
    result=tool(client,first,"search_memory",query="Sonu").json()
    assert result["memory_data"][0]["fact"]=="Sonu Nigam"
    assert tool(client,first,"delete_memory",memory_id=result["memory_data"][0]["memory_id"]).status_code==200
    assert tool(client,first,"search_memory").json()["memory_data"]==[]

def test_context_pause_and_clear(app_client):
    client,db=app_client
    token=guest(client)
    assert tool(client,token,"add_explicit_preference",artist="Shreya Ghoshal").status_code==200
    assert client.get("/v1/state").json()["artists"]==["Shreya Ghoshal"]
    context=tool(client,token,"compose_context",query="Shreya",max_bytes=800).json()
    assert context["status"]=="ok" and context["memory_data"]
    assert len(json.dumps(context,ensure_ascii=False,separators=(",",":")).encode())<=800
    assert tool(client,token,"compose_context",max_bytes=256).json()["status"]=="no_memory"
    assert client.post("/v1/memory",json={"action":"pause","paused":True}).status_code==200
    assert tool(client,token,"search_memory").json()["status"]=="no_memory"
    assert client.get("/v1/state").json()["artists"]==["Shreya Ghoshal"]
    assert client.post("/v1/memory",json={"action":"pause","paused":False}).status_code==200
    assert tool(client,token,"search_memory").json()["memory_data"]
    assert client.post("/v1/memory",json={"action":"clear"}).status_code==200
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM memory_edges").fetchone()[0]==0
        assert conn.execute("SELECT count(*) FROM memory_vectors").fetchone()[0]==0

def test_feedback_projection_and_validation(app_client):
    client,db=app_client
    token=guest(client)
    feed=client.post("/v1/feed",json={"type":"track"}).json()
    item=feed["items"][0]
    assert client.post("/v1/rate",json={"key":item["key"],"batch":feed["batch"],"choice":"more"}).status_code==200
    records=tool(client,token,"search_memory").json()["memory_data"]
    assert records[0]["relation"]=="more_like_this"
    assert tool(client,token,"delete_memory",memory_id=records[0]["memory_id"]).status_code==200
    assert client.get("/v1/state").json()["votes"]=={}
    assert client.post("/v1/mcp-memory",json={"tool":"search_memory","arguments":{}}).status_code==401
    assert tool(client,token,"search_memory",limit=999).status_code==422
    assert tool(client,token,"search_memory",workspace_id="another").status_code==422

def test_embeddings():
    assert cosine(embed("Arijit Singh"),embed("Arijit Singh"))>0.999
    assert cosine(embed("Arijit Singh"),embed("Arijit"))>cosine(embed("Arijit Singh"),embed("zzzzzz"))
    assert embed("")=={}

def test_official_mcp_protocol_discovery():
    # The real SDK negotiates initialize and tools/list over stdio.
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    async def check():
        params=StdioServerParameters(command=sys.executable,args=[str(Path(__file__).resolve().parents[1]/"mcp_server.py")])
        async with stdio_client(params) as (reader,writer):
            async with ClientSession(reader,writer) as session:
                await session.initialize()
                listing=await session.list_tools()
                assert {t.name for t in listing.tools}=={"search_memory","add_explicit_preference","correct_memory","delete_memory","explain_memory_use","compose_context"}
    asyncio.run(check())

def test_mcp_tool_roundtrip(tmp_path, monkeypatch):
    import asyncio
    import socket
    import threading
    import time
    import httpx
    import uvicorn
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    monkeypatch.delenv("RENDER_EXTERNAL_URL",raising=False)
    app=create_app(str(tmp_path/"roundtrip.sqlite"),spotify_search=lambda *args:dict(available=False,tracks=[]))
    sock=socket.socket()
    sock.bind(("127.0.0.1",0))
    sock.listen(32)
    origin="http://127.0.0.1:"+str(sock.getsockname()[1])
    server=uvicorn.Server(uvicorn.Config(app,log_level="error",lifespan="on"))
    worker=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
    worker.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        with httpx.Client(base_url=origin) as client:
            response=client.post("/v1/guest",json={})
            assert response.is_success
            token=client.cookies.get("lm_session")
            async def roundtrip():
                params=StdioServerParameters(command=sys.executable,
                    args=[str(Path(__file__).resolve().parents[1]/"mcp_server.py")],
                    env={"SPOTIFY_MEMORY_URL":origin,"SPOTIFY_MEMORY_TOKEN":token})
                async with stdio_client(params) as (reader,writer):
                    async with ClientSession(reader,writer) as session:
                        await session.initialize()
                        added=await session.call_tool("add_explicit_preference",{"artist":"Sonu Nigam"})
                        assert not added.isError
                        found=await session.call_tool("search_memory",{"query":"Sonu"})
                        assert not found.isError
                        assert "Sonu Nigam" in str(found)
                        context=await session.call_tool("compose_context",{"query":"Sonu"})
                        assert not context.isError
                        assert "Sonu Nigam" in str(context)
            asyncio.run(roundtrip())
            assert client.get("/v1/state").json()["artists"]==["Sonu Nigam"]
    finally:
        server.should_exit=True
        worker.join(timeout=5)
        sock.close()
