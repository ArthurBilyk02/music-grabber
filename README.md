# Music Grabber

A small self-hosted web app. You paste a Spotify or YouTube link (song, album or playlist). For each song it shows the **top 3 YouTube results by view count**, and you tick the songs and pick the version you want. The chosen songs are downloaded as MP3s, tagged with cover art and sorted into your Navidrome library:

```
/mnt/media/music/Artist/Album/01 - Song.mp3     ← album tracks
/mnt/media/music/Artist/Song/01 - Song.mp3      ← singles
```

**No Spotify account, API keys or Premium needed.** Spotify links are read from Spotify's public embed page (the player widget websites use). Album, track number and year come from YouTube Music.

## Install on the Docker LXC

```bash
git clone https://github.com/ArthurBilyk02/music-grabber.git /opt/music-grabber
cd /opt/music-grabber
cp .env.example .env
nano .env                 # Navidrome details (optional)
docker compose up -d --build
```

Open `http://192.168.0.192:8095`.

### Updating

```bash
cd /opt/music-grabber
git pull
docker compose up -d --build
```

## Using it

1. Paste a link and click **Find songs**.
2. Spotify songs are looked up on YouTube Music (for album info) and YouTube (for 3 versions to choose from). Songs you already have show as **In library** and aren't ticked.
3. Check the picks. A yellow **(+Xs vs Spotify)** usually means a music video with an intro. **Edit details** fixes a wrong album, title or artist.
4. For playlists, tick **Also create this playlist in Navidrome** if you want it. After the downloads finish, the app waits for Navidrome to scan. It then creates a normal, **editable** playlist under your Navidrome user, with every song from the playlist that's in your library, and uploads the Spotify cover. Running the same playlist again only **adds** songs that are missing, so your own edits are kept. The cover is only set when the playlist is first created. This needs `NAVIDROME_URL`, `NAVIDROME_USER` and `NAVIDROME_PASSWORD` in `.env`.
5. Click **Download**.

## Limits

- **Playlists: first 100 songs only.** That's all Spotify's public page shows. Split longer playlists.
- **Private playlists can't be read.** Make them public, at least while you grab them.
- **Album guesses come from YouTube Music**, so now and then you'll get a deluxe edition or compilation. Fix it with **Edit details** before downloading.
- **The embed page is unofficial.** If Spotify changes it, Spotify links will show "embed page has changed" until the app is updated. YouTube links keep working regardless.
- Playlist covers need Navidrome **0.61 or newer**. On older versions the playlist is still created, just without the cover.

## Notes

- yt-dlp updates itself each time the container starts, because YouTube regularly breaks old versions. If downloads start failing, `docker compose restart` is the first thing to try.
- YouTube links: each video is used as-is (no search). The app guesses artist and title from the video, and you can fix them with **Edit details**.
- A YouTube link like `watch?v=…&list=…` downloads just that one video. To get the whole playlist, use the `playlist?list=…` link.
- There's no password on the app, so keep it on your LAN or Tailscale, or add an Access List in Nginx Proxy Manager. Don't expose it to the internet.
