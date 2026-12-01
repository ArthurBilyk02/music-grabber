# Music Grabber

A small self-hosted web app. You paste a Spotify or YouTube link (song, album or playlist). For each Spotify song it shows the **top 3 YouTube results by view count**, and you tick the songs and pick the version you want. The chosen songs are downloaded as MP3s, tagged (with Spotify cover art) and sorted into your Navidrome library:

```
/mnt/media/music/Artist/Album/01 - Song.mp3     ← album tracks
/mnt/media/music/Artist/Song/01 - Song.mp3      ← singles
```

Songs already in the library are greyed out and skipped. When the queue finishes, Navidrome is told to rescan if you've set that up.

## 1. Spotify app settings

1. Open <https://developer.spotify.com/dashboard> and select your existing app.
2. Go to **Settings → Redirect URIs** and add exactly `http://127.0.0.1:8095/callback`, then save.
3. Copy the **Client ID** and **Client secret**. Your old secret was pasted into a chat, so consider clicking **Rotate client secret** first.

Spotify rules (2026) to be aware of:
- The account that owns the developer app needs **Spotify Premium**.
- Playlist songs only come through for playlists **you own or collaborate on**. For anyone else's playlist, select all its songs in Spotify, add them to a playlist of your own, and paste that link instead.

## 2. Install on the Docker LXC

```bash
# copy the music-grabber folder to the LXC, e.g. /opt/music-grabber, then:
cd /opt/music-grabber
cp .env.example .env
nano .env                 # paste Client ID + secret, Navidrome details
docker compose up -d --build
docker compose logs -f    # Ctrl+C to stop watching
```

Open `http://192.168.0.192:8095`.

To deploy it as a Portainer stack instead, the stack needs to build from this folder, for example by pushing it to a Git repo and using Portainer's "Repository" option. `docker compose` on the LXC is the simplest option.

## 3. Log in to Spotify (once)

1. Click **Log in to Spotify** at the top right and approve access in the tab that opens.
2. Spotify then sends you to `http://127.0.0.1:8095/callback?...`. That page **won't load** unless your browser is on the server itself, and that's expected.
3. Copy the whole address from the address bar, paste it into the box in Music Grabber, and click **Finish login**.

The login is saved in `./data/spotify_token.json` and refreshes itself, so you won't need to do this again.

## 4. Nginx Proxy Manager and access (optional)

Add a proxy host `music.home` → `192.168.0.192:8095`. **Don't expose it to the internet.** It has no password of its own, so keep it on your LAN or Tailscale, or add an NPM Access List.

If you later put it on HTTPS, you can change `SPOTIFY_REDIRECT_URI` to `https://music.home/callback` (and register that with Spotify). The login then completes without pasting anything.

## Notes

- yt-dlp updates itself each time the container starts, because YouTube regularly breaks old versions. If downloads start failing, `docker compose restart` is the first thing to try.
- YouTube links: each video is used as-is (no search). The app guesses artist and title from the video, and you can fix them with **Edit details** before downloading.
- A YouTube link like `watch?v=…&list=…` downloads just that one video. To get the whole playlist, use the `playlist?list=…` link.
