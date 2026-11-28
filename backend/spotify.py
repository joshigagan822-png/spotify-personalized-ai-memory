"""Spotify Web API and public oEmbed metadata adapters."""
import base64
import json
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

def fetch_json(url, headers=None, data=None, timeout=3.5):
    with urlopen(Request(url, headers=headers or {}, data=data), timeout=timeout) as response:
        return json.load(response)

def oembed(kind, item_id):
    url = "https://open.spotify.com/oembed?" + urlencode({"url": f"https://open.spotify.com/{kind}/{item_id}"})
    return fetch_json(url, timeout=5)

class SpotifySearch:
    def __init__(self, client_id=None, secret=None):
        self.client_id = client_id
        self.secret = secret
        self.token = None
        self.expires = 0
        self.retry_at = 0
        self.lock = threading.Lock()

    def request(self, url, headers=None, data=None):
        try:
            return fetch_json(url, headers, data)
        except HTTPError as error:
            if error.code == 429:
                try:
                    delay = int(error.headers.get("retry-after", "30")) or 30
                except ValueError:
                    delay = 30
                self.retry_at = time.time() + delay
            if error.code == 401:
                self.expires = 0
            raise

    def authorize(self):
        with self.lock:
            if self.token and time.time() < self.expires:
                return
            encoded = base64.b64encode(f"{self.client_id}:{self.secret}".encode()).decode()
            data = self.request("https://accounts.spotify.com/api/token",
                {"Authorization": "Basic "+encoded, "Content-Type": "application/x-www-form-urlencoded"},
                b"grant_type=client_credentials")
            self.token = data["access_token"]
            self.expires = time.time() + data["expires_in"] - 30

    def search(self, term, kind="track", offset=0):
        unavailable = dict(available=False, tracks=[])
        if not self.client_id or not self.secret or time.time() < self.retry_at:
            return unavailable
        try:
            self.authorize()
            params = urlencode(dict(q=term, type=kind, market="IN", limit=10, offset=offset))
            page = self.request("https://api.spotify.com/v1/search?"+params, {"Authorization": "Bearer "+self.token})[kind+"s"]
            tracks = []
            for item in page["items"]:
                if not item or not re.fullmatch(r"[A-Za-z0-9]{22}", item.get("id") or ""):
                    continue
                artist = ", ".join(a["name"] for a in (item.get("artists") or []))
                artist = artist or (item.get("owner") or {}).get("display_name") or (item.get("show") or {}).get("name") or ""
                images = (item.get("album") or {}).get("images") or item.get("images") or []
                tracks.append(dict(id=item["id"], type=kind, title=item["name"], artist=artist, image=images[0]["url"] if images else ""))
            return dict(available=True, tracks=tracks, hasNext=bool(page.get("next")))
        except Exception:
            return unavailable
