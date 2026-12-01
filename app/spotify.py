"""Reads Spotify links from the public embed page (no API keys, login or Premium needed).

The embed page (open.spotify.com/embed/<type>/<id>) carries the data for the player widget in a
__NEXT_DATA__ JSON block: names, artists, durations and cover art. Limits:
  * playlists show at most their first 100 songs
  * no album info for playlist songs (that comes from YouTube Music, see metadata.py)
  * private playlists can't be read
"""
import json
import re

import requests

EMBED = "https://open.spotify.com/embed/{kind}/{id}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
_NEXT = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)


class SpotifyError(Exception):
    pass


def _entity(kind: str, sid: str) -> dict:
    try:
        r = requests.get(EMBED.format(kind=kind, id=sid), timeout=20,
                         headers={"User-Agent": UA, "Accept-Language": "en"})
    except requests.RequestException as e:
        raise SpotifyError(f"Couldn't reach Spotify: {e}")
    if r.status_code == 404:
        raise SpotifyError(f"Spotify says that {kind} doesn't exist. If it's a private playlist, make it public first.")
    if r.status_code != 200:
        raise SpotifyError(f"Spotify returned HTTP {r.status_code} for that {kind}.")
    m = _NEXT.search(r.text)
    if not m:
        raise SpotifyError("Spotify's embed page has changed and couldn't be read. The app needs updating.")
    try:
        ent = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, json.JSONDecodeError):
        raise SpotifyError(f"Couldn't read that {kind}. If it's a private playlist, make it public first.")
    return ent


def best_image(ent: dict) -> str | None:
    """Largest cover image on the entity, upgraded to 640px where Spotify's URL scheme allows."""
    imgs = []
    for s in (ent.get("coverArt") or {}).get("sources") or []:
        imgs.append((s.get("width") or 0, s.get("url")))
    for s in (ent.get("visualIdentity") or {}).get("image") or []:
        imgs.append((s.get("maxWidth") or 0, s.get("url")))
    imgs = [i for i in imgs if i[1]]
    if not imgs:
        return None
    url = max(imgs, key=lambda i: i[0])[1]
    return url.replace("ab67616d00001e02", "ab67616d0000b273")  # album art 300px → 640px


def _year(ent: dict) -> str:
    return ((ent.get("releaseDate") or {}).get("isoString") or "")[:4]


def _track(title: str, artists: list[str], duration_ms: int, **extra) -> dict:
    artists = [a for a in artists if a] or ["Unknown Artist"]
    t = {
        "source": "spotify",
        "title": title or "Unknown",
        "artist": ", ".join(artists),
        "album_artist": artists[0],
        "album": "",            # filled in from YouTube Music unless known
        "is_single": True,
        "track_number": 1,
        "disc_number": 1,
        "year": "",
        "duration": round((duration_ms or 0) / 1000),
        "cover_url": None,
        "search_query": f"{artists[0]} - {title}",
        "needs_metadata": True,
    }
    t.update(extra)
    return t


def get_track(sid: str) -> tuple[str, list[dict], str | None]:
    e = _entity("track", sid)
    artists = [a.get("name") for a in e.get("artists") or []]
    t = _track(e.get("title") or e.get("name"), artists, e.get("duration"),
               year=_year(e), cover_url=best_image(e))
    return t["title"], [t], None


def get_album(sid: str) -> tuple[str, list[dict], str | None]:
    e = _entity("album", sid)
    name = e.get("title") or e.get("name") or "Album"
    album_artist = (e.get("subtitle") or "").split(", ")[0] or "Unknown Artist"
    cover = best_image(e)
    items = e.get("trackList") or []
    tracks = []
    for i, it in enumerate(items, 1):
        t = _track(it.get("title"), (it.get("subtitle") or "").split(", "), it.get("duration"),
                   album=name, album_artist=album_artist, is_single=len(items) == 1,
                   track_number=i, cover_url=cover, needs_metadata=False, album_year_lookup=True)
        tracks.append(t)
    if not tracks:
        raise SpotifyError("That album came back empty.")
    return name, tracks, cover


def get_playlist(sid: str) -> tuple[str, list[dict], str | None]:
    e = _entity("playlist", sid)
    name = e.get("title") or e.get("name") or "Playlist"
    tracks = []
    for it in e.get("trackList") or []:
        if it.get("entityType", "track") != "track":
            continue  # podcast episodes etc.
        tracks.append(_track(it.get("title"), (it.get("subtitle") or "").split(", "), it.get("duration")))
    if not tracks:
        raise SpotifyError("No songs came back for that playlist. If it's private, make it public first.")
    return name, tracks, best_image(e)
