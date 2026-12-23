# Backdrop Video — Advanced Config

Most controls live in the study sidebar and **Tools → Backdrop Video…**.

- **`multi_fps`**: the **Frame rate** picker (sidebar → Stream Quality, or Tools → Backdrop Video…) for live streams and other converted videos. Regular YouTube videos aren't affected.
  - `"auto"` *(default)*: 30–60 fps depending on your computer and how many streams play at once.
  - `15`, `24`, `30` or `45`: at most that many frames per second. Lower uses less CPU and battery; the backdrop is blurred, so 24 or 30 usually looks the same.
  - `0` (**Source**): the stream's own frame rate, no cap.
- **`suppress_ytdlp_prompt`**: Set to `true` (or check **Don't show this again** on the prompt) to stop asking for the `yt-dlp` helper download on incompatible streams. You can still download `yt-dlp` anytime from **Tools → Backdrop Video…**.
- **`suppress_converter_prompt`**: The same for the live stream converter (Mac, Anki 26.11 and newer). **Live stream helper** in Settings gets it anytime.
- **`show_spotify_button`**: Set to `false` (or uncheck in **Tools → Backdrop Video…**) to hide the Spotify button in the sidebar.
- **`show_mini_bar`** and **`mini_position`**: Show or hide the compact bottom-corner scrubber widget and choose `"right"` *(default)* or `"left"`.
- **`spotify_client_id`**: Optional 32-character Spotify Developer app Client ID for syncing your live Spotify Desktop App & phone Up Next queue via OAuth PKCE (can also be set via the guided **Connect Live Queue (optional)…** dialog; never includes a Client Secret).
- **`side_browser_home`**: Start page for the independent Side Browser (default `"https://www.google.com/"`). Also editable in **Tools → Backdrop Video… → Side Browser**.
- **`side_browser_shortcut`**: Keyboard shortcut to hide/show the Side Browser while studying (default `"Ctrl+Shift+S"`).
- **`repeat`**: the repeat button in the mini player (normally you just click it). For a playlist or Spotify: `"off"` *(default; a Spotify playlist stops after its last song)*, `"all"` or `"one"`. For a single video: `"off"` (Settings → When a video ends), `"one"` (loop) or `"shuffle"` (a random link from your Favorites or Recent).
