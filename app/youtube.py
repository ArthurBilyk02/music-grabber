"""YouTube search, link listing and audio download, all via yt-dlp."""
import re

import yt_dlp

from . import config

_TITLE_JUNK = re.compile(
    r"\s*[\(\[][^\)\]]*(official|lyric|lyrics|audio|video|visualizer|visualiser|hd|hq|4k|mv)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


def _base_opts(**extra):
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    opts.update(extra)
    return opts


def _candidate(e: dict) -> dict:
    vid = e.get("id")
    return {
        "video_id": vid,
        "url": e.get("webpage_url") or e.get("url") or f"https://www.youtube.com/watch?v={vid}",
        "title": e.get("title") or "",
        "channel": e.get("channel") or e.get("uploader") or "",
        "duration": int(e.get("duration") or 0),
        "view_count": int(e.get("view_count") or 0),
        "thumbnail": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
    }


def search(query: str) -> list[dict]:
    """Search YouTube and return the top CANDIDATES results by view count."""
    with yt_dlp.YoutubeDL(_base_opts(extract_flat=True)) as ydl:
        info = ydl.extract_info(f"ytsearch{config.SEARCH_POOL}:{query}", download=False)
    results = [_candidate(e) for e in (info.get("entries") or []) if e and e.get("id")]
    # Skip anything that is obviously not a song (live streams, hour-long mixes)
    results = [c for c in results if 0 < c["duration"] <= 20 * 60] or results
    results.sort(key=lambda c: c["view_count"], reverse=True)
    return results[: config.CANDIDATES]


def clean_title(title: str) -> str:
    return _TITLE_JUNK.sub("", title).strip()


def guess_metadata(e: dict) -> dict:
    """Best guess at artist / title / album for a YouTube video."""
    channel = (e.get("channel") or e.get("uploader") or "").strip()
    raw_title = e.get("track") or e.get("title") or "Unknown"
    title = clean_title(raw_title)
    artist = e.get("artist") or e.get("creator")

    if not artist:
        if channel.endswith(" - Topic"):
            artist = channel[: -len(" - Topic")]
        elif " - " in title:
            artist, title = [s.strip() for s in title.split(" - ", 1)]
        else:
            artist = re.sub(r"(VEVO|Official)$", "", channel, flags=re.IGNORECASE).strip() or "Unknown Artist"

    album = e.get("album") or ""
    year = str(e.get("release_year") or (e.get("upload_date") or "")[:4] or "")
    return {
        "title": title,
        "artist": artist,
        "album_artist": artist.split(",")[0].strip(),
        "album": album or title,
        "is_single": not album,
        "track_number": int(e.get("track_number") or 1),
        "disc_number": 1,
        "year": year,
    }


def list_url(url: str) -> tuple[str, list[dict]]:
    """Return (name, tracks) for a YouTube video or playlist link.

    Each track's only candidate is the video itself, so no searching is needed."""
    with yt_dlp.YoutubeDL(_base_opts(extract_flat="in_playlist", noplaylist=True)) as ydl:
        info = ydl.extract_info(url, download=False)

    entries = info.get("entries") if info.get("_type") == "playlist" else [info]
    name = info.get("title") or "YouTube"
    tracks = []
    for e in entries or []:
        if not e or not e.get("id") or e.get("title") in ("[Private video]", "[Deleted video]"):
            continue
        cand = _candidate(e)
        meta = guess_metadata(e)
        tracks.append({
            "source": "youtube",
            "source_id": e["id"],
            **meta,
            "duration": cand["duration"],
            "cover_url": None,
            "candidates": [cand],
        })
    return name, tracks


def download(video_url: str, out_path_noext: str, progress_cb=None) -> dict:
    """Download best audio and convert to MP3 at out_path_noext + '.mp3'. Returns yt-dlp info."""

    def hook(d):
        if progress_cb and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                progress_cb(min(d.get("downloaded_bytes", 0) / total * 0.9, 0.9))

    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "bestaudio/best",
        "outtmpl": out_path_noext + ".%(ext)s",
        "progress_hooks": [hook],
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": config.AUDIO_QUALITY,
        }],
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(video_url, download=True)
