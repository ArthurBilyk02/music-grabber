"""Settings, read from environment variables (set them in docker-compose / .env)."""
import os

MUSIC_DIR = os.environ.get("MUSIC_DIR", "/music")
DATA_DIR = os.environ.get("DATA_DIR", "/data")

SPOTIFY_CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
SPOTIFY_CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")
# Must match a Redirect URI registered in the Spotify developer dashboard exactly.
# Spotify only accepts https://... or a loopback address like http://127.0.0.1:8095/callback
SPOTIFY_REDIRECT_URI = os.environ.get("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8095/callback")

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

TOKEN_FILE = os.path.join(DATA_DIR, "spotify_token.json")
