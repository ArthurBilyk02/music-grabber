"""Offline tests: Spotify/YouTube network calls are mocked, everything else runs for real."""
import os
import subprocess
import sys
import tempfile
import time
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ.update(MUSIC_DIR=os.path.join(TMP, "music"), DATA_DIR=os.path.join(TMP, "data"),
                  SPOTIFY_CLIENT_ID="cid", SPOTIFY_CLIENT_SECRET="secret")
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from fastapi.testclient import TestClient  # noqa: E402
from mutagen.id3 import ID3  # noqa: E402

from app import jobs, library, spotify, youtube  # noqa: E402
from app.main import app  # noqa: E402


class Resp:
    def __init__(self, status, data=None, text=""):
        self.status_code, self._data, self.text, self.headers = status, data, text, {}
        self.ok = status < 400
    def json(self):
        return self._data


ALBUM = {"name": "Discovery", "album_type": "album", "total_tracks": 14, "release_date": "2001-03-12",
         "artists": [{"name": "Daft Punk"}], "images": [{"url": "https://i.scdn.co/image/abc"}]}
TRACK = {"id": "t1", "type": "track", "name": "One More Time", "track_number": 1, "disc_number": 1,
         "duration_ms": 320000, "artists": [{"name": "Daft Punk"}], "album": ALBUM}
SINGLE = {"id": "t2", "type": "track", "name": "Get Lucky", "track_number": 1, "disc_number": 1,
          "duration_ms": 248000, "artists": [{"name": "Daft Punk"}, {"name": "Pharrell Williams"}],
          "album": {"name": "Get Lucky", "album_type": "single", "total_tracks": 1, "release_date": "2013",
                    "artists": [{"name": "Daft Punk"}], "images": []}}


def make_mp3(path):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1", "-q:a", "9", path], check=True)


def test_parse_link():
    assert jobs.parse_link("https://open.spotify.com/playlist/5sRlijmsS6?si=88") == ("spotify", "playlist", "5sRlijmsS6")
    assert jobs.parse_link("https://open.spotify.com/intl-de/track/abc123") == ("spotify", "track", "abc123")
    assert jobs.parse_link("spotify:album:XYZ")[1:] == ("album", "XYZ")
    assert jobs.parse_link("https://youtu.be/dQw4w9WgXcQ")[0] == "youtube"
    assert jobs.parse_link("https://music.youtube.com/playlist?list=PL1")[0] == "youtube"
    try:
        jobs.parse_link("https://example.com")
        assert False
    except ValueError:
        pass


def test_normalise_and_paths():
    a, s = spotify.normalise(TRACK), spotify.normalise(SINGLE)
    assert a["album"] == "Discovery" and not a["is_single"] and a["year"] == "2001" and a["duration"] == 320
    assert s["is_single"] and s["artist"] == "Daft Punk, Pharrell Williams" and s["album_artist"] == "Daft Punk"
    assert library.target_stem(a).endswith("music/Daft Punk/Discovery/01 - One More Time")
    assert library.target_stem(s).endswith("music/Daft Punk/Get Lucky/01 - Get Lucky")
    evil = dict(a, album="../../etc", title="a/b:c")
    assert library.target_stem(evil).startswith(os.environ["MUSIC_DIR"] + "/Daft Punk/")
    assert "/" not in os.path.basename(library.target_stem(evil))


def test_playlist_items_shape_and_403():
    page = {"items": [{"item": TRACK}, {"track": SINGLE}, {"item": None},
                      {"item": {"type": "episode", "id": "e"}}], "next": None}
    with mock.patch.object(spotify, "_get", side_effect=[Resp(200, {"name": "Mix"}), Resp(200, page)]):
        name, tracks = spotify.get_playlist("p")
    assert name == "Mix" and [t["title"] for t in tracks] == ["One More Time", "Get Lucky"]
    with mock.patch.object(spotify, "_get", side_effect=[Resp(200, {"name": "X"}), Resp(403, {})]):
        try:
            spotify.get_playlist("p")
            assert False
        except spotify.SpotifyError as e:
            assert "own or collaborate" in str(e)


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


def test_guess_metadata():
    g = youtube.guess_metadata({"title": "Daft Punk - Around the World (Official Video)", "channel": "Daft Punk"})
    assert (g["artist"], g["title"], g["is_single"]) == ("Daft Punk", "Around the World", True)
    g = youtube.guess_metadata({"title": "Harder, Better", "channel": "Daft Punk - Topic"})
    assert g["artist"] == "Daft Punk"
    g = youtube.guess_metadata({"title": "Veridis Quo", "artist": "Daft Punk", "album": "Discovery", "track_number": 11})
    assert g["album"] == "Discovery" and not g["is_single"] and g["track_number"] == 11


def test_tagging():
    p = os.path.join(TMP, "t.mp3")
    make_mp3(p)
    with mock.patch("requests.get", return_value=Resp(200, None)) as g:
        g.return_value.content = b"\xff\xd8\xff fakejpeg"
        g.return_value.headers = {"Content-Type": "image/jpeg"}
        library.tag(p, spotify.normalise(TRACK))
    t = ID3(p)
    assert str(t["TIT2"]) == "One More Time" and str(t["TALB"]) == "Discovery" and str(t["TDRC"]) == "2001"
    assert t.getall("APIC")


def test_login_paste_flow():
    url = spotify.login_url()
    state = url.split("state=")[1]
    with mock.patch("requests.post", return_value=Resp(200, {"access_token": "A", "refresh_token": "R", "expires_in": 3600})):
        client = TestClient(app)
        r = client.post("/api/spotify/paste", json={"url": f"http://127.0.0.1:8095/callback?code=X&state={state}"})
        assert r.status_code == 200, r.text
        assert client.get("/api/status").json()["spotify_logged_in"]
        r = client.post("/api/spotify/paste", json={"url": f"http://127.0.0.1:8095/callback?code=X&state={state}"})
        assert r.status_code == 400  # state can only be used once


def test_end_to_end():
    def fake_download(url, stem, cb):
        cb(0.5)
        make_mp3(stem + ".mp3")
        return {"id": "vid", "title": "x"}

    cands = [{"video_id": "v1", "url": "https://www.youtube.com/watch?v=v1", "title": "OMT", "channel": "Daft Punk",
              "duration": 321, "view_count": 99, "thumbnail": ""}]
    with TestClient(app) as client, \
         mock.patch.object(spotify, "_get", side_effect=[Resp(200, {"name": "Mix"}),
                                                          Resp(200, {"items": [{"item": TRACK}, {"item": SINGLE}], "next": None})]), \
         mock.patch.object(youtube, "search", return_value=cands), \
         mock.patch.object(youtube, "download", side_effect=fake_download), \
         mock.patch.object(library, "tag") as tag, \
         mock.patch.object(library, "navidrome_rescan") as rescan:
        lid = client.post("/api/lookup", json={"url": "https://open.spotify.com/playlist/abc"}).json()["id"]
        for _ in range(50):
            lk = client.get(f"/api/lookup/{lid}").json()
            if lk["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        assert lk["status"] == "done", lk
        assert lk["total"] == 2 and lk["tracks"][0]["candidates"][0]["video_id"] == "v1"

        items = [{"video_url": t["candidates"][0]["url"], "track": t} for t in lk["tracks"]]
        assert client.post("/api/download", json={"items": items}).status_code == 200
        # same songs again → should be skipped as duplicates
        assert client.post("/api/download", json={"items": items}).status_code == 200
        for _ in range(100):
            dls = client.get("/api/downloads").json()
            if all(d["status"] in ("done", "skipped", "error") for d in dls):
                break
            time.sleep(0.1)
        statuses = sorted(d["status"] for d in dls)
        assert statuses == ["done", "done", "skipped", "skipped"], dls
        assert os.path.exists(os.path.join(os.environ["MUSIC_DIR"], "Daft Punk", "Discovery", "01 - One More Time.mp3"))
        assert os.path.exists(os.path.join(os.environ["MUSIC_DIR"], "Daft Punk", "Get Lucky", "01 - Get Lucky.mp3"))
        assert tag.call_count == 2 and rescan.called

        # a fresh lookup now marks them as already in the library
        with mock.patch.object(spotify, "_get", side_effect=[Resp(200, {"name": "Mix"}),
                                                              Resp(200, {"items": [{"item": TRACK}], "next": None})]):
            lid = client.post("/api/lookup", json={"url": "https://open.spotify.com/playlist/abc"}).json()["id"]
            time.sleep(0.5)
            assert client.get(f"/api/lookup/{lid}").json()["tracks"][0]["have"] is True

        bad = [{"video_url": "https://evil.example/x", "track": lk["tracks"][0]}]
        assert client.post("/api/download", json={"items": bad}).status_code == 400
        assert "Music Grabber" in client.get("/").text
