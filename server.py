"""FastAPI entry point; serve the unchanged static frontend and JSON API."""
import argparse
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from backend.database import connect, initialize
from backend.routes import Catalog, handle
from backend.spotify import SpotifySearch
from backend.store import ApiError

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

def create_app(database_path=None, spotify_search=None):
    filename = database_path or os.getenv("DATABASE_PATH") or str(ROOT / "runtime/memory.sqlite")
    search = spotify_search or SpotifySearch(os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")).search
    catalog = Catalog()
    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(initialize, filename)
        yield
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def reply(body, status=200, headers=None):
        return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})})

    @app.get("/health/ready")
    @app.get("/health/live")
    def health():
        db = connect(filename)
        try:
            db.execute("SELECT 1").fetchone()
            return reply({"status": "ready"})
        finally:
            db.close()

    @app.api_route("/v1/{operation:path}", methods=["GET", "POST"])
    async def api(request: Request, operation: str):
        try:
            body = {}
            if request.method == "POST":
                if "application/json" not in request.headers.get("content-type", ""):
                    raise ApiError("expected_json", 415)
                data = bytearray()
                async for chunk in request.stream():
                    data.extend(chunk)
                    if len(data) > 16384:
                        return Response(status_code=413)
                body = json.loads(data)
                if not isinstance(body, dict):
                    raise ApiError("expected_json", 422)
            parsed = urlsplit(os.getenv("RENDER_EXTERNAL_URL") or str(request.base_url))
            origin = parsed.scheme + "://" + parsed.netloc
            def work():
                db = connect(filename)
                try:
                    return handle(db, "/v1/"+operation, request.method, request.headers, body, origin, catalog, search)
                finally:
                    db.close()
            result, status, headers = await run_in_threadpool(work)
            return reply(result, status, headers)
        except ApiError as error:
            return reply({"error": str(error)}, error.status)
        except Exception:
            logging.exception("Request failed")
            return reply({"error": "request_failed"}, 503)

    assets = {"": ("index.html", "text/html"), "app.js": ("app.js", "text/javascript"), "style.css": ("style.css", "text/css")}
    @app.get("/{asset:path}")
    def static(asset: str):
        if asset not in assets:
            return Response("Not found", status_code=404)
        name, media = assets[asset]
        return FileResponse(ROOT / "frontend" / name, media_type=media, headers={"X-Content-Type-Options": "nosniff"})
    return app

app = create_app()

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)
