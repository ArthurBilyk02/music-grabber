"""Spotify login (Authorization Code flow) and track lookups.

Notes on Spotify's 2026 developer-mode rules:
  * Playlist contents come from GET /playlists/{id}/items (the old /tracks endpoint is gone),
    and each entry's track is under "item" (older responses used "track").
  * Contents are only returned for playlists the logged-in user owns or collaborates on.
"""
import base64
import json
import os
import secrets
import threading
import time
import urllib.parse

import requests

from . import config

API = "https://api.spotify.com/v1"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
SCOPES = "playlist-read-private playlist-read-collaborative"

_lock = threading.Lock()
_pending_states: set[str] = set()


class SpotifyError(Exception):
    pass


# ── Token storage ─────────────────────────────────────────────────────────────

def _load_token():
    try:
        with open(config.TOKEN_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _save_token(tok):
    os.makedirs(os.path.dirname(config.TOKEN_FILE), exist_ok=True)
    tmp = config.TOKEN_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(tok, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, config.TOKEN_FILE)


def _basic_auth():
    raw = f"{config.SPOTIFY_CLIENT_ID}:{config.SPOTIFY_CLIENT_SECRET}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


def configured() -> bool:
    return bool(config.SPOTIFY_CLIENT_ID and config.SPOTIFY_CLIENT_SECRET)


def logged_in() -> bool:
    tok = _load_token()
    return bool(tok and tok.get("refresh_token"))


def logout():
    try:
        os.remove(config.TOKEN_FILE)
    except FileNotFoundError:
        pass


# ── Login flow ────────────────────────────────────────────────────────────────

def login_url() -> str:
    state = secrets.token_urlsafe(16)
    _pending_states.add(state)
    params = {
        "response_type": "code",
        "client_id": config.SPOTIFY_CLIENT_ID,
        "scope": SCOPES,
        "redirect_uri": config.SPOTIFY_REDIRECT_URI,
        "state": state,
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(params)


def finish_login(code: str, state: str):
    if state not in _pending_states:
        raise SpotifyError("Login link expired or didn't come from this app. Start the login again.")
    _pending_states.discard(state)
    r = requests.post(TOKEN_URL, headers=_basic_auth(), timeout=15, data={
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": config.SPOTIFY_REDIRECT_URI,
    })
    if r.status_code != 200:
        raise SpotifyError(f"Spotify refused the login: {r.text}")
    tok = r.json()
    tok["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
    _save_token(tok)


def finish_login_from_url(pasted: str):
    """Accepts the full URL the browser ended up on after logging in."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(pasted.strip()).query)
    if "error" in q:
        raise SpotifyError(f"Spotify returned an error: {q['error'][0]}")
    if "code" not in q or "state" not in q:
        raise SpotifyError("That URL doesn't contain a login code. Copy the whole address from the address bar.")
    finish_login(q["code"][0], q["state"][0])


def _access_token() -> str:
    with _lock:
        tok = _load_token()
        if not tok:
            raise SpotifyError("Not logged in to Spotify yet. Use the Log in button at the top.")
        if time.time() < tok.get("expires_at", 0):
            return tok["access_token"]
        r = requests.post(TOKEN_URL, headers=_basic_auth(), timeout=15, data={
            "grant_type": "refresh_token",
            "refresh_token": tok["refresh_token"],
        })
        if r.status_code != 200:
            raise SpotifyError("Spotify login has expired. Log in again.")
        new = r.json()
        tok["access_token"] = new["access_token"]
        tok["expires_at"] = time.time() + new.get("expires_in", 3600) - 60
        if new.get("refresh_token"):
            tok["refresh_token"] = new["refresh_token"]
        _save_token(tok)
        return tok["access_token"]


def _get(path_or_url: str, params=None):
    url = path_or_url if path_or_url.startswith("http") else API + path_or_url
    for _ in range(3):
        r = requests.get(url, params=params, timeout=20,
                         headers={"Authorization": f"Bearer {_access_token()}"})
        if r.status_code == 429:  # rate limited
            time.sleep(min(int(r.headers.get("Retry-After", "2")), 30))
            continue
        return r
    return r


# ── Normalising track data ────────────────────────────────────────────────────

def normalise(track: dict, album: dict | None = None) -> dict:
    album = album or track.get("album") or {}
    artists = [a["name"] for a in track.get("artists", [])] or ["Unknown Artist"]
    album_artists = [a["name"] for a in album.get("artists", [])] or artists
    images = album.get("images") or []
    album_type = album.get("album_type", "album")
    title = track.get("name", "Unknown")
    return {
        "source": "spotify",
        "source_id": track.get("id"),
        "title": title,
        "artist": ", ".join(artists),
        "album_artist": album_artists[0],
        "album": album.get("name") or title,
        "is_single": album_type == "single" and album.get("total_tracks", 1) == 1,
        "track_number": track.get("track_number", 1),
        "disc_number": track.get("disc_number", 1),
        "year": (album.get("release_date") or "")[:4],
        "duration": round(track.get("duration_ms", 0) / 1000),
        "cover_url": images[0]["url"] if images else None,
        "search_query": f"{artists[0]} - {title}",
    }


# ── Public lookups ────────────────────────────────────────────────────────────

def get_track(track_id: str) -> tuple[str, list[dict]]:
    r = _get(f"/tracks/{track_id}")
    if r.status_code != 200:
        raise SpotifyError(f"Couldn't load that Spotify track (HTTP {r.status_code}).")
    t = r.json()
    return t["name"], [normalise(t)]


def get_album(album_id: str) -> tuple[str, list[dict]]:
    r = _get(f"/albums/{album_id}")
    if r.status_code != 200:
        raise SpotifyError(f"Couldn't load that Spotify album (HTTP {r.status_code}).")
    album = r.json()
    tracks, page = [], album.get("tracks", {})
    while page:
        tracks += [normalise(t, album) for t in page.get("items", []) if t]
        nxt = page.get("next")
        page = _get(nxt).json() if nxt else None
    return album.get("name", "Album"), tracks


def get_playlist(playlist_id: str) -> tuple[str, list[dict]]:
    meta = _get(f"/playlists/{playlist_id}", params={"fields": "name,owner(display_name)"})
    name = meta.json().get("name", "Playlist") if meta.status_code == 200 else "Playlist"

    r = _get(f"/playlists/{playlist_id}/items", params={"limit": 50})
    if r.status_code in (403, 404):
        raise SpotifyError(
            "Spotify won't share the songs in this playlist. Spotify only lets this kind of app read "
            "playlists you own or collaborate on, so copy the songs into one of your own playlists "
            "(select all → Add to playlist) and paste that link instead.")
    if r.status_code != 200:
        raise SpotifyError(f"Couldn't load that playlist (HTTP {r.status_code}).")

    tracks, page = [], r.json()
    while page:
        for entry in page.get("items", []):
            t = entry.get("item") or entry.get("track")
            # skip podcast episodes, local files and removed tracks
            if not t or t.get("type", "track") != "track" or t.get("is_local") or not t.get("id"):
                continue
            tracks.append(normalise(t))
        nxt = page.get("next")
        page = _get(nxt).json() if nxt else None

    if not tracks:
        raise SpotifyError(
            "No songs came back for this playlist. If it isn't yours, Spotify hides its contents from "
            "this kind of app. Copy the songs into one of your own playlists and use that link.")
    return name, tracks
