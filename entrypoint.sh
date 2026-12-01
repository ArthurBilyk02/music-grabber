#!/bin/sh
# YouTube breaks old yt-dlp versions often, so update it every time the container starts.
pip install --no-cache-dir --quiet --upgrade "yt-dlp[default]" || echo "yt-dlp update failed, using installed version"
exec uvicorn app.main:app --host 0.0.0.0 --port 8095 --workers 1
