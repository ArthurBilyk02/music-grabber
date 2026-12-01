"""Offline tests: Spotify/YouTube/YouTube Music network calls are mocked, everything else runs for real.

The Spotify fixtures mirror the real embed page structure (checked against open.spotify.com, Dec 2026)."""
import json
import os
import subprocess
import sys
import tempfile
import time
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ.update(MUSIC_DIR=os.path.join(TMP, "music"), DATA_DIR=os.path.join(TMP, "data"))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from fastapi.testclient import TestClient  # noqa: E402
from mutagen.id3 import ID3  # noqa: E402

from app import jobs, library, metadata, spotify, youtube  # noqa: E402
from app.main import app  # noqa: E402

MUSIC = os.environ["MUSIC_DIR"]


class Resp:
    def __init__(self, status, text="", content=b"", headers=None):
        self.status_code, self.text, self.content = status, text, content
        self.headers = headers or {}
        self.ok = status < 400


def embed_page(entity):
    data = {"props": {"pageProps": {"state": {"data": {"entity": entity}}}}}
    return Resp(200, f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>')


def item(title, artists, ms):
    return {"entityType": "track", "title": title, "subtitle": artists, "duration": ms, "uri": "spotify:track:x"}


PLAYLIST = {"type": "playlist", "title": "Arthur's Mix", "name": "Arthur's Mix",
            "coverArt": {"sources": [{"url": "https://i.scdn.co/image/pl", "width": None}]},
            "trackList": [item("One More Time", "Daft Punk", 320357),
                          item("Get Lucky", "Daft Punk, Pharrell Williams", 248000),
                          {"entityType": "episode", "title": "A podcast", "subtitle": "x", "duration": 1}]}
ALBUM = {"type": "album", "title": "Discovery", "subtitle": "Daft Punk", "releaseDate": None,
         "visualIdentity": {"image": [{"url": "https://image-cdn-ak.spotifycdn.com/image/ab67616d00001e02abc", "maxWidth": 300},
                                      {"url": "https://image-cdn-ak.spotifycdn.com/image/ab67616d00004851abc", "maxWidth": 64}]},
         "trackList": [item("One More Time", "Daft Punk", 320357), item("Aerodynamic", "Daft Punk", 212546)]}
TRACK = {"type": "track", "title": "Get Lucky (Radio Edit) [feat. Pharrell Williams and Nile Rodgers]",
         "artists": [{"name": "Daft Punk"}, {"name": "Pharrell Williams"}], "duration": 247632,
         "releaseDate": {"isoString": "2013-04-19T00:00:00Z"}}


class FakeYTM:
    def search(self, q, filter=None, limit=10):
        if filter == "albums":
            return [{"title": "Discovery", "year": "2001", "browseId": "MPREdisc"}]
        if "One More Time" in q:
            return [{"title": "One More Time (Live)", "artists": [{"name": "Someone"}], "duration_seconds": 400,
                     "album": {"name": "Alive", "id": "MPRElive"}, "videoId": "bad"},
                    {"title": "One More Time", "artists": [{"name": "Daft Punk"}], "duration_seconds": 320,
                     "album": {"name": "Discovery", "id": "MPREdisc"}, "videoId": "omt"}]
        if "Get Lucky" in q:
            return [{"title": "Get Lucky (feat. Pharrell Williams & Nile Rodgers)", "artists": [{"name": "Daft Punk"}],
                     "duration_seconds": 248, "album": {"name": "Get Lucky", "id": "MPREgl"}, "videoId": "gl"}]
        return []

    def get_album(self, bid):
        if bid == "MPREdisc":
            return {"title": "Discovery", "type": "Album", "year": "2001", "trackCount": 14,
                    "artists": [{"name": "Daft Punk"}],
                    "thumbnails": [{"url": "https://lh3.googleusercontent.com/x=w60-h60", "width": 60},
                                   {"url": "https://lh3.googleusercontent.com/x=w544-h544", "width": 544}],
                    "tracks": [{"videoId": "omt", "title": "One More Time", "trackNumber": 1}]}
        return {"title": "Get Lucky", "type": "Single", "year": "2013", "trackCount": 1,
                "thumbnails": [], "tracks": [{"videoId": "gl", "title": "Get Lucky", "trackNumber": 1}]}


def make_mp3(path):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1", "-q:a", "9", path], check=True)


def test_parse_link():
    assert jobs.parse_link("https://open.spotify.com/playlist/5sRlijmsS6?si=88") == ("spotify", "playlist", "5sRlijmsS6")
    assert jobs.parse_link("https://open.spotify.com/intl-de/track/abc123") == ("spotify", "track", "abc123")
    assert jobs.parse_link("https://open.spotify.com/embed/album/XYZ")[1:] == ("album", "XYZ")
    assert jobs.parse_link("https://youtu.be/dQw4w9WgXcQ")[0] == "youtube"
    try:
        jobs.parse_link("https://example.com")
        assert False
    except ValueError:
        pass


def test_embed_parsing():
    with mock.patch("requests.get", return_value=embed_page(PLAYLIST)):
        name, tracks, cover = spotify.get_playlist("p")
    assert name == "Arthur's Mix" and cover == "https://i.scdn.co/image/pl"
    assert [t["title"] for t in tracks] == ["One More Time", "Get Lucky"]  # podcast skipped
    assert tracks[1]["artist"] == "Daft Punk, Pharrell Williams" and tracks[1]["album_artist"] == "Daft Punk"
    assert tracks[0]["duration"] == 320 and tracks[0]["needs_metadata"]

    with mock.patch("requests.get", return_value=embed_page(ALBUM)):
        name, tracks, cover = spotify.get_album("a")
    assert cover.endswith("ab67616d0000b273abc")  # upgraded to 640px
    assert [(t["album"], t["track_number"], t["is_single"]) for t in tracks] == [("Discovery", 1, False), ("Discovery", 2, False)]

    with mock.patch("requests.get", return_value=embed_page(TRACK)):
        _, [t], _ = spotify.get_track("t")
    assert t["year"] == "2013" and t["artist"] == "Daft Punk, Pharrell Williams"

    with mock.patch("requests.get", return_value=Resp(200, "<html>changed</html>")):
        try:
            spotify.get_playlist("p")
            assert False
        except spotify.SpotifyError as e:
            assert "changed" in str(e)


def test_metadata_lookup():
    with mock.patch.object(metadata, "_yt", return_value=FakeYTM()):
        t = spotify._track("One More Time", ["Daft Punk"], 320357)
        m = metadata.lookup(t)
        assert m["album"] == "Discovery" and not m["is_single"] and m["track_number"] == 1 and m["year"] == "2001"
        assert m["cover_url"].endswith("=w1200-h1200")
        t = spotify._track("Get Lucky (Radio Edit) [feat. Pharrell Williams and Nile Rodgers]", ["Daft Punk"], 247632)
        m = metadata.lookup(t)
        assert m["is_single"] and m["album"] == "Get Lucky"
        assert metadata.lookup(spotify._track("Unknown Song", ["Nobody"], 1000)) == {}
        assert metadata.album_year("Daft Punk", "Discovery") == "2001"


def test_search_sorts_by_views():
    fake = {"entries": [
        {"id": "a", "title": "low", "duration": 200, "view_count": 10},
        {"id": "b", "title": "live 3h", "duration": 3 * 3600, "view_count": 10**9},
        {"id": "c", "title": "high", "duration": 210, "view_count": 5000},
        {"id": "d", "title": "mid", "duration": 205, "view_count": 900},
        {"id": "e", "title": "none", "duration": 205, "view_count": None},
    ]}
    with mock.patch("yt_dlp.YoutubeDL") as Y:
        Y.return_value.__enter__.return_value.extract_info.return_value = fake
        res = youtube.search("x")
    assert [c["title"] for c in res] == ["high", "mid", "low"]


def test_paths_and_duplicates():
    t = dict(spotify._track("Digital Love", ["Daft Punk"], 301000), album="Discovery", is_single=False, track_number=3)
    assert library.target_stem(t).endswith("music/Daft Punk/Discovery/03 - Digital Love")
    evil = dict(t, album="../../etc", title="a/b:c")
    assert library.target_stem(evil).startswith(MUSIC + "/Daft Punk/")
    # a copy filed under a different album still counts as "have"
    os.makedirs(f"{MUSIC}/Daft Punk/Alive 2007", exist_ok=True)
    open(f"{MUSIC}/Daft Punk/Alive 2007/07 - Digital Love.mp3", "w").close()
    assert library.find_existing(t).endswith("Alive 2007/07 - Digital Love.mp3")
    assert not library.already_have(dict(t, title="Digital"))  # no partial matches


def test_tagging():
    p = os.path.join(TMP, "t.mp3")
    make_mp3(p)
    with mock.patch("requests.get", return_value=Resp(200, content=b"\xff\xd8\xff jpg", headers={"Content-Type": "image/jpeg"})):
        library.tag(p, dict(spotify._track("One More Time", ["Daft Punk"], 1), album="Discovery", is_single=False, year="2001",
                            cover_url="https://i.scdn.co/x"))
    t = ID3(p)
    assert str(t["TIT2"]) == "One More Time" and str(t["TALB"]) == "Discovery" and t.getall("APIC")


def test_end_to_end_with_playlist():
    def fake_download(url, stem, cb):
        cb(0.5)
        make_mp3(stem + ".mp3")
        return {"id": "vid"}

    def fake_get(url, **kw):
        if "open.spotify.com" in url:
            return embed_page(PLAYLIST)
        return Resp(200, content=b"\xff\xd8\xff jpg", headers={"Content-Type": "image/jpeg"})  # cover images

    cands = [{"video_id": "v1", "url": "https://www.youtube.com/watch?v=v1", "title": "x", "channel": "Daft Punk",
              "duration": 321, "view_count": 99, "thumbnail": ""}]
    with TestClient(app) as client, \
         mock.patch("requests.get", side_effect=fake_get), \
         mock.patch.object(metadata, "_yt", return_value=FakeYTM()), \
         mock.patch.object(youtube, "search", return_value=cands), \
         mock.patch.object(youtube, "download", side_effect=fake_download), \
         mock.patch.object(library, "navidrome_rescan") as rescan:
        lid = client.post("/api/lookup", json={"url": "https://open.spotify.com/playlist/abc"}).json()["id"]
        for _ in range(50):
            lk = client.get(f"/api/lookup/{lid}").json()
            if lk["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert lk["status"] == "done", lk
        assert lk["kind"] == "playlist" and lk["cover_url"] == "https://i.scdn.co/image/pl"
        omt, gl = lk["tracks"]
        assert (omt["album"], omt["is_single"]) == ("Discovery", False) and gl["is_single"]

        # download only the first song, but create the playlist with both
        body = {"items": [{"video_url": omt["candidates"][0]["url"], "track": omt}],
                "playlist": {"name": lk["name"], "cover_url": lk["cover_url"], "tracks": lk["tracks"]}}
        assert client.post("/api/download", json=body).status_code == 200
        for _ in range(100):
            dls = client.get("/api/downloads").json()
            if all(d["status"] in ("done", "skipped", "error") for d in dls):
                break
            time.sleep(0.1)
        assert sorted(d["status"] for d in dls) == ["done", "done"], dls
        assert os.path.exists(f"{MUSIC}/Daft Punk/Discovery/01 - One More Time.mp3")
        m3u = open(f"{MUSIC}/Playlists/Arthur's Mix.m3u").read()
        assert "#PLAYLIST:Arthur's Mix" in m3u and "../Daft Punk/Discovery/01 - One More Time.mp3" in m3u
        assert "Get Lucky" not in m3u  # not downloaded, so not listed
        assert os.path.exists(f"{MUSIC}/Playlists/Arthur's Mix.jpg")
        assert rescan.called

        bad = {"items": [{"video_url": "https://evil.example/x", "track": omt}]}
        assert client.post("/api/download", json=bad).status_code == 400
        assert "Music Grabber" in client.get("/").text
