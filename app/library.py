"""Where files go in the music library, duplicate checks, tagging and Navidrome rescans."""
import os
import re

import requests
from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK, ID3NoHeaderError

from . import config

_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe(name: str) -> str:
    name = _BAD.sub("_", (name or "").strip()).strip(" .")
    return name[:150] or "Unknown"


def target_dir(t: dict) -> str:
    folder = t["title"] if t.get("is_single") else t["album"]
    return os.path.join(config.MUSIC_DIR, safe(t.get("album_artist") or t["artist"]), safe(folder))


def target_stem(t: dict) -> str:
    """Full path without the .mp3 extension."""
    num = f"{int(t.get('track_number') or 1):02d}"
    if int(t.get("disc_number") or 1) > 1:
        num = f"{t['disc_number']}-{num}"
    return os.path.join(target_dir(t), f"{num} - {safe(t['title'])}")


_NUM_PREFIX = re.compile(r"^\d+(-\d+)? - ")


def find_existing(t: dict) -> str | None:
    """Path of this song if it's already anywhere under the artist's folder, else None.

    Matches on the file name ("03 - Title.mp3" → "Title"), so a song filed under a different
    album than this time's guess is still found."""
    want = safe(t["title"]).lower()
    artist_dirs = {safe(t.get("album_artist") or t["artist"]), safe(t["artist"].split(",")[0])}
    for a in artist_dirs:
        root = os.path.join(config.MUSIC_DIR, a)
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                stem, ext = os.path.splitext(f)
                if ext.lower() == ".mp3" and _NUM_PREFIX.sub("", stem).lower() == want:
                    return os.path.join(dirpath, f)
    return None


def already_have(t: dict) -> bool:
    return find_existing(t) is not None


def tag(path: str, t: dict):
    try:
        ID3(path).delete()  # drop whatever YouTube/ffmpeg left behind
    except ID3NoHeaderError:
        pass
    tags = ID3()
    tags.add(TIT2(encoding=3, text=t["title"]))
    tags.add(TPE1(encoding=3, text=t["artist"]))
    tags.add(TPE2(encoding=3, text=t.get("album_artist") or t["artist"]))
    tags.add(TALB(encoding=3, text=t["title"] if t.get("is_single") else t["album"]))
    tags.add(TRCK(encoding=3, text=str(t.get("track_number") or 1)))
    tags.add(TPOS(encoding=3, text=str(t.get("disc_number") or 1)))
    if t.get("year"):
        tags.add(TDRC(encoding=3, text=str(t["year"])))
    if t.get("cover_url"):
        try:
            r = requests.get(t["cover_url"], timeout=15)
            if r.ok:
                mime = r.headers.get("Content-Type", "image/jpeg").split(";")[0]
                tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=r.content))
        except requests.RequestException:
            pass
    tags.save(path, v2_version=3)
