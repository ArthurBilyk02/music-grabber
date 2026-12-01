"""Where files go in the music library, duplicate checks, tagging and Navidrome rescans."""
import hashlib
import os
import re
import secrets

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


def write_playlist(name: str, cover_url: str | None, tracks: list[dict]) -> tuple[str, int]:
    """Write Playlists/<name>.m3u (+ <name>.jpg cover) for Navidrome to import.

    Only songs that exist in the library are listed, in the original order."""
    pl_dir = os.path.join(config.MUSIC_DIR, "Playlists")
    os.makedirs(pl_dir, exist_ok=True)
    base = os.path.join(pl_dir, safe(name))
    lines, count = ["#EXTM3U", f"#PLAYLIST:{name}"], 0
    for t in tracks:
        path = find_existing(t)
        if not path:
            continue
        lines.append(f"#EXTINF:{int(t.get('duration') or -1)},{t['artist']} - {t['title']}")
        lines.append(os.path.relpath(path, pl_dir))
        count += 1
    with open(base + ".m3u", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if cover_url:
        try:
            r = requests.get(cover_url, timeout=15)
            if r.ok and r.content:
                ctype = r.headers.get("Content-Type", "")
                ext = ".png" if "png" in ctype else ".webp" if "webp" in ctype else ".jpg"
                with open(base + ext, "wb") as f:
                    f.write(r.content)
        except requests.RequestException:
            pass
    return base + ".m3u", count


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


def navidrome_rescan() -> bool:
    if not (config.NAVIDROME_URL and config.NAVIDROME_USER and config.NAVIDROME_PASSWORD):
        return False
    salt = secrets.token_hex(6)
    token = hashlib.md5((config.NAVIDROME_PASSWORD + salt).encode()).hexdigest()
    try:
        r = requests.get(f"{config.NAVIDROME_URL}/rest/startScan", timeout=15, params={
            "u": config.NAVIDROME_USER, "t": token, "s": salt,
            "v": "1.16.1", "c": "music-grabber", "f": "json",
        })
        return r.ok and '"ok"' in r.text
    except requests.RequestException:
        return False
