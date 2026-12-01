FROM python:3.12-slim

# ffmpeg converts to MP3; deno is the JavaScript runtime yt-dlp needs for YouTube
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY entrypoint.sh .
RUN chmod +x entrypoint.sh

ENV MUSIC_DIR=/music DATA_DIR=/data PYTHONUNBUFFERED=1
EXPOSE 8095
ENTRYPOINT ["./entrypoint.sh"]
