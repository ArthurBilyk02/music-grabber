"""Talking to Navidrome: rescans, finding songs, and creating normal (editable) playlists with a cover.

Uses the Subsonic API for scans/search/playlists, and Navidrome's own API for the cover upload
(POST /api/playlist/{id}/image, Navidrome 0.61+).
"""
import hashlib
import secrets
import time

import requests

from . import config, metadata


class NavidromeError(Exception):
    pass


def configured() -> bool:
    return bool(config.NAVIDROME_URL and config.NAVIDROME_USER and config.NAVIDROME_PASSWORD)


def _auth() -> dict:
    salt = secrets.token_hex(6)
    token = hashlib.md5((config.NAVIDROME_PASSWORD + salt).encode()).hexdigest()
    return {"u": config.NAVIDROME_USER, "t": token, "s": salt,
            "v": "1.16.1", "c": "music-grabber", "f": "json"}


def _sub(endpoint: str, params: list[tuple] | None = None, post: bool = False) -> dict:
    url = f"{config.NAVIDROME_URL}/rest/{endpoint}"
    data = list(_auth().items()) + list(params or [])
    try:
        r = (requests.post(url, data=data, timeout=30) if post
             else requests.get(url, params=data, timeout=30))
        body = r.json()["subsonic-response"]
    except (requests.RequestException, ValueError, KeyError) as e:
        raise NavidromeError(f"Couldn't reach Navidrome at {config.NAVIDROME_URL}: {e}")
    if body.get("status") != "ok":
        raise NavidromeError(f"Navidrome said: {body.get('error', {}).get('message', 'unknown error')}")
    return body


# ── Scanning ──────────────────────────────────────────────────────────────────

def rescan() -> bool:
    if not configured():
        return False
    try:
        _sub("startScan")
        return True
    except NavidromeError:
        return False


def rescan_and_wait(timeout: int = 900):
    _sub("startScan")
    time.sleep(2)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _sub("getScanStatus").get("scanStatus", {}).get("scanning"):
            return
        time.sleep(3)
    raise NavidromeError("Navidrome's scan took too long. Try creating the playlist again in a few minutes.")


# ── Finding songs ─────────────────────────────────────────────────────────────

def _search(query: str) -> list[dict]:
    if not query.strip():
        return []
    res = _sub("search3", [("query", query), ("songCount", 40), ("albumCount", 0), ("artistCount", 0)])
    return res.get("searchResult3", {}).get("song", [])


def find_song_id(t: dict) -> str | None:
    """Best match in Navidrome for a track, going by the tags Navidrome has (not file names).

    A song counts as the same if the title matches (ignoring "(feat. …)", "(Remastered)", etc.)
    and either the artist matches or the length is within 3 seconds (covers artists whose
    name is spelled differently, e.g. Cyrillic vs Latin)."""
    songs = _search(t["title"])
    loose = metadata.norm_loose(t["title"])
    if loose and loose != metadata.norm(t["title"]):
        seen = {s["id"] for s in songs}
        songs += [s for s in _search(loose) if s["id"] not in seen]

    want_artists = [metadata.norm(a) for a in t["artist"].split(",") if a.strip()]
    if t.get("album_artist"):
        want_artists.append(metadata.norm(t["album_artist"]))
    best, best_score = None, 0.0
    for s in songs:
        if not metadata.same_title(t["title"], s.get("title", "")):
            continue
        artists = metadata.norm(f"{s.get('artist', '')} {s.get('albumArtist', '')} {s.get('displayArtist', '')}")
        artist_ok = any(a and a in artists for a in want_artists)
        dur_ok = bool(t.get("duration") and s.get("duration") and abs(s["duration"] - t["duration"]) <= 3)
        if not (artist_ok or dur_ok):
            continue
        score = 1.0 + (1 if artist_ok else 0)
        if t.get("album") and metadata.norm(s.get("album", "")) == metadata.norm(t["album"]):
            score += 1
        if t.get("duration") and s.get("duration") and abs(s["duration"] - t["duration"]) <= 10:
            score += 0.5
        if score > best_score:
            best, best_score = s["id"], score
    return best


# ── Playlists ─────────────────────────────────────────────────────────────────

def _my_playlist(name: str) -> dict | None:
    pls = _sub("getPlaylists").get("playlists", {}).get("playlist", [])
    for p in pls:
        if p.get("name") == name and p.get("owner") == config.NAVIDROME_USER:
            return p
    return None


def upload_cover(playlist_id: str, cover_url: str) -> bool:
    """Download the cover and upload it to Navidrome (needs Navidrome 0.61+)."""
    try:
        img = requests.get(cover_url, timeout=20)
        if not img.ok or not img.content:
            return False
        ctype = img.headers.get("Content-Type", "image/jpeg").split(";")[0]
        ext = {"image/png": "png", "image/webp": "webp"}.get(ctype, "jpg")
        login = requests.post(f"{config.NAVIDROME_URL}/auth/login", timeout=20,
                              json={"username": config.NAVIDROME_USER, "password": config.NAVIDROME_PASSWORD})
        token = login.json().get("token") if login.ok else None
        if not token:
            return False
        r = requests.post(f"{config.NAVIDROME_URL}/api/playlist/{playlist_id}/image", timeout=30,
                          headers={"X-ND-Authorization": f"Bearer {token}"},
                          files={"image": (f"cover.{ext}", img.content, ctype)})
        return r.ok
    except (requests.RequestException, ValueError):
        return False


def sync_playlist(name: str, cover_url: str | None, tracks: list[dict]) -> str:
    """Create the playlist (or add missing songs to an existing one of the same name).

    Returns a short summary for the downloads panel."""
    if not configured():
        raise NavidromeError("Set NAVIDROME_URL, NAVIDROME_USER and NAVIDROME_PASSWORD in .env to create playlists.")

    rescan_and_wait()  # so songs downloaded a moment ago are findable

    ids, missing = [], 0
    for t in tracks:
        sid = find_song_id(t)
        if sid and sid not in ids:
            ids.append(sid)
        elif not sid:
            missing += 1
    if not ids:
        raise NavidromeError("None of the playlist's songs were found in Navidrome.")

    existing = _my_playlist(name)
    if existing:
        current = _sub("getPlaylist", [("id", existing["id"])]).get("playlist", {}).get("entry", [])
        have = {e["id"] for e in current}
        to_add = [i for i in ids if i not in have]
        if to_add:
            _sub("updatePlaylist", [("playlistId", existing["id"])] + [("songIdToAdd", i) for i in to_add], post=True)
        summary = f"Updated: added {len(to_add)} new song{'s' if len(to_add) != 1 else ''}"
    else:
        created = _sub("createPlaylist", [("name", name)] + [("songId", i) for i in ids], post=True)
        pid = created.get("playlist", {}).get("id") or (_my_playlist(name) or {}).get("id")
        summary = f"Created with {len(ids)} song{'s' if len(ids) != 1 else ''}"
        if pid and cover_url:
            summary += ", cover added" if upload_cover(pid, cover_url) else ", cover upload failed (needs Navidrome 0.61+)"
    if missing:
        summary += f"; {missing} not in your library"
    return summary
