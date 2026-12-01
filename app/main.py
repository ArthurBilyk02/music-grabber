import os
import urllib.parse
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config, jobs, navidrome


@asynccontextmanager
async def lifespan(_app):
    os.makedirs(config.DATA_DIR, exist_ok=True)
    jobs.start_worker()
    yield


app = FastAPI(title="Music Grabber", lifespan=lifespan)
STATIC = os.path.join(os.path.dirname(__file__), "static")

# Cover art is only fetched from these image hosts (Spotify and YouTube Music CDNs)
COVER_HOSTS = ("scdn.co", "spotifycdn.com", "googleusercontent.com", "ytimg.com")


def _safe_cover(url: str | None) -> str | None:
    host = urllib.parse.urlparse(url or "").hostname or ""
    return url if url and host.endswith(COVER_HOSTS) else None


@app.get("/")
def index():
    # no-store so the browser always loads the latest version after an update
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-store"})


@app.get("/api/status")
def status():
    return {"music_dir": config.MUSIC_DIR, "navidrome": navidrome.configured()}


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
    duration: int = 0
    cover_url: str | None = None
    edited: bool = False


class DownloadItem(BaseModel):
    track: TrackIn
    video_url: str


class PlaylistIn(BaseModel):
    name: str
    cover_url: str | None = None
    tracks: list[TrackIn]   # every song in the playlist, in order


class DownloadIn(BaseModel):
    items: list[DownloadItem]
    playlist: PlaylistIn | None = None


@app.post("/api/download")
def download(body: DownloadIn):
    for item in body.items:
        host = urllib.parse.urlparse(item.video_url).hostname or ""
        if not (host.endswith("youtube.com") or host == "youtu.be"):
            raise HTTPException(400, f"Not a YouTube link: {item.video_url}")
    ids = []
    for item in body.items:
        item.track.cover_url = _safe_cover(item.track.cover_url)
        ids.append(jobs.enqueue(item.track.model_dump(), item.video_url).id)
    if body.playlist and body.playlist.name.strip():
        pl = body.playlist
        ids.append(jobs.enqueue_playlist(pl.name.strip(), _safe_cover(pl.cover_url),
                                         [t.model_dump() for t in pl.tracks]).id)
    return {"queued": ids}


@app.get("/api/downloads")
def downloads():
    return jobs.list_downloads()


@app.post("/api/downloads/clear")
def clear_downloads():
    jobs.clear_finished()
    return {"ok": True}
