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

from . import config, library, metadata, navidrome, spotify, youtube

SPOTIFY_RE = re.compile(r"(?:open\.spotify\.com/(?:intl-[a-z]+/)?(?:embed/)?|spotify:)(track|playlist|album)[/:]([A-Za-z0-9]+)")
YOUTUBE_RE = re.compile(r"(youtube\.com|youtu\.be)/", re.IGNORECASE)


def in_library(t: dict) -> str | None:
    """Where the song already is: a file path, "navidrome" if only Navidrome knows it, or None.

    Checks the files on disk (catches songs downloaded moments ago, before a scan) and then
    asks Navidrome, which goes by tags and so finds songs whatever their file or folder names."""
    path = library.find_existing(t)
    if path:
        return path
    if navidrome.configured():
        try:
            if navidrome.find_song_id(t):
                return "navidrome"
        except navidrome.NavidromeError as e:
            print(f"Navidrome check failed for {t.get('title')}: {e}")
    return None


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
        self.kind = ""            # track | album | playlist
        self.cover_url = None
        self.error = None
        self.tracks: list[dict] = []
        self.searched = 0
        self.created = time.time()

    def to_dict(self):
        return {"id": self.id, "status": self.status, "name": self.name, "kind": self.kind,
                "cover_url": self.cover_url, "error": self.error,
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


def _prepare_one(lk: Lookup, t: dict):
    """Album info from YouTube Music, library check, then the YouTube search."""
    if t.pop("needs_metadata", False):
        try:
            t.update(metadata.lookup(t))
        except Exception as e:
            print(f"YouTube Music lookup failed for {t['search_query']}: {e}")
        if not t["album"]:
            t["album"], t["is_single"] = t["title"], True
    t["have"] = bool(in_library(t))
    try:
        t["candidates"] = youtube.search(t["search_query"])
        t["search_error"] = None if t["candidates"] else "No results"
    except Exception as e:  # keep going with the rest of the playlist
        t["candidates"], t["search_error"] = [], str(e)[:200]
    lk.searched += 1


def _run_lookup(lk: Lookup, platform, kind, ident):
    try:
        if platform == "spotify":
            lk.kind = kind
            fetch = {"track": spotify.get_track, "album": spotify.get_album,
                     "playlist": spotify.get_playlist}[kind]
            lk.name, tracks, lk.cover_url = fetch(ident)
            if kind == "album" and tracks:
                year = metadata.album_year(tracks[0]["album_artist"], lk.name)
                for t in tracks:
                    t["year"] = year
                    t.pop("album_year_lookup", None)
        else:
            lk.name, tracks = youtube.list_url(ident)
            lk.kind = "playlist" if len(tracks) > 1 else "track"

        for i, t in enumerate(tracks):
            t["index"] = i
            if platform == "youtube":
                t["have"] = bool(in_library(t))
            else:
                t["candidates"] = None  # None = still searching

        lk.tracks = tracks
        if platform == "spotify":
            lk.status = "searching"
            list(_search_pool.map(lambda t: _prepare_one(lk, t), tracks))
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
        return {"id": self.id, "kind": "song", "title": self.track["title"], "artist": self.track["artist"],
                "album": self.track["album"], "status": self.status, "progress": round(self.progress, 2),
                "error": self.error, "path": self.path}

    def process(self):
        t = self.track
        existing = in_library(t)
        if existing:
            self.status, self.progress = "skipped", 1.0
            self.path = existing if existing != "navidrome" else None
            self.error = "Already in your library"
            return False

        tmp_dir = os.path.join(config.DATA_DIR, "tmp")
        os.makedirs(tmp_dir, exist_ok=True)
        tmp_stem = os.path.join(tmp_dir, self.id)
        try:
            self.status = "downloading"
            info = youtube.download(self.video_url, tmp_stem, lambda p: setattr(self, "progress", p))

            # For YouTube links the user didn't edit, the full video info often has proper
            # artist/album fields (YouTube Music "Topic" uploads) that the quick listing lacked.
            if t.get("source") == "youtube" and not t.get("edited"):
                t.update(youtube.guess_metadata(info))
                existing = in_library(t)
                if existing:
                    self.status, self.progress = "skipped", 1.0
                    self.path = existing if existing != "navidrome" else None
                    self.error = "Already in your library"
                    return False

            self.status, self.progress = "tagging", 0.95
            tmp_file = tmp_stem + ".mp3"
            library.tag(tmp_file, t)
            final = library.target_stem(t) + ".mp3"
            os.makedirs(os.path.dirname(final), exist_ok=True)
            shutil.move(tmp_file, final)
            self.path, self.status, self.progress = final, "done", 1.0
            return True
        except Exception as e:
            traceback.print_exc()
            self.status, self.error = "error", str(e)[:300]
            return False
        finally:
            for f in os.listdir(tmp_dir):
                if f.startswith(self.id):
                    try:
                        os.remove(os.path.join(tmp_dir, f))
                    except OSError:
                        pass


class PlaylistWrite:
    """Creates/updates the playlist in Navidrome. Runs after the playlist's downloads (the queue is FIFO)."""

    def __init__(self, name: str, cover_url: str | None, tracks: list[dict]):
        self.id = uuid.uuid4().hex[:12]
        self.name, self.cover_url, self.tracks = name, cover_url, tracks
        self.status, self.progress, self.error, self.path = "queued", 0.0, None, None
        self.created = time.time()

    def to_dict(self):
        return {"id": self.id, "kind": "playlist", "title": f"Playlist: {self.name}",
                "artist": "Navidrome playlist", "album": "", "status": self.status,
                "progress": self.progress, "error": self.error, "path": self.path}

    def process(self):
        try:
            self.status, self.progress = "syncing", 0.5
            self.error = "Waiting for Navidrome to finish scanning…"
            self.error = navidrome.sync_playlist(self.name, self.cover_url, self.tracks)
            self.status, self.progress = "done", 1.0
            return False  # nothing new on disk, no extra rescan needed
        except navidrome.NavidromeError as e:
            self.status, self.error = "error", str(e)
            return False
        except Exception as e:
            traceback.print_exc()
            self.status, self.error = "error", str(e)[:300]
            return False


_downloads: dict[str, object] = {}
_queue: "queue.Queue" = queue.Queue()
_rescan_pending = False


def _add(job):
    _downloads[job.id] = job
    _queue.put(job)
    return job


def enqueue(track: dict, video_url: str) -> Download:
    return _add(Download(track, video_url))


def enqueue_playlist(name: str, cover_url: str | None, tracks: list[dict]) -> PlaylistWrite:
    return _add(PlaylistWrite(name, cover_url, tracks))


def list_downloads():
    return [d.to_dict() for d in sorted(_downloads.values(), key=lambda x: x.created, reverse=True)]


def clear_finished():
    for k in [k for k, d in _downloads.items() if d.status in ("done", "skipped", "error")]:
        _downloads.pop(k, None)


def _worker():
    global _rescan_pending
    while True:
        job = _queue.get()
        if job.process():
            _rescan_pending = True
        if _queue.empty() and _rescan_pending:
            _rescan_pending = False
            navidrome.rescan()


def start_worker():
    threading.Thread(target=_worker, daemon=True).start()
