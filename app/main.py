import os
import urllib.parse
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel

from . import config, jobs, spotify

@asynccontextmanager
async def lifespan(_app):
    os.makedirs(config.DATA_DIR, exist_ok=True)
    jobs.start_worker()
    yield


app = FastAPI(title="Music Grabber", lifespan=lifespan)
STATIC = os.path.join(os.path.dirname(__file__), "static")
CALLBACK_PATH = urllib.parse.urlparse(config.SPOTIFY_REDIRECT_URI).path or "/callback"


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


# ── Status & Spotify login ────────────────────────────────────────────────────

@app.get("/api/status")
def status():
    return {
        "spotify_configured": spotify.configured(),
        "spotify_logged_in": spotify.logged_in(),
        "redirect_uri": config.SPOTIFY_REDIRECT_URI,
        "music_dir": config.MUSIC_DIR,
        "navidrome": bool(config.NAVIDROME_URL),
    }


@app.get("/api/spotify/login")
def spotify_login():
    if not spotify.configured():
        raise HTTPException(400, "SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET are not set.")
    return {"url": spotify.login_url()}


@app.get(CALLBACK_PATH)
def spotify_callback(request: Request):
    """Used when the browser can reach this app at the redirect URI directly."""
    try:
        spotify.finish_login_from_url(str(request.url))
    except spotify.SpotifyError as e:
        return HTMLResponse(f"<p>{e}</p><p><a href='/'>Back</a></p>", status_code=400)
    return RedirectResponse("/")


class PastedUrl(BaseModel):
    url: str


@app.post("/api/spotify/paste")
def spotify_paste(body: PastedUrl):
    """Used when the redirect page didn't load: the user pastes the address-bar URL here."""
    try:
        spotify.finish_login_from_url(body.url)
    except spotify.SpotifyError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/spotify/logout")
def spotify_logout():
    spotify.logout()
    return {"ok": True}


# ── Looking up a link ─────────────────────────────────────────────────────────

class LinkIn(BaseModel):
    url: str


@app.post("/api/lookup")
def lookup(body: LinkIn):
    try:
        lk = jobs.start_lookup(body.url)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": lk.id}


@app.get("/api/lookup/{lookup_id}")
def lookup_status(lookup_id: str):
    lk = jobs.get_lookup(lookup_id)
    if not lk:
        raise HTTPException(404, "Lookup not found (the server may have restarted).")
    return lk.to_dict()


# ── Downloads ─────────────────────────────────────────────────────────────────

class TrackIn(BaseModel):
    source: str = "spotify"
    title: str
    artist: str
    album_artist: str | None = None
    album: str
    is_single: bool = False
    track_number: int = 1
    disc_number: int = 1
    year: str = ""
    cover_url: str | None = None
    edited: bool = False


class DownloadItem(BaseModel):
    track: TrackIn
    video_url: str


class DownloadIn(BaseModel):
    items: list[DownloadItem]


@app.post("/api/download")
def download(body: DownloadIn):
    ids = []
    for item in body.items:
        host = urllib.parse.urlparse(item.video_url).hostname or ""
        if not (host.endswith("youtube.com") or host == "youtu.be"):
            raise HTTPException(400, f"Not a YouTube link: {item.video_url}")
        cover_host = urllib.parse.urlparse(item.track.cover_url or "").hostname or ""
        if item.track.cover_url and not cover_host.endswith("scdn.co"):
            item.track.cover_url = None  # only fetch cover art from Spotify's image CDN
        ids.append(jobs.enqueue(item.track.model_dump(), item.video_url).id)
    return {"queued": ids}


@app.get("/api/downloads")
def downloads():
    return jobs.list_downloads()


@app.post("/api/downloads/clear")
def clear_downloads():
    jobs.clear_finished()
    return {"ok": True}
