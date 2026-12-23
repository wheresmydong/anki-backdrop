# Backdrop Video for Anki

Turn Anki into a calm, customizable study space — play ambient videos, lo-fi streams, or your live Spotify album backdrop softly behind your cards (or neatly side-by-side) without covering card text with floating picture-in-picture windows.

![Frosted-glass Anki study card over an ambient blurred backdrop](https://raw.githubusercontent.com/wheresmydong/anki-backdrop/main/listing/1-hero.webp)

## Features

- **Independent Side Browser (`Ctrl/Cmd+Shift+S`):** Click the globe button on the 2-button right-edge dock to open a built-in side browser directly inside Anki's window (Google, DuckDuckGo, ChatGPT, Claude, OpenEvidence, or custom URL). Completely decoupled from Backdrop video and Behind Anki, hides/shows instantly without reloading, and works inside macOS Full Screen. Pages that are too wide switch to their phone version or shrink to fit; known ad pages, common trackers, pop-ups and jumps to other sites you didn't click for are blocked; `↗` or a right-click opens a page or link in your normal browser.
- **Edge tabs and player you can move:** Drag the two edge tabs along the edge, split them, or pull one out and throw it to either side; each edge pulls like gravity. Throw the small player to any corner, tuck it away with its arrow, or leave it alone and it tucks itself until the mouse comes near.
- **Backdrop, Docked Side Video, or Behind Anki:** Play videos blurred behind a frosted-glass / **Glass** **Study card** plate (compatible with stock Anki, Onigiri, Synapse, AMBOSS, AnKing note types, plus **True transparency** and card resizing even with no video), dock up to **3** videos beside your cards, or use **Behind Anki** (macOS) for sites that Anki's embedded engine cannot decode directly.
- **Flat `★` Favorites & compact 3-tab Settings:** Star any video or page into a clean flat Favorites list (automatic lossless migration from legacy folders), and configure **Playback**, **Side Browser**, and **Shortcuts & About** from the streamlined `Tools → Backdrop Video…` (`Ctrl/Cmd+Shift+B`) dialog.
- **Right-edge quick controls:** **Backdrop** / **Side by side** layout switcher, Play/Pause, hide picture (keep sound), **Break zone** (watch clearly while pausing card & Pomodoro timers, with live break/rest countdown, Pause/Play on the break bar, a clean video-only grid that focuses one stream with its site controls on click, drag-to-swap, and controls that tuck away when the mouse rests), **per-video timestamp scrub bar, `-10s` / `+10s` skip, and playlist/album switcher** (`‹ Video X of N ›` across YouTube & other-site playlists), **Backdrop** strength slider, **Study card** translucency + **True transparency**, **Volume** slider, **Stream quality** (`Auto`, `360`, `480`, `720`, `1080`, `1440`, `4K`) with live FPS display, built-in tabbed **Search / Browse** pop-up (`🔍`, multiple tabs, `★ Save…`, safe `+ Add` default when playing), link paste/clipboard offer, **Saved** folders, and **Recent** links with `+` play-alongside, `★` save, and `×` delete. Auto-minimizes when clicking back into the study area and never steals keyboard focus from Space or `1`–`4`.
- **Tools → Backdrop Video… manager (`Ctrl/Cmd+Shift+B`):** Two-column organizer for **Saved Folders** (create, rename, delete, move, paste links into folders, multi-select Play/`+ Add`), quick launch to **Browse / Pre-find Videos…**, display/quality controls, and one-click `yt-dlp` live stream helper download/update.
- **Hold or double-tap P to peek:** Hold **P** any time during review or deck overview to clear the study card and see the full video; release to return. Double-tap **P** to toggle peek on hands-free (tap **P** or **Esc** to return).
- **Audio ducking:** Automatically drops backdrop volume to 1/4 while card audio, `{{tts}}`, or [Read Aloud](https://ankiweb.net/shared/info/1227298382) is speaking.
- **Spotify & mini scrubber queue bar:** Mirror the native macOS Spotify Desktop app (live album art over a matching color gradient, Mac & phone sync, scrub, Play/Pause, Shuffle, audio ducking, or hide the Spotify button in Settings) or stream `open.spotify.com` links via Browse. A compact bottom-corner scrubber pill (`Bottom right` / `Bottom left` in Settings) adds quick title display, Play/Pause, `-10s`/`+10s`, scrubbing, Prev/Next, and an interactive **▲** queue drawer with triple-line (`≡`) drag-to-reorder handles (plus optional Spotify Web API live queue sync).
- **Plays videos other apps can't:** YouTube videos that only play on YouTube (most music, sports and other monetized uploads) and sites that refuse to be shown inside other apps (checked from the site's `X-Frame-Options` / `frame-ancestors` headers) are played through the `yt-dlp` helper instead; YouTube links that needed it are remembered so they skip the failed attempt next time, and a page with no video gets a plain message instead of a blank backdrop. The helper question waits until the screen has drawn and downloads and plays in one click.
- **Smooth screen changes:** Switching between the deck overview and the cards keeps each video's last frame (or YouTube's preview picture) on screen until the video is back, and resumed videos start from the nearest keyframe (~1 s faster).
- **Bilibili and AV1/VP9 sites:** Bilibili links (`/en/`, phone, `b23.tv`) play up to 1080p without an account. A site's AV1/VP9 file plays directly through a local relay (fetched in 2 MB slices); only AAC sound is converted, so CPU use stays low. Other sites fall back to the full converter.
- **When a video ends:** by default the creator's end-screen video plays next (it keeps the mood), else YouTube's Up next; "YouTube's Up next", "My queue & saved links" and "Repeat" are the other choices. With Browse → Stay signed in, YouTube's own suggestions are picked for your account.
- **Live streams:** Supports YouTube, YouTube Live, Twitch, Kick, Bilibili, direct `.mp4`/`.webm`/`.m3u8`/`.mpd` links, and other `yt-dlp`-supported streams (no live chat). Regular YouTube/WebM videos stream directly; live streams and H.264/HLS feeds convert in memory via Anki's bundled `mpv` using hardware decode (`--hwdec=auto-safe`) and adaptive `30–60 fps` (configurable via `multi_fps` in add-on config), stopping immediately when paused or closed.
- **Anki 26.11 on Mac:** its own mpv can no longer write the video formats Backdrop needs for live streams, so Backdrop asks once to download the Anki team's earlier build (anki-audio 0.2.3 from PyPI, 26–30 MB, checked against its published SHA-256).

![Right-edge Controls and Library sidebar](https://raw.githubusercontent.com/wheresmydong/anki-backdrop/main/listing/3-controls.webp)

## Usage

1. Open **Tools → Backdrop Video…** (`Ctrl+Shift+B` on Windows/Linux, `Cmd+Shift+B` on Mac).
2. Paste a YouTube, Twitch, or video link and click **Play**.
3. Use the tab on the right edge while studying to adjust blur, volume, position, or stream quality.

## Development & Tests

- Build `.ankiaddon` packages into `dist/`: `python3 build.py`
- Run tests:
  - `python3 tests/test_source.py`
  - `QT_QPA_PLATFORM=offscreen <anki-python> tests/test_dialog.py .`
  - `QT_QPA_PLATFORM=offscreen <anki-python> tests/test_web.py`

## Bug Reports & Support

Please open an [issue](https://github.com/wheresmydong/anki-backdrop/issues) with your OS, Anki version, the type of link (YouTube, Twitch, video URL), and any error message or theme add-on in use.

If you'd like to support development: [Ko-fi](https://ko-fi.com/wheresmydong).
More add-ons: [Loadout](https://ankiweb.net/shared/info/566866599) · [Read Aloud](https://ankiweb.net/shared/info/1227298382) · [Anki Atlas](https://ankiweb.net/shared/info/1177080378) · [GitHub](https://github.com/wheresmydong)

---

**COMPLETELY VIBED CODED WITH CLAUDE AI, THE GOAT.**
