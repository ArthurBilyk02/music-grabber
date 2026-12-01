"""Background work: turning a link into a track list with YouTube matches, and the download queue."""
import os
import queue
import re
import shutil
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import config, library, spotify, youtube

SPOTIFY_RE = re.compile(r"(?:open\.spotify\.com/(?:intl-[a-z]+/)?|spotify:)(track|playlist|album)[/:]([A-Za-z0-9]+)")
YOUTUBE_RE = re.compile(r"(youtube\.com|youtu\.be)/", re.IGNORECASE)


def parse_link(url: str):
    url = url.strip()
    m = SPOTIFY_RE.search(url)
    if m:
        return "spotify", m.group(1), m.group(2)
    if YOUTUBE_RE.search(url):
        return "youtube", None, url
    raise ValueError("That doesn't look like a Spotify or YouTube link.")


# ── Resolving a link ──────────────────────────────────────────────────────────

class Lookup:
    def __init__(self, url):
        self.id = uuid.uuid4().hex[:12]
        self.url = url
        self.status = "loading"   # loading → searching → done | error
        self.name = ""
        self.error = None
        self.tracks: list[dict] = []
        self.searched = 0
        self.created = time.time()

    def to_dict(self):
        return {"id": self.id, "status": self.status, "name": self.name, "error": self.error,
                "searched": self.searched, "total": len(self.tracks), "tracks": self.tracks}


_lookups: dict[str, Lookup] = {}
_search_pool = ThreadPoolExecutor(max_workers=config.SEARCH_THREADS)


def start_lookup(url: str) -> Lookup:
    platform, kind, ident = parse_link(url)  # raises ValueError for bad links
    lk = Lookup(url)
    _lookups[lk.id] = lk
    for old in sorted(_lookups.values(), key=lambda x: x.created)[:-20]:
        _lookups.pop(old.id, None)
    threading.Thread(target=_run_lookup, args=(lk, platform, kind, ident), daemon=True).start()
    return lk


def get_lookup(lookup_id: str):
    return _lookups.get(lookup_id)


def _search_one(lk: Lookup, t: dict):
    try:
        t["candidates"] = youtube.search(t["search_query"])
        t["search_error"] = None if t["candidates"] else "No results"
    except Exception as e:  # keep going with the rest of the playlist
        t["candidates"], t["search_error"] = [], str(e)[:200]
    lk.searched += 1


def _run_lookup(lk: Lookup, platform, kind, ident):
    try:
        if platform == "spotify":
            fetch = {"track": spotify.get_track, "album": spotify.get_album,
                     "playlist": spotify.get_playlist}[kind]
            lk.name, tracks = fetch(ident)
        else:
            lk.name, tracks = youtube.list_url(ident)

        for i, t in enumerate(tracks):
            t["index"] = i
            t["have"] = library.already_have(t)
            t.setdefault("candidates", None)  # None = still searching

        lk.tracks = tracks
        if platform == "spotify":
            lk.status = "searching"
            list(_search_pool.map(lambda t: _search_one(lk, t), tracks))
        else:
            lk.searched = len(tracks)
        lk.status = "done"
    except (spotify.SpotifyError, ValueError) as e:
        lk.status, lk.error = "error", str(e)
    except Exception as e:
        traceback.print_exc()
        lk.status, lk.error = "error", f"Something went wrong: {e}"


# ── Download queue ────────────────────────────────────────────────────────────

class Download:
    def __init__(self, track: dict, video_url: str):
        self.id = uuid.uuid4().hex[:12]
        self.track = track
        self.video_url = video_url
        self.status = "queued"   # queued → downloading → tagging → done | skipped | error
        self.progress = 0.0
        self.error = None
        self.path = None
        self.created = time.time()

    def to_dict(self):
        return {"id": self.id, "title": self.track["title"], "artist": self.track["artist"],
                "album": self.track["album"], "status": self.status, "progress": round(self.progress, 2),
                "error": self.error, "path": self.path}


_downloads: dict[str, Download] = {}
_queue: "queue.Queue[Download]" = queue.Queue()
_rescan_pending = False


def enqueue(track: dict, video_url: str) -> Download:
    d = Download(track, video_url)
    _downloads[d.id] = d
    _queue.put(d)
    return d


def list_downloads():
    return [d.to_dict() for d in sorted(_downloads.values(), key=lambda x: x.created, reverse=True)]


def clear_finished():
    for k in [k for k, d in _downloads.items() if d.status in ("done", "skipped", "error")]:
        _downloads.pop(k, None)


def _process(d: Download):
    global _rescan_pending
    t = d.track
    if library.already_have(t):
        d.status, d.progress = "skipped", 1.0
        d.error = "Already in your library"
        return

    tmp_dir = os.path.join(config.DATA_DIR, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    tmp_stem = os.path.join(tmp_dir, d.id)
    try:
        d.status = "downloading"
        info = youtube.download(d.video_url, tmp_stem, lambda p: setattr(d, "progress", p))

        # For YouTube links the user didn't edit, the full video info often has proper
        # artist/album fields (YouTube Music "Topic" uploads) that the quick listing lacked.
        if t.get("source") == "youtube" and not t.get("edited"):
            t.update(youtube.guess_metadata(info))
            if library.already_have(t):
                d.status, d.progress, d.error = "skipped", 1.0, "Already in your library"
                return

        d.status, d.progress = "tagging", 0.95
        tmp_file = tmp_stem + ".mp3"
        library.tag(tmp_file, t)
        final = library.target_stem(t) + ".mp3"
        os.makedirs(os.path.dirname(final), exist_ok=True)
        shutil.move(tmp_file, final)
        d.path, d.status, d.progress = final, "done", 1.0
        _rescan_pending = True
    except Exception as e:
        traceback.print_exc()
        d.status, d.error = "error", str(e)[:300]
    finally:
        for f in os.listdir(tmp_dir):
            if f.startswith(d.id):
                try:
                    os.remove(os.path.join(tmp_dir, f))
                except OSError:
                    pass


def _worker():
    global _rescan_pending
    while True:
        d = _queue.get()
        _process(d)
        if _queue.empty() and _rescan_pending:
            _rescan_pending = False
            library.navidrome_rescan()


def start_worker():
    threading.Thread(target=_worker, daemon=True).start()
