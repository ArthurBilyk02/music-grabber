"""Album / track number / year / cover lookups from YouTube Music (via ytmusicapi, no login)."""
import difflib
import re
import threading

from ytmusicapi import YTMusic

_local = threading.local()
_album_cache: dict[str, dict] = {}
_cache_lock = threading.Lock()


def _yt() -> YTMusic:
    if not hasattr(_local, "yt"):
        _local.yt = YTMusic(language="en")
    return _local.yt


def norm(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[\(\[][^\)\]]*(feat|ft\.|with|remaster|version|edit|mix)[^\)\]]*[\)\]]", "", s)
    s = re.sub(r"\s-\s.*(remaster|version|edit|mix).*$", "", s)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_loose(s: str) -> str:
    """Like norm(), but drops every bracketed part and any ' - ...' suffix:
    'Nightcall (Drive Original Movie Soundtrack)' and 'Nightcall - 2010 Version' both → 'nightcall'."""
    s = re.sub(r"[\(\[][^\)\]]*[\)\]]", "", s or "")
    s = re.sub(r"\s-\s.*$", "", s)
    return norm(s)


def same_title(a: str, b: str) -> bool:
    return bool(a and b) and (norm(a) == norm(b) or norm_loose(a) == norm_loose(b))


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def big_thumb(thumbs: list[dict]) -> str | None:
    if not thumbs:
        return None
    url = max(thumbs, key=lambda t: t.get("width") or 0).get("url")
    # googleusercontent images can be requested at any size
    return re.sub(r"=w\d+-h\d+", "=w1200-h1200", url) if url else None


def _album(browse_id: str) -> dict | None:
    with _cache_lock:
        if browse_id in _album_cache:
            return _album_cache[browse_id]
    try:
        a = _yt().get_album(browse_id)
    except Exception:
        a = None
    with _cache_lock:
        _album_cache[browse_id] = a
    return a


def _score(t: dict, r: dict) -> float:
    title = _sim(t["title"], r.get("title", ""))
    artists = " ".join(a.get("name", "") for a in r.get("artists") or [])
    artist = 1.0 if norm(t["album_artist"]) and norm(t["album_artist"]) in norm(artists) else _sim(t["album_artist"], artists)
    dur = r.get("duration_seconds") or 0
    dur_ok = 1.0 if t.get("duration") and dur and abs(dur - t["duration"]) <= 8 else 0.0
    return title * 2 + artist * 1.5 + dur_ok


def lookup(t: dict) -> dict:
    """Returns the fields to update on track t (album, album_artist, is_single, track_number, year, cover_url)."""
    results = _yt().search(f"{t['album_artist']} {t['title']}", filter="songs", limit=10)
    results = [r for r in results if r.get("album") and r["album"].get("id")]
    if not results:
        return {}
    best = max(results, key=lambda r: _score(t, r))
    if _sim(t["title"], best.get("title", "")) < 0.6:
        return {}  # nothing convincing; keep it as a single

    album = _album(best["album"]["id"])
    if not album:
        return {"album": best["album"]["name"], "is_single": False}

    track_number = 1
    for i, tr in enumerate(album.get("tracks") or [], 1):
        if tr.get("videoId") == best.get("videoId") or _sim(tr.get("title", ""), best.get("title", "")) > 0.9:
            track_number = tr.get("trackNumber") or i
            break

    album_artists = [a.get("name") for a in album.get("artists") or [] if a.get("name")]
    is_single = album.get("type") == "Single" or album.get("trackCount") == 1
    out = {
        "album": album.get("title") or best["album"]["name"],
        "is_single": is_single,
        "track_number": int(track_number),
        "year": str(t.get("year") or album.get("year") or ""),
        "cover_url": t.get("cover_url") or big_thumb(album.get("thumbnails")),
    }
    # The artist folder stays as Spotify's main artist; YouTube Music sometimes says "Various Artists".
    return out


def album_year(artist: str, album_name: str) -> str:
    """Year for a whole Spotify album link (the embed page doesn't include it)."""
    try:
        for r in _yt().search(f"{artist} {album_name}", filter="albums", limit=5):
            if _sim(r.get("title", ""), album_name) > 0.8 and r.get("year"):
                return str(r["year"])
    except Exception:
        pass
    return ""
