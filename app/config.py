"""Settings, read from environment variables (set them in docker-compose / .env)."""
import os

MUSIC_DIR = os.environ.get("MUSIC_DIR", "/music")
DATA_DIR = os.environ.get("DATA_DIR", "/data")

# How many YouTube search results to look at per song, and how many to offer.
SEARCH_POOL = int(os.environ.get("SEARCH_POOL", "10"))
CANDIDATES = int(os.environ.get("CANDIDATES", "3"))
SEARCH_THREADS = int(os.environ.get("SEARCH_THREADS", "6"))

# MP3 quality for ffmpeg: "0" = best VBR (~245kbps), or a bitrate like "320"
AUDIO_QUALITY = os.environ.get("AUDIO_QUALITY", "0")

# Optional: trigger a Navidrome rescan when the download queue finishes
NAVIDROME_URL = os.environ.get("NAVIDROME_URL", "").rstrip("/")
NAVIDROME_USER = os.environ.get("NAVIDROME_USER", "")
NAVIDROME_PASSWORD = os.environ.get("NAVIDROME_PASSWORD", "")
