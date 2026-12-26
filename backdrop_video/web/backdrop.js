// Backdrop Video: draws 1–4 videos/streams behind the page, keeps the card readable on top,
// and adds a hideable quick-controls panel on the right edge.
window.backdrop = (() => {
  const root = document.documentElement;
  let cfg = null, layer = null, slots = [], time = 0, duration = 0, seeking = false, timer = null, fpsTimer = null, panel = null, breakPill = null, splitHandle = null, miniBar = null, miniQueuePop = null, miniQueueOpen = false, qDrag = null;
  let selectMode = false, activeTab = null;
  let renaming = null;  // url of the favorite link being renamed in the panel
  let replacing = null;  // {url, title}: max streams playing, picking which one this link replaces
  let layerRO = null;
  let advOpen = false;
  const maxSlots = () => (cfg && cfg.side_by_side ? 3 : 4);
  const guessAspect = (url) => {
    const u = (url || "").toLowerCase();
    if (u === "spotify:app" || u.includes("open.spotify.com/")) return 1;
    if (/\/shorts\/|tiktok\.com|instagram\.com\/reels?\//.test(u)) return 9 / 16;
    return 16 / 9;
  };

  // "+" plays a link alongside; when full (3 in Side-by-side, 4 in Backdrop), "⇄" asks which one to swap out.
  function addOrSwapButton(row, url, title) {
    if (!cfg.on || slots.some((s) => s.url === url)) return;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "bd-recent-del";
    b.dataset.saveUrl = url;
    b.dataset.saveTitle = title || "";
    if (slots.length < maxSlots()) {
      b.dataset.act = "add-saved";
      b.title = "Play alongside what's playing";
      b.textContent = "+";
    } else {
      b.dataset.act = "replace-pick";
      b.title = "Swap this in for one of the playing streams";
      b.setAttribute("aria-label", b.title);
      b.textContent = "⇄";
    }
    row.appendChild(b);
  }
  const selectedUrls = new Set();
  const seekOpenSlots = new Set();
  const ducking = new Set();  // what is talking now: card audio, Read Aloud
  // The page can draw before Anki's bridge to it is ready: messages wait for it instead of being lost.
  const unsent = [];
  const send = (msg) => {
    if (typeof pycmd === "function") {
      while (unsent.length) pycmd(unsent.shift());  // in order: what waited goes first
      pycmd(msg);
      return;
    }
    unsent.push(msg);
    if (unsent.length > 1) return;
    let tries = 0;
    const flush = () => {
      if (typeof pycmd === "function") { while (unsent.length) pycmd(unsent.shift()); }
      else if (++tries < 100) setTimeout(flush, 50);
      else unsent.length = 0;  // not an Anki page after all (a test page): give up after 5 s
    };
    setTimeout(flush, 50);
  };
  // Behind Anki (Mac): "behind" = a show in a browser window right behind this see-through page.
  const pmode = () => (cfg && cfg.player && cfg.player.mode) || null;
  // Independent Side Browser: works alone or alongside Backdrop video / Behind Anki.
  const paneOpen = () => !!(cfg && cfg.pane && cfg.pane.open);
  // Backdrop's own video docked on the side (temporarily moves behind the card while Side Browser is open).
  const videoDocked = () => !!(cfg && cfg.side_by_side && cfg.on && normalizeStreams(cfg).length && !paneOpen() && pmode() !== "behind");
  // The page is see-through: Backdrop's video plays, or a show plays behind Anki.
  const shown = () => !!(cfg && (cfg.on || pmode() === "behind"));
  // "Card window when nothing plays": narrow study card on a plain desk, with no video and no Side Browser.
  const solo = () => !!(cfg && cfg.resize_cards && cfg.plate && !shown() && !paneOpen());
  let glassEl = null;
  let pane = null;  // the independent Side Browser bar and clear area
  let lastBehindRect = "";
  let lastPaneRect = "";
  let lastPeekSent = false;
  const sendPlayer = (msg) => send("backdrop:player:" + JSON.stringify(msg));
  const set = (changes) => send("backdrop:set:" + JSON.stringify(changes));
  const isMuted = (url) => !!(cfg && Array.isArray(cfg.muted) && cfg.muted.includes(url));
  const isHeld = (url) => !!(cfg && Array.isArray(cfg.held) && cfg.held.includes(url));  // paused on its own

  function normalizeStreams(next) {
    if (!next || !next.on) return [];
    const cap = next.side_by_side ? 3 : 4;
    if (Array.isArray(next.streams) && next.streams.length) return next.streams.slice(0, cap);
    if (!next.url) return [];
    return [{ url: next.url, kind: next.kind, src: next.src, start: next.start || 0, live: !!next.live, title: next.title || "" }];
  }

  function start(next) {
    const wasOn = !!(cfg && cfg.on);
    const prevFavs = cfg && Array.isArray(cfg.favorites) ? cfg.favorites : [];
    const stopped = (s) => !!(cfg.paused || s.held);
    const before = new Map(cfg ? slots.map((s) => [s, stopped(s)]) : []);
    cfg = next;
    if (!Array.isArray(cfg.favorites)) cfg.favorites = prevFavs;
    root.classList.toggle("bd-plate", !!cfg.plate);
    root.classList.toggle("bd-lite", !!cfg.lite);
    root.classList.toggle("bd-nopic", cfg.picture === false);
    root.classList.toggle("bd-fill", cfg.fill_screen !== false);
    root.classList.toggle("bd-panel-open", !!cfg.panel);
    const sideW = Math.max(18, Math.min(65, Math.round(typeof cfg.side_width === "number" ? cfg.side_width : 38)));
    root.style.setProperty("--bd-side-w", sideW + "vw");
    buildPanel();

    // 1. Independent Side Browser (never blocks or stops Backdrop video / Behind Anki)
    const isBrowserOpen = paneOpen();
    root.classList.toggle("bd-browser-open", isBrowserOpen);
    root.classList.toggle("bd-browser-left", !!(isBrowserOpen && cfg.side_position === "left"));
    if (isBrowserOpen) showPane();
    else hidePane();

    // 2. Backdrop / Behind Anki / Solo desk
    const list = normalizeStreams(cfg);
    const docked = !!(cfg.side_by_side && cfg.on && list.length && !isBrowserOpen && pmode() !== "behind");
    root.classList.remove("bd-solo");
    if (pmode() === "behind") {
      if (layer || slots.length) stop();  // Behind Anki plays instead of Backdrop's own video
      root.classList.add("bd-on", "bd-behind");
      root.classList.remove("bd-side", "bd-side-left");
      showGlass();
      readPlate();
      watchCards();
    } else if (cfg.on && list.length) {
      hideGlass();
      root.classList.add("bd-on");
      root.classList.toggle("bd-side", docked);
      root.classList.toggle("bd-side-left", !!(docked && cfg.side_position === "left"));
      root.style.setProperty("--bd-canvas", night() ? "#2c2c2c" : "#f5f5f5");
      syncSlots(list, !wasOn || !!cfg.rebuild);
      // Videos that stay but were paused or resumed from Anki (the same one picked again, another added next to it).
      for (const s of slots) {
        if (!before.has(s) || !s.media || s.spApp || before.get(s) === stopped(s)) continue;
        if (stopped(s)) pauseSlot(s);
        else if (!zoomPaused.has(s.url)) resumeSlot(s);
      }
      style(cfg.strength);
      setVolume(cfg.volume);
      for (const s of slots) applySlotSpeed(s, false);
      readPlate();
      watchCards();
    } else if (solo()) {
      stop();
      hideGlass();
      root.classList.add("bd-on", "bd-solo");
      showDesk();
      readPlate();
      watchCards();
    } else {
      hideGlass();
      stop();
    }
    updateBreak(cfg.break_info);
    if (cfg.peek) peekHeld = true;
    applyPeek();
    layoutSlots();
    updateCardScale();
    reportRect(true);
    if (isBrowserOpen) {
      // Themes add their top bar a moment after the page draws (Onigiri): check the pane's place again then.
      setTimeout(() => reportRect(), 400);
      setTimeout(() => reportRect(), 1500);
    }
    update();
  }

  // Older Anki versions lack the --canvas colour variable, so the theme is read from the body class.
  const night = () => document.body.classList.contains("nightMode") || root.classList.contains("night-mode") || root.dataset.rfTheme === "dark";

  function sameSlot(slot, spec) {
    if (!slot || slot.stale || slot.url !== spec.url || slot.kind !== spec.kind) return false;
    const base = (src) => (src || "").split("?")[0];
    if (slot.kind === "spotify") return !!slot.spApp === !!spec.app && (slot.spApp || (slot.audioSrc || "") === (spec.audio || ""));
    if (slot.yt || spec.yt) return slot.src === spec.src;
    // Waiting for a lookup (an empty frame) and YouTube's own player are different things to show.
    if (slot.kind === "youtube" && (slot.src === "about:blank") !== (spec.src === "about:blank")) return false;
    return !(slot.live || spec.live) || base(slot.src) === base(spec.src);
  }

  function applySpotifyVisuals(slot, spec) {
    if (!slot || !slot.stage) return;
    const cover = spec.cover || "";
    const bg = spec.bg || "";
    const tint = spec.bg_tint || "";
    slot.cover = cover;
    slot.bg = bg;
    slot.bg_tint = tint;
    if (bg) slot.stage.style.setProperty("--bd-sp-bg", bg);
    else slot.stage.style.removeProperty("--bd-sp-bg");
    if (tint) slot.stage.style.setProperty("--bd-sp-tint", tint);
    else slot.stage.style.removeProperty("--bd-sp-tint");
    if (slot.glow) {
      slot.glow.style.backgroundImage = cover ? `url("${cover.replace(/"/g, '\\"')}")` : "";
      slot.glow.hidden = !cover;
    }
    if (slot.artImg) {
      if (cover) {
        if (slot.artImg.getAttribute("src") !== cover) slot.artImg.src = cover;
        slot.artImg.hidden = false;
      } else {
        slot.artImg.removeAttribute("src");
        slot.artImg.hidden = true;
      }
    }
    if (slot.spPlaceholder) slot.spPlaceholder.hidden = !!cover;
  }

  function unmountSlot(slot) {
    if (slot.unfeed) slot.unfeed();
    if (slot.aTimer) clearInterval(slot.aTimer);
    if (slot.spTimer) clearInterval(slot.spTimer);
    if (slot.audio) {
      slot.audio.pause();
      slot.audio.removeAttribute("src");
      slot.audio.load();
      slot.audio = null;
    }
    if (slot.media && slot.media.tagName === "VIDEO") {
      slot.media.removeAttribute("src");
      slot.media.load();
    }
    if (slot.el) slot.el.remove();
  }

  // ---- One player for YouTube's separate picture and sound files ----
  // Both files are read piece by piece and handed to the same <video>. It has one clock: when either is late the video
  // waits and then goes on, instead of playing on silently as two players did.
  // The files are WebM: an index near the start ("cues") says where in the file each few seconds begin.
  const READ_AHEAD_S = 25, READ_AHEAD_BYTES = 6e7;  // what the engine keeps per video is limited (150 MB)
  const oneBroke = new Map();  // link -> when its player last stopped with an error
  const nap = (ms) => new Promise((r) => setTimeout(r, ms));

  // One WebM element after another between two places: each(id, where its content starts, its size, where it starts).
  function webmItems(d, from, to, each) {
    const number = (p, keepMark) => {
      let mark = 0x80, n = 1;
      while (n < 8 && !(d[p] & mark)) { mark >>= 1; n++; }
      let v = keepMark ? d[p] : d[p] & (mark - 1);
      for (let i = 1; i < n; i++) v = v * 256 + d[p + i];
      return [v, n];
    };
    for (let p = from; p < to;) {
      const [id, a] = number(p, true), [size, b] = number(p + a, false);
      if (each(id, p + a + b, size, p) === false) return;
      p += a + b + size;
    }
  }

  // {head: bytes the player needs first, cues: [[seconds, place in the file]…], length, need: bytes missing to know}
  function webmIndex(d) {
    const uint = (p, n) => { let v = 0; for (let i = 0; i < n; i++) v = v * 256 + d[p + i]; return v; };
    const out = { head: null, cues: [], length: 0, need: 0 };
    let base = 0, unit = 1e6, ticks = 0, first = 0;
    webmItems(d, 0, d.length, (id, p) => { if (id === 0x18538067) { base = p; return false; } });
    if (!base) return out;
    webmItems(d, base, d.length, (id, p, size, at) => {
      if (id === 0x1f43b675) { first = first || at; return false; }  // the media itself begins
      if (p + size > d.length) { out.need = p + size; return false; }
      if (id === 0x1549a966) {
        webmItems(d, p, p + size, (i, q, n) => {
          if (i === 0x2ad7b1) unit = uint(q, n);
          if (i === 0x4489) ticks = new DataView(d.buffer, d.byteOffset + q, n)[n === 4 ? "getFloat32" : "getFloat64"](0);
        });
      } else if (id === 0x1c53bb6b) {
        webmItems(d, p, p + size, (i, q, n) => {
          if (i !== 0xbb) return;
          let t = 0, place = 0;
          webmItems(d, q, q + n, (j, r, m) => {
            if (j === 0xb3) t = uint(r, m);
            else if (j === 0xb7) webmItems(d, r, r + m, (k, x, y) => { if (k === 0xf1) place = uint(x, y); });
          });
          out.cues.push([t * unit / 1e9, base + place]);
        });
      }
    });
    out.length = ticks * unit / 1e9;
    if (out.cues.length) {
      const head = out.head = d.slice(0, first || out.cues[0][1]);
      // A 360-degree video carries a "projection" note the engine refuses in this mode: mark it as empty space
      // (same length: its 2-byte name becomes a 1-byte one, and its size is written one byte longer).
      const within = [0x1654ae6b, 0xae, 0xe0];  // tracks > track > picture
      const look = (from, to, depth) => webmItems(head, from, to, (id, p, size, at) => {
        if (id === within[depth]) look(p, p + size, depth + 1);
        else if (depth === 3 && id === 0x7670) {
          const n = p - at - 2;  // how many bytes its size takes
          head.set([0xec, 0x80 >> n, ...Array.from({ length: n }, (_, i) => Math.floor(size / 256 ** (n - 1 - i)) % 256)], at);
        }
      });
      look(base, head.length, 0);
    }
    return out;
  }

  function feedOne(slot, media, spec) {
    // HDR is called "vp9.2" by YouTube; the engine wants the full name (profile 2, 10 bits).
    const codec = /^vp0?9\.0?2/.test(spec.vcodec || "") ? "vp09.02.61.10" : "vp9";
    const files = [[spec.src, `video/webm; codecs="${codec}"`], [spec.audio, 'audio/webm; codecs="opus"']];
    let dead = false, asked = 0;
    const tracks = [];
    // Anything unexpected about the files or the engine: Python loads this link again with the two-player backup.
    const giveUp = () => { if (!dead) { slot.unfeed(); send("backdrop:error:ytsplit:" + slot.url); } };
    // The engine stopped on it part-way (its graphics side restarted, a damaged piece): load it again, and only if that
    // happens twice in 2 minutes use the backup.
    slot.broke = () => {
      if (dead) return;
      const again = Date.now() - (oneBroke.get(slot.url) || 0) < 120000;
      oneBroke.set(slot.url, Date.now());
      if (again) return giveUp();
      slot.unfeed();
      send("backdrop:error:ytdirect:" + slot.url);
    };
    if (typeof MediaSource !== "function" || !files.every(([, type]) => MediaSource.isTypeSupported(type))) {
      slot.unfeed = () => { dead = true; };
      setTimeout(giveUp, 0);
      return;
    }
    const ms = new MediaSource(), address = URL.createObjectURL(ms);
    slot.unfeed = () => {
      dead = true;
      for (const t of tracks) t.stop.abort();
      URL.revokeObjectURL(address);
    };
    const read = async (t, from, to) => {
      const r = await fetch(`${t.file}?bytes=${from}-${to}`, { signal: t.stop.signal });
      if (r.ok) return r;
      // YouTube refuses the rest of this file: Python puts new links behind the same address, then reading goes on.
      if ([403, 404, 410].includes(r.status) && Date.now() - asked > 5000) {
        asked = Date.now();
        if (asked - (slot.renewing || 0) > 60000) slot.renewing = asked;  // when this round of asking began (see watch)
        send("backdrop:error:ytrenew:" + slot.url);
      }
      throw new Error("status " + r.status);
    };
    const settled = (t) => new Promise((ok, bad) => {
      t.buf.onupdateend = () => ok();
      t.buf.onerror = () => bad(new Error("data"));
    });
    const add = async (t, data) => {
      for (;;) {
        try {
          const done = settled(t);
          t.buf.appendBuffer(data);
          return await done;
        } catch (e) {
          if (e.name !== "QuotaExceededError" || dead || t.want !== null) throw e;
          // Full: drop what was already watched, and wait for more to be watched.
          if (media.currentTime > 3) {
            const done = settled(t);
            t.buf.remove(0, media.currentTime - 2);
            await done;
          }
          await nap(1000);
        }
      }
    };
    // Where the part now playing (or about to) ends in this track.
    const loadedTo = (t, at) => {
      const b = t.buf.buffered;
      for (let i = 0; i < b.length; i++) if (b.start(i) <= at + 0.3 && b.end(i) > at) return b.end(i);
      return at;
    };
    const open = async (t) => {
      let size = 65536, d, index;
      for (let i = 0; i < 4; i++) {
        d = new Uint8Array(await (await read(t, 0, size - 1)).arrayBuffer());
        index = webmIndex(d);
        if (!index.need) break;
        size = index.need + 64;
      }
      if (!index.head) throw new Error("index");
      Object.assign(t, { cues: index.cues, length: index.length });
      t.rate = index.length ? index.cues[index.cues.length - 1][1] / index.length : 0;
      await add(t, index.head);
    };
    const load = async (t) => {
      const from = t.cues[t.next][1], to = t.next + 1 < t.cues.length ? t.cues[t.next + 1][1] - 1 : "";
      const r = await read(t, from, to);
      const reader = r.body.getReader();
      let parts = [], n = 0, got = 0;
      for (;;) {
        const { done, value } = await reader.read();
        if (dead || t.want !== null) return void reader.cancel().catch(() => {});
        if (value) { parts.push(value); n += value.length; got += value.length; }
        if (n && (done || n > 5e5)) {
          const data = new Uint8Array(n);
          let p = 0;
          for (const x of parts) { data.set(x, p); p += x.length; }
          parts = [];
          n = 0;
          await add(t, data);
          if (dead || t.want !== null) return void reader.cancel().catch(() => {});
        }
        if (done) break;
      }
      if (to !== "" && got < to - from + 1) throw new Error("cut short");
      t.next++;
    };
    const run = async (t) => {
      let bad = 0;
      while (!dead) {
        try {
          const now = media.currentTime, end = loadedTo(t, now);
          // A gap right where it plays (the engine dropped some, or a jump landed between two parts): start there again.
          const due = t.next < t.cues.length ? t.cues[t.next][0] : t.length;
          if (t.want === null && due > end + 1.5 && end < t.length - 1.5) t.want = now;
          if (t.want !== null) {
            const at = loadedTo(t, t.want);
            t.want = null;
            t.stop = new AbortController();
            t.next = 0;
            while (t.next + 1 < t.cues.length && t.cues[t.next + 1][0] <= at + 0.05) t.next++;
            if (ms.readyState === "open") t.buf.abort();  // forget a half-read part
            continue;
          }
          const ahead = Math.max(6, Math.min(READ_AHEAD_S, t.rate ? READ_AHEAD_BYTES / t.rate : READ_AHEAD_S));
          t.done = t.next >= t.cues.length;
          if (t.done && ms.readyState === "open" && tracks.every((x) => x.done && !x.buf.updating)) ms.endOfStream();
          if (t.done || end - now > ahead) { await nap(200); continue; }
          await load(t);
          bad = 0;
        } catch (e) {
          if (dead) return;
          if (e.name === "AbortError" || t.want !== null) continue;  // a jump: read from there
          if (media.error || e.message === "data") return slot.broke();
          await nap(Math.min(500 * 2 ** bad++, 4000));
          if (t.want === null) t.want = loadedTo(t, media.currentTime);  // read the unfinished part again
        }
      }
    };
    ms.addEventListener("sourceopen", async () => {
      if (tracks.length) return;  // reopens when a finished video is played again
      try {
        for (const [file, type] of files) {
          tracks.push({ file, buf: ms.addSourceBuffer(type), stop: new AbortController(), next: 0, want: null, cues: [], length: 0 });
        }
        for (let i = 0; ; i++) {
          try { await Promise.all(tracks.map((t) => (t.cues.length ? null : open(t)))); break; } catch (e) {
            if (dead) return;
            if (!/status|fetch|network|load/i.test(e.message)) throw e;  // offline or refused: keep trying (see watch)
            await nap(1000);
          }
        }
        if (dead) return;
        ms.duration = Math.max(...tracks.map((t) => t.length)) || spec.duration;
        for (const t of tracks) {
          t.want = slot.time || 0;
          run(t);
        }
      } catch (_) {
        giveUp();
      }
    });
    media.addEventListener("seeking", () => {
      for (const t of tracks) {
        if (!t.cues.length || loadedTo(t, media.currentTime) > media.currentTime) continue;
        t.want = media.currentTime;
        t.stop.abort();
      }
    });
    media.src = address;
  }

  function mountSlot(spec) {
    const el = document.createElement("div");
    el.className = "bd-slot bd-kind-" + (spec.kind || "page");
    const slot = {
      url: spec.url, kind: spec.kind, src: spec.src, start: spec.start || 0, held: isHeld(spec.url), still: null,
      live: !!spec.live, title: spec.title || "", fps: spec.fps || 0, measuredFps: 0, fpsSample: null,
      el, media: null, ytSynced: false, isLiveStream: false, duration: 0, time: spec.start || 0, seeking: false,
      // A converted normal video (not a live stream): it restarts at a time to seek, so its clock is offset + currentTime.
      vod: !!(spec.live && spec.vod), offset: spec.live && spec.vod ? Math.floor(spec.start || 0) : 0,
      baseSrc: (spec.src || "").split("?")[0], bridge: null,
      // Several videos behind one link: {index, count}; YouTube playlists fill it in from the player.
      album: spec.album && spec.album.count > 1 ? spec.album : null,
      aspect: guessAspect(spec.url),
      spwait: !!spec.spwait,
    };
    if (slot.vod && spec.duration > 0) slot.duration = spec.duration;
    let media;
    if (spec.kind === "spotify") {
      const stage = document.createElement("div");
      stage.className = "bd-spotify-stage";
      const glow = document.createElement("div");
      glow.className = "bd-spotify-glow";
      glow.hidden = true;
      const art = document.createElement("img");
      art.className = "bd-spotify-art";
      art.alt = "";
      art.referrerPolicy = "no-referrer";
      art.hidden = true;
      const ph = document.createElement("div");
      ph.className = "bd-spotify-placeholder";
      ph.innerHTML = svg("spotify");
      stage.append(glow, art, ph);
      slot.stage = stage;
      slot.glow = glow;
      slot.artImg = art;
      slot.spPlaceholder = ph;
      slot.spApp = !!spec.app;
      slot.audioSrc = spec.audio || "";
      applySpotifyVisuals(slot, spec);
      media = stage;
      if (slot.spApp) {
        slot.spPlaying = !!spec.playing;
        slot.spRunning = !!spec.running;
        slot.duration = spec.duration || 0;
        slot.time = spec.start || 0;
        slot.spTimer = setInterval(() => {
          if (!cfg || !cfg.on || cfg.paused || slot.held || !slot.spPlaying || slot.seeking) return;
          if (slot.duration > 0 && slot.time >= slot.duration) return;
          slot.time += 1;
          if (slots[0] === slot) time = slot.time;
          updateSeek();
        }, 1000);
      } else if (spec.audio) {
        const still = cfg.paused || slot.held;
        const au = document.createElement("audio");
        au.preload = "auto";
        au.autoplay = !still;
        slot.aconv = !!spec.aconv;
        slot.aBase = (spec.audio || "").split("?")[0];
        slot.aOff = slot.aconv ? Math.floor(spec.start || 0) : 0;
        slot.speed = slotSpeed(slot.url);
        slot.duration = spec.duration || 0;
        au.src = (slot.aconv && slot.speed !== 1)
          ? spec.audio + (spec.audio.includes("?") ? "&" : "?") + "speed=" + slot.speed
          : spec.audio;
        slot.audio = au;
        au.addEventListener("loadedmetadata", () => {
          if (!slot.aconv && Number.isFinite(au.duration) && au.duration > 0) {
            slot.duration = au.duration;
            if (slots[0] === slot) duration = slot.duration;
            if (slot.start > 0 && slot.start < au.duration) au.currentTime = slot.start;
            updateSeek();
          }
          if (!slot.aconv && slot.speed && Math.abs(au.playbackRate - slot.speed) > 0.01) au.playbackRate = slot.speed;
          applySlotVolume(slot);
          if (!cfg.paused && !slot.held && au.paused) au.play().catch(() => {});
        });
        au.addEventListener("timeupdate", () => {
          if (!au.getAttribute("src") || slot.seeking || (slots[0] === slot && seeking)) return;
          slot.time = slot.aconv ? (slot.aOff + au.currentTime * (slot.speed || 1)) : au.currentTime;
          if (slots[0] === slot) time = slot.time;
          updateSeek();
        });
        au.addEventListener("ended", () => {
          if (slot.aconv && slot.duration > 0 && slot.time > 5 && slot.time < slot.duration - 15
              && Math.abs(slot.time - (slot.lastDropTime ?? -999)) > 15) {
            slot.lastDropTime = slot.time;
            return seekSlotTo(slot, slot.time);
          }
          slot.lastDropTime = undefined;
          endOf(slot);
        });
        au.addEventListener("error", () => send("backdrop:error:spotify:" + slot.url));
        if (!still) au.play().catch(() => {});
      }
    } else if (spec.kind === "video") {
      media = document.createElement("video");
      const still = cfg.paused || slot.held;
      // Never loop by itself: when a video ends, endOf() decides (Repeat, the queue, a playlist, YouTube's Up next).
      Object.assign(media, { autoplay: !still, loop: false, playsInline: true });
      if (spec.one) {
        // YouTube: its picture and sound files feed this one player (see feedOne), so they always play together.
        slot.yt = true;
        slot.height = spec.height || 0;
        slot.mountedAt = Date.now();
      } else if (spec.yt && spec.audio) {
        // Backup when one player can't be used, YouTube played directly: its picture and its sound are two files; the picture leads, the sound follows.
        slot.yt = true;
        slot.height = spec.height || 0;
        media.muted = true;
        const au = document.createElement("audio");
        au.preload = "auto";
        au.src = spec.audio;
        slot.audio = au;
        // Converted sound (a website's AAC) can't seek: it restarts at a time, so its clock is aOff + currentTime.
        slot.aconv = !!spec.aconv;
        slot.aBase = (spec.audio || "").split("?")[0];
        slot.aOff = slot.aconv ? Math.floor(spec.start || 0) : 0;
        slot.speed = slotSpeed(slot.url);
        if (slot.aconv && slot.speed !== 1 && spec.audio) {
          au.src = spec.audio + (spec.audio.includes("?") ? "&" : "?") + "speed=" + slot.speed;
        }
        au.addEventListener("loadedmetadata", () => {
          if (!slot.aconv && slot.speed && Math.abs(au.playbackRate - slot.speed) > 0.01) au.playbackRate = slot.speed;
        });
        slot.follow = () => {
          if (!slot.audio || !media.getAttribute("src")) return;
          // A hidden Anki window may pause a silent video; the sound keeps going and the picture catches up later.
          if (document.hidden) return;
          if (slot.aconv) {
            // Converted sound leads, the picture follows (the sound starts a moment late after every restart).
            if (media.paused || media.ended) { if (!au.paused) au.pause(); return; }
            if (slot.aRestart || media.seeking) return;
            if (au.paused) { au.play().catch(() => {}); return; }
            const at = slot.aOff + au.currentTime * (slot.speed || 1);
            if (Math.abs(at - media.currentTime) > 0.25) { slot.aSync = true; media.currentTime = at; }
            return;
          }
          if (Math.abs(au.playbackRate - media.playbackRate) > 0.01) au.playbackRate = media.playbackRate;
          if (Math.abs(au.currentTime - media.currentTime) > 0.3) au.currentTime = media.currentTime;
          if (media.paused || media.ended || media.readyState < 3) { if (!au.paused) au.pause(); }
          else if (au.paused) au.play().catch(() => {});
        };
        if (slot.aconv) {
          // Seeking the picture (the seek bar, -10s/+10s) restarts the sound there at once; follow waits meanwhile
          // (it would otherwise pull the picture back to the old sound). Our own catch-up moves (aSync) don't count.
          media.addEventListener("seeking", () => {
            if (slot.aSync) { slot.aSync = false; return; }
            if (!slot.audio || Math.abs(slot.aOff + au.currentTime * (slot.speed || 1) - media.currentTime) < 1.5) return;
            slot.aRestart = true;
            slot.aOff = Math.floor(media.currentTime);
            const spd = (slot.speed && Math.abs(slot.speed - 1) > 0.01) ? "&speed=" + slot.speed : "";
            au.src = slot.aBase + "?start=" + slot.aOff + spd;
            if (!media.paused) au.play().catch(() => {});
          });
          au.addEventListener("playing", () => { slot.aRestart = false; slot.follow(); });
          slot.aTimer = setInterval(() => { if (slot.audio && !media.paused) slot.follow(); }, 2000);
        }
        for (const ev of ["play", "playing", "pause", "waiting", "seeked", "ratechange"]) media.addEventListener(ev, slot.follow);
        au.addEventListener("error", () => send("backdrop:error:ytdirect:" + slot.url));
        slot.mountedAt = Date.now();
        // A slow start never reaches "enough data" for autoplay: start as soon as there is something to show.
        media.addEventListener("canplay", () => {
          if (!cfg.paused && !slot.held && media.paused && !media.ended && media.getAttribute("src")) media.play().catch(() => {});
        }, { once: true });
      }
      // Anki's own converter allows copying frames, so the last one can be kept across screens (see pagehide).
      if (spec.live) media.crossOrigin = "anonymous";
      // A paused converted stream loads just long enough to show its frame, then lets the converter stop.
      slot.priming = !!(spec.live && still);
      slot.speed = slotSpeed(slot.url);
      if (spec.one) {
        feedOne(slot, media, spec);
      } else if (spec.src) {
        media.src = (slot.vod && slot.speed !== 1)
          ? spec.src + (spec.src.includes("?") ? "&" : "?") + "speed=" + slot.speed
          : spec.src;
      }
      media.addEventListener("loadeddata", () => {
        if (!slot.priming) return;
        slot.priming = false;
        holdFrame(slot);
        unload(slot);
      });
      media.addEventListener("playing", () => {
        if (typeof media.getVideoPlaybackQuality === "function") {
          slot.fpsSample = { frames: media.getVideoPlaybackQuality().totalVideoFrames || 0, t: performance.now() };
        }
      });
      const updateAspect = () => {
        if (media.videoWidth > 0 && media.videoHeight > 0) {
          const nextA = media.videoWidth / media.videoHeight;
          if (Math.abs(nextA - (slot.aspect || 0)) > 0.05) {
            slot.aspect = nextA;
            layoutSlots();
          }
        }
      };
      media.addEventListener("resize", () => { updateAspect(); updateHint(); });
      media.addEventListener("loadedmetadata", () => {
        updateAspect();
        if (!slot.live) {
          slot.time = slot.start || 0;
          media.currentTime = slot.time;
          if (slots[0] === slot) time = slot.time;
        }
        if (!slot.live && Number.isFinite(media.duration) && media.duration > 0) {
          slot.duration = media.duration;
          if (slots[0] === slot) duration = slot.duration;
          updateSeek();
        }
        applySlotVolume(slot);
        applySlotSpeed(slot, false);
      });
      media.addEventListener("durationchange", () => {
        if (!slot.live && Number.isFinite(media.duration) && media.duration > 0) {
          slot.duration = media.duration;
          if (slots[0] === slot) duration = slot.duration;
          updateSeek();
        }
      });
      media.addEventListener("timeupdate", () => {
        if (!media.getAttribute("src") || slot.priming) return;  // unloaded (paused) or only showing a frame: keep the time
        if ((!slot.live || slot.vod) && !slot.seeking && !(slots[0] === slot && seeking)) {
          slot.time = slot.offset + media.currentTime * (slot.vod ? (slot.speed || 1) : 1);
          if (slots[0] === slot) time = slot.time;
          updateSeek();
        }
      });
      media.addEventListener("error", () => slot.broke ? slot.broke() : send((slot.live ? "backdrop:error:stream:" : slot.yt ? "backdrop:error:ytdirect:" : "backdrop:error:video:") + slot.url));
      if (!spec.live) media.addEventListener("ended", () => endOf(slot));
      // A finished normal video starts over (like loop); a live stream that ends is looked up again.
      // (A normal video whose connection dropped part-way picks up where it was.)
      if (slot.live) media.addEventListener("ended", () => {
        if (!slot.vod) return send("backdrop:error:stream:" + slot.url);
        const dropped = !!(slot.duration && slot.time > 5 && slot.time < slot.duration - 15
          && Math.abs(slot.time - (slot.lastDropTime ?? -999)) > 15);
        if (dropped) {
          slot.lastDropTime = slot.time;
          return seekSlotTo(slot, slot.time);
        }
        slot.lastDropTime = undefined;
        // An album plays its next video (after the last: the first only with repeat all; Python decides then).
        if (slot.album && !(cfg.repeat === "one" && slots[0] === slot)
            && (slot.album.index + 1 < slot.album.count || cfg.repeat === "all")) return albumStep(slot, 1);
        endOf(slot);
      });
    } else {
      media = document.createElement("iframe");
      // Other websites can't navigate Anki's window away or open pop-ups; YouTube's player is left as-is.
      if (spec.kind === "page") media.setAttribute("sandbox", "allow-scripts allow-same-origin");
      media.referrerPolicy = "strict-origin-when-cross-origin";
      media.src = spec.kind === "youtube" && /^https:/.test(spec.src) ? spec.src + "&cc_load_policy=0&cc_lang_pref=none" : spec.src;
      media.allow = "autoplay; encrypted-media";
      media.tabIndex = -1;
      if (spec.kind === "page") {
        media.addEventListener("load", () => {
          applySlotSpeed(slot, false);
          if (cfg.paused || slot.held) setTimeout(() => pauseSlot(slot), 1500);  // after the site starts its video
        });
      }
      if (spec.kind === "youtube") {
        media.addEventListener("load", () => {
          ytSend(slot, { event: "listening", id: "bd", channel: "widget" });
          applySlotVolume(slot);
          applySlotSpeed(slot, false);
        });
      }
    }
    slot.media = media;
    el.appendChild(media);
    if (pageFresh) restoreStill(slot);
    if (slot.audio || media.tagName === "VIDEO") unblockSound(slot);
    return slot;
  }

  // On decks with automatic audio off, Anki makes the page wait for a click before any sound. Backdrop lifts that, but it
  // takes effect a moment later, and a player built before then stays blocked for good (a silent picture, or none).
  // An empty player built now tells which it is; if blocked, the video is built again as soon as sound is allowed.
  function soundBlocked(then) {
    document.createElement("audio").play().catch((e) => { if (e.name === "NotAllowedError") then(); });
  }
  function unblockSound(slot, tries = 0) {
    soundBlocked(() => {
      slot.blocked = true;
      if (tries < 100) setTimeout(() => { if (slots.includes(slot)) unblockSound(slot, tries + 1); }, 100);
    });
    if (slot.blocked) {
      slot.blocked = false;
      setTimeout(() => {  // the answer above comes first
        if (slot.blocked || !slots.includes(slot) || !cfg || !cfg.on) return;
        slot.stale = true;
        syncSlots(normalizeStreams(cfg), false);
        style(cfg.strength);
        setVolume(cfg.volume);
        for (const s of slots) applySlotSpeed(s, false);
        layoutSlots();
        update();
      }, 0);
    }
  }

  function layoutSlots() {
    if (!layer || !slots.length) return;
    for (const s of slots) {
      s.el.classList.remove("bd-no-cover");
      if (s.media) {
        s.media.style.inset = "";
        s.media.style.width = "";
        s.media.style.height = "";
        s.media.style.left = "";
        s.media.style.top = "";
      }
    }
    const inSide = root.classList.contains("bd-side") && !root.classList.contains("bd-break")
      && !root.classList.contains("bd-peek") && !zoomed;
    if (!inSide) {
      layer.style.gridTemplateColumns = "";
      layer.style.gridTemplateRows = "";
      for (const s of slots) {
        s.el.style.gridColumn = "";
        s.el.style.gridRow = "";
      }
      if (!root.classList.contains("bd-side") && slots.length === 1 && cfg && cfg.fill_screen !== false) {
        const r = layer.getBoundingClientRect();
        const W = r.width > 20 ? r.width : (window.innerWidth || 1280);
        const H = r.height > 20 ? r.height : (window.innerHeight || 800);
        const s0 = slots[0];
        const portrait = (s0.aspect > 0 && s0.aspect < 0.85) || /\/shorts\/|tiktok\.com/i.test(s0.url || "");
        if (s0.kind === "video" && portrait && W > H * 1.1) {
          s0.el.classList.add("bd-no-cover");
        }
        if (s0.kind === "youtube" && !/\/shorts\//i.test(s0.url || "") && s0.media) {
          const a = 16 / 9;
          let iw = W, ih = H;
          if (W / H > a) ih = Math.ceil(W / a);
          else iw = Math.ceil(H * a);
          const m = s0.media;
          m.style.inset = "auto";
          m.style.width = iw + "px";
          m.style.height = ih + "px";
          m.style.left = Math.round((W - iw) / 2) + "px";
          m.style.top = Math.round((H - ih) / 2) + "px";
        }
      }
      return;
    }
    const r = layer.getBoundingClientRect();
    const sideW = Math.max(18, Math.min(65, Math.round(typeof cfg?.side_width === "number" ? cfg.side_width : 38)));
    const W = r.width > 20 ? r.width : Math.round((window.innerWidth || 1280) * (sideW / 100));
    const H = r.height > 20 ? r.height : (window.innerHeight || 800);
    const aspects = slots.map((s) => (s.aspect > 0.2 && s.aspect < 5 ? s.aspect : guessAspect(s.url)));
    const fitArea = (cw, ch, a) => {
      const w = Math.min(cw, ch * a);
      return w * (w / a);
    };
    const n = slots.length;
    if (n === 1) {
      layer.style.gridTemplateColumns = "minmax(0, 1fr)";
      layer.style.gridTemplateRows = "minmax(0, 1fr)";
      slots[0].el.style.gridColumn = "1";
      slots[0].el.style.gridRow = "1";
      return;
    }
    if (n === 2) {
      // Compare vertical stack (proportional row heights) vs 2 columns (ideal for two vertical TikTok/Shorts streams).
      const h0 = 1 / aspects[0], h1 = 1 / aspects[1];
      const f0 = Math.max(0.32, Math.min(0.68, h0 / (h0 + h1))), f1 = 1 - f0;
      const aStack = [fitArea(W, H * f0, aspects[0]), fitArea(W, H * f1, aspects[1])];
      const w0 = Math.max(0.35, Math.min(0.65, aspects[0] / (aspects[0] + aspects[1]))), w1 = 1 - w0;
      const aCols = [fitArea(W * w0, H, aspects[0]), fitArea(W * w1, H, aspects[1])];
      const minS = Math.min(...aStack), sumS = aStack[0] + aStack[1];
      const minC = Math.min(...aCols), sumC = aCols[0] + aCols[1];
      if (minC > minS * 1.03 || (minC >= minS * 0.98 && sumC > sumS * 1.05)) {
        layer.style.gridTemplateColumns = `minmax(0, ${w0.toFixed(3)}fr) minmax(0, ${w1.toFixed(3)}fr)`;
        layer.style.gridTemplateRows = "minmax(0, 1fr)";
        slots[0].el.style.gridColumn = "1"; slots[0].el.style.gridRow = "1";
        slots[1].el.style.gridColumn = "2"; slots[1].el.style.gridRow = "1";
      } else {
        layer.style.gridTemplateColumns = "minmax(0, 1fr)";
        layer.style.gridTemplateRows = `minmax(0, ${f0.toFixed(3)}fr) minmax(0, ${f1.toFixed(3)}fr)`;
        slots[0].el.style.gridColumn = "1"; slots[0].el.style.gridRow = "1";
        slots[1].el.style.gridColumn = "1"; slots[1].el.style.gridRow = "2";
      }
      return;
    }
    // 3 slots: compare 3 stacked rows, 2+1 split (wide/landscape spans full width, 2 paired), and 3 columns.
    const rawH = aspects.map((a) => 1 / a);
    const sumRaw = rawH[0] + rawH[1] + rawH[2];
    let rf = rawH.map((x) => Math.max(0.24, Math.min(0.48, x / sumRaw)));
    const rfSum = rf[0] + rf[1] + rf[2];
    rf = rf.map((x) => x / rfSum);
    const cands = [];
    const stackAreas = [0, 1, 2].map((i) => fitArea(W, H * rf[i], aspects[i]));
    cands.push({
      min: Math.min(...stackAreas), sum: stackAreas.reduce((a, b) => a + b, 0), bias: 1.01,
      cols: "minmax(0, 1fr)",
      rows: rf.map((x) => `minmax(0, ${x.toFixed(3)}fr)`).join(" "),
      cells: [["1", "1"], ["1", "2"], ["1", "3"]],
    });
    for (let k = 0; k < 3; k++) {
      const pair = [0, 1, 2].filter((i) => i !== k);
      const hk = 1 / aspects[k];
      const hp = 0.5 / Math.min(aspects[pair[0]], aspects[pair[1]]);
      const fk = Math.max(0.32, Math.min(0.65, hk / (hk + hp))), fp = 1 - fk;
      const areas = [fitArea(W, H * fk, aspects[k]), fitArea(W / 2, H * fp, aspects[pair[0]]), fitArea(W / 2, H * fp, aspects[pair[1]])];
      const topFull = k !== 2;
      const cells = [];
      cells[k] = ["1 / -1", topFull ? "1" : "2"];
      cells[pair[0]] = ["1", topFull ? "2" : "1"];
      cells[pair[1]] = ["2", topFull ? "2" : "1"];
      cands.push({
        min: Math.min(...areas), sum: areas.reduce((a, b) => a + b, 0), bias: 1,
        cols: "repeat(2, minmax(0, 1fr))",
        rows: topFull ? `minmax(0, ${fk.toFixed(3)}fr) minmax(0, ${fp.toFixed(3)}fr)` : `minmax(0, ${fp.toFixed(3)}fr) minmax(0, ${fk.toFixed(3)}fr)`,
        cells,
      });
    }
    const colAreas = [0, 1, 2].map((i) => fitArea(W / 3, H, aspects[i]));
    cands.push({
      min: Math.min(...colAreas), sum: colAreas.reduce((a, b) => a + b, 0), bias: 1,
      cols: "repeat(3, minmax(0, 1fr))",
      rows: "minmax(0, 1fr)",
      cells: [["1", "1"], ["2", "1"], ["3", "1"]],
    });
    let best = cands[0];
    for (let i = 1; i < cands.length; i++) {
      const c = cands[i];
      if (c.min * c.bias > best.min * best.bias * 1.02 || (Math.abs(c.min - best.min) <= best.min * 0.02 && c.sum > best.sum * 1.02)) {
        best = c;
      }
    }
    layer.style.gridTemplateColumns = best.cols;
    layer.style.gridTemplateRows = best.rows;
    for (let i = 0; i < 3; i++) {
      slots[i].el.style.gridColumn = best.cells[i][0];
      slots[i].el.style.gridRow = best.cells[i][1];
    }
  }

  function syncSlots(list, forceRebuild) {
    if (!layer) {
      layer = document.createElement("div");
      layer.id = "bd-layer";
      layer.setAttribute("aria-hidden", "true");  // keep screen readers on the card
      root.appendChild(layer);  // after <body>, so it sits above theme backgrounds but under all content
      timer = setInterval(report, 5000);
      fpsTimer = setInterval(() => { sampleVideoFps(); watch(); }, 2000);
      if (typeof ResizeObserver === "function") {
        layerRO = new ResizeObserver(() => layoutSlots());
        layerRO.observe(layer);
      }
    }
    const prev = forceRebuild ? [] : slots.slice();
    if (forceRebuild) {
      for (const s of slots) unmountSlot(s);
    }
    const nextSlots = [];
    const used = new Set();
    for (const spec of list) {
      const idx = prev.findIndex((s, i) => !used.has(i) && sameSlot(s, spec));
      if (idx >= 0) {
        used.add(idx);
        const existing = prev[idx];
        existing.title = spec.title || existing.title;
        if (spec.fps) existing.fps = spec.fps;
        existing.held = isHeld(existing.url);
        // A converted video's length can arrive after it started (asked from mpv): the slider appears then.
        if (existing.vod && spec.duration > 0 && !(existing.duration > 0)) existing.duration = spec.duration;
        if (existing.kind !== "youtube") {
          existing.album = spec.album && spec.album.count > 1 ? spec.album : null;
          existing.albumBusy = false;  // a switch that failed leaves the same video: its picker works again
        }
        if (existing.kind === "spotify") {
          existing.spwait = !!spec.spwait;
          applySpotifyVisuals(existing, spec);
          if (existing.spApp) {
            existing.spPlaying = !!spec.playing;
            existing.spRunning = !!spec.running;
            if (typeof spec.duration === "number") existing.duration = spec.duration;
            if (typeof spec.start === "number") existing.time = spec.start;
          }
        }
        nextSlots.push(existing);
      } else {
        nextSlots.push(mountSlot(spec));
      }
    }
    for (let i = 0; i < prev.length; i++) {
      if (used.has(i)) continue;
      // The same link reloaded as a new video (album next/previous, new quality): keep its last frame meanwhile.
      const heir = nextSlots.find((n) => n.url === prev[i].url && !prev.includes(n));
      if (heir && heir.media && heir.media.tagName === "VIDEO") {
        const p = prev[i];
        holdFrame(heir, p.media && p.media.tagName === "VIDEO" && p.media.readyState >= 2 ? p.media : (p.still && !p.still.hidden ? p.still : null));
        releaseFrame(heir);
      }
      unmountSlot(prev[i]);
    }
    // Tiles are placed with CSS order, never moved in the page: moving a website or YouTube frame would reload it.
    for (let i = 0; i < nextSlots.length; i++) {
      const el = nextSlots[i].el;
      if (el.parentNode !== layer) layer.appendChild(el);
      el.style.order = String(i);
      el.dataset.pos = String(i + 1);
    }
    slots = nextSlots;
    pageFresh = false;
    const activeUrls = new Set(slots.map((s) => s.url));
    for (const u of Array.from(seekOpenSlots)) {
      if (!activeUrls.has(u)) seekOpenSlots.delete(u);
    }
    layer.className = "bd-n" + Math.max(1, Math.min(4, slots.length));
    if (slots.length >= 1) {
      duration = slots[0].duration || 0;
      time = slots[0].time || 0;
    } else {
      duration = 0;
      time = 0;
    }
  }

  // Behind Anki: a tint over the show at the Background setting (0 = fully clear), under the card.
  function showGlass() {
    if (!glassEl) {
      glassEl = document.createElement("div");
      glassEl.id = "bd-glass";
      glassEl.setAttribute("aria-hidden", "true");
      root.appendChild(glassEl);
    }
    const a = Math.max(0, Math.min(100, Math.round(+cfg.glass_bg || 0))) / 100;
    glassEl.style.background = `rgba(${night() ? "44, 44, 44" : "245, 245, 245"}, ${a.toFixed(2)})`;
  }

  // Card window with nothing playing: Anki's own background colour, the same behind every card (the card has its own edge).
  function showDesk() {
    showGlass();
    glassEl.style.background = night() ? "#2c2c2c" : "#f5f5f5";
  }

  function hideGlass() {
    if (glassEl) glassEl.remove();
    glassEl = null;
    root.classList.remove("bd-behind");
  }

  // Independent Side Browser: compact top bar (back, forward, home, search/URL, open external, close & unload)
  // over the area where Anki's QtWebEngineView sits.
  function showPane() {
    if (!pane) {
      pane = document.createElement("div");
      pane.id = "bd-pane";
      pane.innerHTML = `
        <div class="bd-pbar">
          <button type="button" class="bd-pbtn" data-pact="pane_back" title="Back" aria-label="Back">‹</button>
          <button type="button" class="bd-pbtn" data-pact="pane_forward" title="Forward" aria-label="Forward">›</button>
          <button type="button" class="bd-pbtn bd-pbtn-sm" data-pact="pane_home" title="Home page" aria-label="Home page">⌂</button>
          <input type="text" class="bd-paddr" spellcheck="false" placeholder="Search or enter a link" aria-label="Search or link">
          <button type="button" class="bd-pbtn bd-pbtn-sm" data-pact="pane_external" title="Open in your normal browser" aria-label="Open in your normal browser">↗</button>
          <button type="button" class="bd-pbtn" data-pact="pane_close" title="Close &amp; unload (clears page; click edge tab to just hide)" aria-label="Close and unload Side Browser">×</button>
        </div>
        <div class="bd-phole"></div>`;
      pane.addEventListener("mousedown", (e) => {
        if (!e.target.closest("input")) e.preventDefault();  // bar buttons never steal Space/1–4 from the card
      });
      pane.addEventListener("click", (e) => {
        const b = e.target.closest("[data-pact]");
        if (b) sendPlayer({ act: b.dataset.pact });
      });
      const addr = pane.querySelector(".bd-paddr");
      addr.addEventListener("keydown", (e) => {
        e.stopPropagation();  // typing here never reaches Anki's shortcuts
        if (e.key === "Enter" && addr.value.trim()) {
          sendPlayer({ act: "pane_go", text: addr.value.trim() });
          addr.blur();
        } else if (e.key === "Escape") {
          addr.blur();
        }
      });
      addr.addEventListener("keyup", (e) => e.stopPropagation());
      addr.addEventListener("focus", () => addr.select());
      root.appendChild(pane);
    }
    pane.classList.toggle("bd-dark", night());
    paneInfo((cfg && cfg.pane) || {});
  }

  function hidePane() {
    if (pane) pane.remove();
    pane = null;
    lastPaneRect = "";
  }

  // A theme's bar fixed at the top of the page (Onigiri's) would cover the pane's own bar: start below it.
  function fitPaneTop() {
    if (!pane) return;
    pane.style.visibility = "hidden";
    const r = pane.getBoundingClientRect();
    const tall = window.innerHeight * 0.3;
    let top = 0;
    for (let x = r.left + 4; x < r.right; x += 24) {
      for (const y of [4, 16, 28]) {
        let el = document.elementFromPoint(x, y);
        while (el && el.shadowRoot) {
          const inner = el.shadowRoot.elementFromPoint(x, y);
          if (!inner || inner === el) break;
          el = inner;
        }
        if (!el || el === root || el === document.body || el.id === "bd-glass" || el.id === "bd-split-handle"
            || el.id === "bd-layer" || (layer && layer.contains(el))
            || pane.contains(el) || (panel && panel.contains(el))) continue;
        const b = el.getBoundingClientRect();
        if (b.height < tall && b.bottom > top) top = b.bottom;
      }
    }
    pane.style.visibility = "";
    const floating = +((cfg && cfg.pane && cfg.pane.top_inset) || 0);  // a toolbar layer over the page (Onigiri)
    top = Math.max(top ? top + 4 : 0, floating > 0 ? floating + 4 : 0);
    pane.style.top = Math.ceil(top) + "px";
  }

  // Report screen rects independently for Side Browser (pane_rect) and Behind Anki (rect).
  function reportRect(force = false) {
    const isBrowser = paneOpen() && !root.classList.contains("bd-break");
    if (isBrowser && pane) {
      fitPaneTop();
      const hole = pane.querySelector(".bd-phole");
      if (hole) {
        const b = hole.getBoundingClientRect();
        const pr = { x: Math.round(b.left), y: Math.round(b.top), w: Math.round(b.width), h: Math.round(b.height) };
        const pkey = JSON.stringify(pr);
        if (force || pkey !== lastPaneRect) {
          lastPaneRect = pkey;
          sendPlayer(Object.assign({ act: "pane_rect" }, pr));
        }
      }
    } else {
      lastPaneRect = "";
    }

    if (pmode() === "behind") {
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 800;
      let bx = 0, bw = vw;
      if (isBrowser) {
        const sideW = Math.max(18, Math.min(65, Math.round(typeof cfg?.side_width === "number" ? cfg.side_width : 38)));
        const sidePx = Math.round(vw * sideW / 100);
        const panelPad = (!root.classList.contains("bd-browser-left") && cfg && cfg.panel && vw >= 820) ? 290 : 0;
        if (root.classList.contains("bd-browser-left")) {
          bx = sidePx;
          bw = Math.max(100, vw - sidePx);
        } else {
          bx = 0;
          bw = Math.max(100, vw - sidePx - panelPad);
        }
      }
      const br = { x: bx, y: 0, w: bw, h: vh };
      const bkey = JSON.stringify(br);
      if (force || bkey !== lastBehindRect) {
        lastBehindRect = bkey;
        sendPlayer(Object.assign({ act: "rect" }, br));
      }
    } else {
      lastBehindRect = "";
    }
  }

  function paneInfo(info) {
    if (cfg && cfg.pane && info) {
      if (typeof info.title === "string") cfg.pane.title = info.title;
      if (typeof info.url === "string") cfg.pane.url = info.url;
    }
    const addr = pane && pane.querySelector(".bd-paddr");
    if (addr && document.activeElement !== addr) addr.value = (cfg && cfg.pane && cfg.pane.url) || "";
  }

  function playerInfo(info) {
    if (cfg && cfg.player && info) {
      if (typeof info.title === "string") cfg.player.title = info.title;
      if (typeof info.url === "string") cfg.player.url = info.url;
    }
    const t = panel && panel.querySelector(".bd-player-title");
    if (t && cfg && cfg.player) t.textContent = cfg.player.title || cfg.player.url || cfg.player.browser || "Browser";
  }

  function stop() {
    if (spVolTimer) { clearTimeout(spVolTimer); spVolTimer = null; }
    for (const s of slots) unmountSlot(s);
    slots = [];
    seekOpenSlots.clear();
    if (layerRO) { layerRO.disconnect(); layerRO = null; }
    if (layer) layer.remove();
    clearInterval(timer);
    clearInterval(fpsTimer);
    layer = timer = fpsTimer = null;
    time = 0;
    duration = 0;
    seeking = false;
    peekHeld = false;
    peekLocked = false;
    lastTapAt = 0;
    skipNextRelease = false;
    miniQueueOpen = false;
    if (miniQueuePop) miniQueuePop.hidden = true;
    updateMini();
    if (lastReportedLock) {
      lastReportedLock = false;
      send("backdrop:peek_locked:0");
    }
    root.classList.remove("bd-on", "bd-peek", "bd-stock-over", "bd-noglass", "bd-true-trans", "bd-break", "bd-side", "bd-side-left", "bd-resizing", "bd-scaled", "bd-fill");
    if (pmode() === "behind") root.classList.add("bd-on");  // Behind Anki keeps the clear page
    root.style.removeProperty("--bd-card-scale");
  }

  // The card's or overview container's own background colour becomes the frosted plate, so text stays readable.
  function readPlate() {
    if (!shown() && !solo()) return;
    const isStockOver = !cfg.plate && !document.querySelector(".overview-center-container, .stats-container, #overview, #overview-wrapper");
    root.classList.toggle("bd-stock-over", isStockOver);
    root.classList.remove("bd-on");
    const box = !cfg.plate && document.querySelector(".stats-container, .white-box, .congrats-card");
    const rgb = (box && rgbOf(getComputedStyle(box).backgroundColor))
      || rgbOf(getComputedStyle(document.body).backgroundColor)
      || rgbOf(getComputedStyle(root).backgroundColor)
      || (night() ? "44, 44, 44" : "255, 255, 255");
    root.classList.add("bd-on");
    root.style.setProperty("--bd-plate-rgb", rgb);
    style(cfg.strength);
  }

  // "rgb(r, g, b)" -> "r, g, b"; null for transparent or unknown colours (color-mix needs Chromium 111+).
  function rgbOf(color) {
    const m = /^rgba?\(([^)]+)\)$/.exec(color || "");
    if (!m) return null;
    const [r, g, b, a = "1"] = m[1].split(",").map((s) => s.trim());
    if (parseFloat(a) === 0) return null;
    return `${r}, ${g}, ${b}`;
  }

  function style(strength) {
    const s = strength / 100;
    const blur = Math.round(36 * (1 - s));
    const scale = cfg && cfg.kind === "page" && slots.length <= 1 ? 1 : 1 + 0.08 * (1 - s);
    root.style.setProperty("--bd-opacity", (0.3 + 0.7 * s).toFixed(2));
    root.style.setProperty("--bd-filter", blur > 0 ? `blur(${blur}px)` : "none");
    root.style.setProperty("--bd-scale", scale.toFixed(3));
    const platePct = root.classList.contains("bd-solo") ? 100
      : cfg && typeof cfg.plate_opacity === "number" ? Math.max(0, Math.min(100, cfg.plate_opacity)) : null;
    const alpha = platePct !== null
      ? platePct / 100
      : (cfg && cfg.lite ? 0.90 - 0.14 * s : 0.86 - 0.24 * s);
    const trueTrans = !!(cfg && cfg.true_transparency);
    root.classList.toggle("bd-true-trans", trueTrans);
    root.style.setProperty("--bd-plate-alpha", alpha.toFixed(2));
    const dark = night();
    if (trueTrans) {
      const glassBlur = Math.round(14 * alpha);
      const glassSat = (1 + 0.15 * alpha).toFixed(2);
      // The blur, shadow and thin edge fade with the card: a fully clear card leaves no line behind.
      const borderAlpha = ((dark ? 0.3 : 0.2) * alpha).toFixed(3);
      const shadowAlpha = (0.16 * alpha).toFixed(3);
      root.style.setProperty("--bd-glass-filter", glassBlur > 0 ? `blur(${glassBlur}px) saturate(${glassSat})` : "none");
      root.style.setProperty("--bd-plate-border", dark ? `rgba(255, 255, 255, ${borderAlpha})` : `rgba(0, 0, 0, ${borderAlpha})`);
      root.style.setProperty("--bd-plate-shadow", alpha > 0.01 ? `0 8px 32px rgba(0, 0, 0, ${shadowAlpha})` : "none");
      root.classList.toggle("bd-noglass", blur >= 18 || glassBlur <= 0 || (platePct !== null && platePct >= 95));
    } else {
      root.style.setProperty("--bd-glass-filter", "blur(14px) saturate(1.15)");
      root.style.setProperty("--bd-plate-border", dark ? "rgba(255, 255, 255, 0.14)" : "rgba(0, 0, 0, 0.09)");
      root.style.setProperty("--bd-plate-shadow", "0 8px 32px rgba(0, 0, 0, 0.16)");
      // Skip expensive second backdrop-filter blur pass when backdrop is already blurry or card is >=95% solid.
      root.classList.toggle("bd-noglass", blur >= 18 || (platePct !== null && platePct >= 95));
    }
  }

  function manualCardScale() {
    const raw = cfg && cfg.card_scale;
    return (typeof raw === "number" && Number.isFinite(raw))
      ? Math.max(70, Math.min(180, Math.round(raw)))
      : 100;
  }

  function syncCardScaleUI() {
    if (!panel || !cfg) return;
    const auto = cfg.auto_scale !== false;
    const pct = manualCardScale();
    const wrap = panel.querySelector(".bd-card-size-wrap");
    if (wrap) wrap.hidden = auto;
    const rng = panel.querySelector('input[data-key="card_scale"]');
    if (rng && document.activeElement !== rng) rng.value = String(pct);
    const valEl = panel.querySelector('[data-val="card_scale"]');
    if (valEl) valEl.textContent = pct + "%";
    const rst = panel.querySelector('[data-act="reset-card-scale"]');
    if (rst) rst.disabled = pct === 100;
  }

  function updateCardScale() {
    const visual = !!(cfg && cfg.plate && ((shown() && cfg.picture !== false) || root.classList.contains("bd-solo")));
    // Picture hidden (sound only) with "Card window when nothing plays" on: the card is resized on its own (no plate).
    const alone = !!(cfg && !visual && cfg.resize_cards && cfg.plate);
    root.classList.toggle("bd-resize", alone);
    const active = (visual || alone)
      && !root.classList.contains("bd-break") && !root.classList.contains("bd-peek");
    if (!active) {
      root.classList.remove("bd-scaled");
      root.style.removeProperty("--bd-card-scale");
      return;
    }
    let scale = 1;
    if (cfg.auto_scale !== false) {
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 800;
      let raw = 1;
      if (root.classList.contains("bd-side") || root.classList.contains("bd-browser-open")) {
        const sideW = Math.max(18, Math.min(65, Math.round(typeof cfg.side_width === "number" ? cfg.side_width : 38)));
        const leftPane = root.classList.contains("bd-side-left") || root.classList.contains("bd-browser-left");
        const panelPad = (cfg.panel && ((leftPane && vw > 620) || (!leftPane && root.classList.contains("bd-browser-open") && vw >= 820))) ? 290 : 0;
        const availW = Math.max(320, vw * (1 - sideW / 100) - panelPad);
        raw = Math.min(availW / 860, vh / 740);
      } else {
        const panelPad = (cfg.panel && vw > 620) ? 290 : 0;
        const availW = Math.max(320, vw - panelPad);
        const maxFitW = Math.max(1, (availW - 40) / 760);
        raw = Math.min(availW / 1200, vh / 740, maxFitW);
      }
      scale = Math.max(1, Math.min(1.45, raw));
    } else {
      scale = manualCardScale() / 100;
    }
    if (Math.abs(scale - 1) > 0.005) {
      root.style.setProperty("--bd-card-scale", scale.toFixed(3));
      root.classList.add("bd-scaled");
    } else {
      root.classList.remove("bd-scaled");
      root.style.removeProperty("--bd-card-scale");
    }
  }

  function syncAdv() {
    if (!panel) return;
    const adv = panel.querySelector(".bd-adv");
    const btn = panel.querySelector("[data-act=toggle-adv]");
    const body = panel.querySelector(".bd-adv-body");
    if (adv) adv.classList.toggle("bd-open", advOpen);
    if (btn) btn.setAttribute("aria-expanded", advOpen ? "true" : "false");
    if (body) body.hidden = !advOpen;
  }

  // Each stream's own level (0–100, default 100) scales the main Volume.
  const slotLevel = (url) => {
    const v = cfg && cfg.volumes && cfg.volumes[url];
    return typeof v === "number" && v >= 0 && v <= 100 ? v : 100;
  };
  const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2];
  const slotSpeed = (url) => {
    const raw = cfg && cfg.speeds && cfg.speeds[url];
    if (typeof raw !== "number" || !Number.isFinite(raw)) return 1;
    const clamped = Math.max(0.5, Math.min(2, raw));
    return SPEEDS.reduce((best, x) => (Math.abs(x - clamped) < Math.abs(best - clamped) ? x : best), 1);
  };

  function applySlotSpeed(slot, restartConv = false) {
    if (!slot || !slot.media || !cfg) return;
    const rate = slotSpeed(slot.url);
    const changed = slot.speed !== rate;
    slot.speed = rate;
    if (slot.kind === "video") {
      if (slot.live && slot.vod) {
        if (restartConv && changed) restartAt(slot, slot.time || 0);
        return;
      }
      if (slot.live) return;
      slot.media.playbackRate = rate;
      if (slot.audio) {
        if (slot.aconv) {
          if (restartConv && changed) {
            slot.aRestart = true;
            slot.aOff = Math.floor(slot.media.currentTime || slot.time || 0);
            const spd = Math.abs(rate - 1) > 0.01 ? "&speed=" + rate : "";
            slot.audio.src = slot.aBase + "?start=" + slot.aOff + spd;
            if (!slot.media.paused) slot.audio.play().catch(() => {});
          }
        } else {
          slot.audio.playbackRate = rate;
        }
      }
    } else if (slot.kind === "youtube") {
      ytSend(slot, { event: "command", func: "setPlaybackRate", args: [rate] });
    } else if (slot.kind === "spotify" && !slot.spApp && slot.audio) {
      if (slot.aconv) {
        if (restartConv && changed) {
          slot.aOff = Math.floor(slot.time || 0);
          const spd = Math.abs(rate - 1) > 0.01 ? "&speed=" + rate : "";
          slot.audio.src = slot.aBase + "?start=" + slot.aOff + spd;
          if (!cfg.paused && !slot.held) slot.audio.play().catch(() => {});
        }
      } else {
        slot.audio.playbackRate = rate;
      }
    } else if (slot.kind === "page" && slot.media.contentWindow) {
      try { slot.media.contentWindow.postMessage({ bdBridge: "rate", r: rate }, "*"); } catch (_) {}
    }
  }

  let spVolTimer = null;
  function sendSpotifyVol(v, immediate = false) {
    if (spVolTimer) { clearTimeout(spVolTimer); spVolTimer = null; }
    if (immediate) return send("backdrop:spotify_cmd:" + JSON.stringify({ cmd: "volume", val: v }));
    spVolTimer = setTimeout(() => {
      spVolTimer = null;
      send("backdrop:spotify_cmd:" + JSON.stringify({ cmd: "volume", val: v }));
    }, 140);
  }

  function applySlotVolume(slot, fromUser = false, immediate = false) {
    if (!slot || !slot.media || !cfg) return;
    const volPct = (typeof cfg.volume === "number" && Number.isFinite(cfg.volume)) ? cfg.volume : 50;
    const base = slots.length > 1 ? Math.round(volPct * slotLevel(slot.url) / 100) : volPct;
    let v = isMuted(slot.url) || zoomPaused.has(slot.url) ? 0 : base;
    if (ducking.size) v = Math.round(v / 4);
    v = Math.max(0, Math.min(100, Number.isFinite(v) ? v : 50));
    if (slot.kind === "spotify") {
      if (slot.spApp) {
        if (fromUser) sendSpotifyVol(v, immediate);
      } else if (slot.audio) {
        slot.audio.muted = v === 0;
        slot.audio.volume = v / 100;
      }
    } else if (slot.kind === "video" && slot.audio) {
      slot.media.muted = true;
      slot.audio.muted = v === 0;
      slot.audio.volume = v / 100;
    } else if (slot.kind === "video") {
      slot.media.muted = v === 0;
      slot.media.volume = v / 100;
    } else if (slot.kind === "youtube") {
      ytSend(slot, { event: "command", func: v ? "unMute" : "mute", args: [] });
      ytSend(slot, { event: "command", func: "setVolume", args: [v] });
    } else if (slot.kind === "page" && slot.media.contentWindow) {
      slot.media.contentWindow.postMessage({ bdBridge: "volume", v: v / 100 }, "*");  // a website's own video
    }
  }

  function setVolume(v, fromUser = false, immediate = false) {
    if (cfg) cfg.volume = v;
    for (const s of slots) applySlotVolume(s, fromUser, immediate);
  }

  function setPaused(paused) {
    cfg.paused = paused;
    const wasHeld = slots.filter((s) => s.held);
    if (!paused) {
      for (const s of slots) s.held = false;
      cfg.held = [];
    }
    for (const s of slots) {
      if (!s.media) continue;
      if (paused) { if (!wasHeld.includes(s)) pauseSlot(s); }
      else if (!zoomPaused.has(s.url)) resumeSlot(s);  // ones hidden behind a focused stream stay paused
    }
    set(paused ? { paused } : { paused, held: [] });
    update();
  }

  // One video paused on its own (the others keep playing); it keeps showing its frame.
  function setHeld(s, held) {
    s.held = held;
    const cur = new Set(cfg.held || []);
    held ? cur.add(s.url) : cur.delete(s.url);
    cfg.held = Array.from(cur);
    if (!cfg.paused) held ? pauseSlot(s) : resumeSlot(s);
    set({ held: cfg.held });
    update();
  }

  // A video's own Pause/Play (its row in Now Playing, or its tile during a break). With one video, or when it's the
  // last one still playing, this is the main Pause, so the main button and the break bar always agree.
  const isStopped = (s) => (s && s.spApp && s.spRunning) ? !s.spPlaying : !!(cfg.paused || (s && s.held));
  function toggleOne(s) {
    if (slots.length === 1 && s.spApp && s.spRunning) {
      setPaused(!!s.spPlaying);
      return;
    }
    const others = slots.filter((x) => x !== s);
    if (!isStopped(s)) {
      if (others.every(isStopped)) setPaused(true);  // the last one playing: same as the main Pause (Play resumes all)
      else setHeld(s, true);
      return;
    }
    if (!cfg.paused) return setHeld(s, false);
    // Everything was paused: play just this one, the rest stay paused.
    cfg.paused = false;
    for (const x of others) x.held = true;
    s.held = false;
    cfg.held = others.map((x) => x.url);
    resumeSlot(s);
    set({ paused: false, held: cfg.held });
    update();
  }

  function unload(s) {
    s.media.removeAttribute("src");
    s.media.load();
    if (s.audio) s.audio.pause();
  }

  // A paused converted stream is unloaded, which stops its converter; its last frame stays on screen.
  function pauseSlot(s) {
    if (!s.media) return;
    if (s.live) { holdFrame(s); unload(s); }
    else if (s.kind === "spotify") {
      if (s.spApp) {
        s.spPlaying = false;
        send("backdrop:spotify_cmd:" + JSON.stringify({ cmd: "pause" }));
      } else if (s.audio) {
        s.audio.pause();
      }
    }
    else if (s.kind === "video") { s.media.pause(); if (s.audio) s.audio.pause(); }
    else if (s.kind === "youtube") ytSend(s, { event: "command", func: "pauseVideo", args: [] });
    else if (s.kind === "page" && s.media.contentWindow) s.media.contentWindow.postMessage({ bdBridge: "pause" }, "*");
  }

  function resumeSlot(s) {
    if (!s.media) return;
    if (s.live && s.vod) restartAt(s, s.time || 0);  // picks up where it was
    else if (s.live) { s.media.src = s.src; releaseFrame(s); }  // a live stream rejoins where it is now
    else if (s.kind === "spotify") {
      if (s.spApp) {
        s.spPlaying = true;
        send("backdrop:spotify_cmd:" + JSON.stringify({ cmd: "play" }));
      } else if (s.audio) {
        s.audio.play().catch(() => {});
      }
    }
    else if (s.kind === "video") s.media.play().catch(() => {});
    else if (s.kind === "youtube") ytSend(s, { event: "command", func: "playVideo", args: [] });
    else if (s.kind === "page" && s.media.contentWindow) s.media.contentWindow.postMessage({ bdBridge: "play" }, "*");
  }

  // A still copy of the video's current frame, shown while the video reloads (a skip, pause or resume)
  // so the backdrop never flashes blank. Drawing a video from the local converter is allowed; nothing is read back.
  function holdFrame(s, v = s.media) {
    if (!v || (v.tagName === "VIDEO" ? v.readyState < 2 || !v.videoWidth : v.tagName !== "CANVAS" || !v.width)) return;
    if (!s.still) {
      s.still = document.createElement("canvas");
      s.still.className = "bd-still";
      s.el.appendChild(s.still);
    }
    s.still.width = v.videoWidth || v.width;
    s.still.height = v.videoHeight || v.height;
    try {
      s.still.getContext("2d").drawImage(v, 0, 0);
      s.still.hidden = false;
    } catch (_) {
      s.still.hidden = true;
    }
  }

  // Hide the still copy once the video shows a new frame.
  function releaseFrame(s) {
    const v = s.media;
    if (!s.still || s.still.hidden || !v) return;
    const done = () => { if (!s.priming && s.still) s.still.hidden = true; };
    if (typeof v.requestVideoFrameCallback === "function") v.requestVideoFrameCallback(done);
    else v.addEventListener("playing", done, { once: true });
  }

  // Going between the deck overview and the cards loads a new page, which restarts every video (a converted stream
  // needs ~2 s). The last frames are kept for the next page, so the picture stays put instead of going black.
  const STILLS = "bd-stills";
  let pageFresh = true;  // only the page's first layout uses them (later reloads keep their own frame, see syncSlots)
  addEventListener("pagehide", () => {
    if (!cfg || !cfg.on || cfg.picture === false) return;
    const out = { t: Date.now(), s: {} };
    for (const s of slots) {
      const v = s.media && s.media.tagName === "VIDEO" && s.media.readyState >= 2 && s.media.videoWidth ? s.media
        : (s.still && !s.still.hidden ? s.still : null);
      if (!v) continue;
      const vw = v.videoWidth || v.width, vh = v.videoHeight || v.height;
      try {
        const c = document.createElement("canvas");
        c.width = Math.min(640, vw);
        c.height = Math.round(c.width * vh / vw);
        c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
        out.s[s.url] = c.toDataURL("image/jpeg", 0.7);
      } catch (_) {}  // a video from a site that doesn't allow copying its picture
    }
    try { sessionStorage.setItem(STILLS, JSON.stringify(out)); } catch (_) {}
  });

  function restoreStill(s) {
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(STILLS) || "null"); } catch (_) {}
    let data = saved && Date.now() - saved.t < 15 * 60000 && saved.s && saved.s[s.url];
    const yt = s.kind === "youtube" && /(?:youtu\.be\/|\/embed\/|\/shorts\/|\/live\/|[?&]v=)([\w-]{11})/.exec(s.url || "");
    if (!data && yt) data = "https://i.ytimg.com/vi/" + yt[1] + "/mqdefault.jpg";  // YouTube's own preview picture
    if (!data || (s.kind !== "video" && s.kind !== "youtube")) return;
    const img = new Image();
    img.onload = () => {
      if (!slots.includes(s) && !s.el.isConnected) return;
      if (s.kind === "video" && (s.media.readyState >= 2 || s.priming || (s.still && !s.still.hidden))) return;  // a fresher frame is there
      if (s.kind === "youtube" && s.revealed) return;  // the player already shows its picture
      if (!s.still) {
        s.still = document.createElement("canvas");
        s.still.className = "bd-still";
        s.el.appendChild(s.still);
      }
      s.still.width = img.naturalWidth;
      s.still.height = img.naturalHeight;
      try { s.still.getContext("2d").drawImage(img, 0, 0); s.still.hidden = false; } catch (_) { return; }
      if (s.kind === "video") releaseFrame(s);
      else if (!s.revealed) s.media.classList.add("bd-wait");  // YouTube's player is black while it loads
    };
    img.src = data;
    // Never stay hidden. (A link waiting for the converter has no player: its picture stays until the video comes.)
    if (s.kind === "youtube" && s.src !== "about:blank") setTimeout(() => revealYT(s), 6000);
  }

  // YouTube's player shows its picture: drop the stand-in.
  function revealYT(s) {
    if (s.revealed) return;
    s.revealed = true;
    s.media.classList.remove("bd-wait");
    if (s.still) setTimeout(() => { if (s.still) s.still.hidden = true; }, 250);
  }

  // Turned down while Anki plays card audio (see duck() in __init__.py) or Read Aloud speaks.
  function duck(on, who = "card") {
    const before = ducking.size;
    on ? ducking.add(who) : ducking.delete(who);
    if (cfg && !before !== !ducking.size) setVolume(cfg.volume);
  }
  window.addEventListener("read-aloud", (e) => duck(!!(e.detail && e.detail.speaking), "read-aloud"));

  function ytSend(slot, msg) {
    if (slot && slot.media && slot.media.contentWindow) slot.media.contentWindow.postMessage(JSON.stringify(msg), "*");
  }

  // Status from the bridge script in another website's frame (or a frame inside it).
  const fromFrame = (w, target) => {
    for (let i = 0; w && i < 8; i++) {
      if (w === target) return true;
      if (w === w.parent) return false;
      w = w.parent;
    }
    return false;
  };
  window.addEventListener("message", (e) => {  // P pressed while a backdrop website had the keyboard
    const m = e.data;
    if (!m || typeof m !== "object" || m.bdBridge !== "peek") return;
    if (slots.some((x) => x.media && x.media.contentWindow && fromFrame(e.source, x.media.contentWindow))) peekKey(!!m.on);
  });
  window.addEventListener("message", (e) => {
    const m = e.data;
    if (!m || typeof m !== "object" || (m.bdBridge !== "status" && m.bdBridge !== "ended")) return;
    const s = slots.find((x) => x.kind === "page" && x.media && fromFrame(e.source, x.media.contentWindow));
    if (!s) return;
    if (m.bdBridge === "ended") return endOf(s);
    const could = canSlotSeek(s);
    s.bridge = { at: Date.now(), live: !!m.live };
    const dur = Number(m.duration);
    let t = Number(m.time);
    if (!m.live && Number.isFinite(dur) && dur > 0) s.duration = dur;
    if (!s.resumed) {  // first answer: pick up where this website's video was left (sites ignore a start time in the link)
      s.resumed = true;
      if (!m.live && s.start >= 5 && s.start < s.duration - 5 && t < 3) {
        e.source.postMessage({ bdBridge: "seek", t: s.start }, "*");
        t = s.start;
      }
    }
    if (!s.rateSynced) {
      s.rateSynced = true;
      const spd = slotSpeed(s.url);
      if (Math.abs(spd - 1) > 0.01) e.source.postMessage({ bdBridge: "rate", r: spd }, "*");
    }
    if (Number.isFinite(t) && !s.seeking && !(slots[0] === s && seeking)) {
      s.time = Math.max(0, t);
      if (slots[0] === s) { time = s.time; duration = s.duration; }
    }
    could === canSlotSeek(s) ? updateSeek() : update();
  });
  setInterval(() => {
    for (const s of slots) {
      if (s.kind === "page" && s.media && s.media.contentWindow) s.media.contentWindow.postMessage({ bdBridge: "watch" }, "*");
    }
    syncChrome();  // a website that loads late gets told too
  }, 1000);

  window.addEventListener("message", (e) => {
    const slot = slots.find((s) => s.media && e.source === s.media.contentWindow);
    if (!slot) return;
    let msg;
    try { msg = JSON.parse(e.data); } catch (_) { return; }
    if (msg.event === "onError") { revealYT(slot); return send("backdrop:error:" + msg.info + ":" + slot.url); }
    // Re-sync volume once YouTube's player JS is ready in case load fired before its message listener attached.
    if (!slot.ytSynced && (msg.event === "onReady" || msg.event === "infoDelivery")) {
      slot.ytSynced = true;
      applySlotVolume(slot);
      applySlotSpeed(slot, false);
    }
    const info = msg.info || {};
    // Live streams come only in H.264, which Anki's browser can't play; YouTube reports it here, not as onError.
    if (info.videoData && info.videoData.errorCode === "html5.unsupportedlive" && !slot.warned) {
      slot.warned = true;
      send("backdrop:error:live:" + slot.url);
    }
    if (info.videoData && info.videoData.title && info.videoData.title !== slot.title) {
      slot.title = info.videoData.title;
      if (slots[0] === slot) cfg.title = slot.title;
      send("backdrop:title:" + JSON.stringify({ url: slot.url, title: slot.title }));
      update();
    }
    if (info.videoData && info.videoData.isLive) {
      const wasOpen = seekOpenSlots.delete(slot.url);
      const changedLive = !slot.isLiveStream;
      slot.isLiveStream = true;
      slot.duration = 0;
      if (wasOpen || changedLive) update();
    } else if (!slot.isLiveStream && typeof info.duration === "number" && Number.isFinite(info.duration) && info.duration > 0) {
      slot.duration = info.duration;
    }
    if (typeof info.currentTime === "number" && !slot.seeking && !(slots[0] === slot && seeking)) {
      slot.time = info.currentTime;
    }
    if (typeof info.currentTime === "number" || typeof info.duration === "number" || (info.videoData && info.videoData.isLive)) {
      if (slots[0] === slot) {
        duration = slot.duration;
        time = slot.time;
      }
      updateSeek();
    }
    if (Array.isArray(info.playlist) && typeof info.playlistIndex === "number") {
      const count = info.playlist.length;
      const was = slot.album;
      if (slot.firstIndex == null) slot.firstIndex = info.playlistIndex;  // the video the saved time belongs to
      slot.album = count > 1 ? { index: Math.max(0, info.playlistIndex), count } : null;
      if (!was !== !slot.album || (was && slot.album && (was.index !== slot.album.index || was.count !== slot.album.count))) {
        slot.albumBusy = false;
        if (seekOpenSlots.has(slot.url)) update(true); else updateSeek();
      }
    }
    if (typeof info.playerState === "number") slot.ytState = info.playerState;
    // YouTube's player stops after about a minute inside Anki (ump.spsrejectfailure): play it directly instead.
    if (info.videoData && /spsreject/i.test(info.videoData.errorCode || "") && !slot.stallSent) {
      slot.stallSent = true;
      send("backdrop:error:ytstall:" + slot.url);
    }
    // Captions are a distraction behind a card; the player loads them when playback starts.
    if (info.playerState === 1 || info.playerState === 2) revealYT(slot);
    if (info.playerState === 1) {
      ytSend(slot, { event: "command", func: "unloadModule", args: ["captions"] });
      applySlotVolume(slot);
      applySlotSpeed(slot, false);
    }
    if (info.playerState === 0 && !/[?&]list=/.test(slot.src) && !slot.endedSent) {  // ended (playlists go on themselves)
      slot.endedSent = true;
      endOf(slot);
    }
    if (info.playerState === 1) slot.endedSent = false;
  });

  function report() {
    if (!cfg || !cfg.on || cfg.paused || !slots.length) return;
    for (let i = 0; i < slots.length; i++) {
      const s = slots[i];
      if ((s.live && !s.vod) || s.isLiveStream || (s.kind === "page" && !canSlotSeek(s)) || s.held) continue;
      // A YouTube playlist reopens at its first video, so a later video's time isn't saved.
      if (s.kind === "youtube" && s.album && s.album.index !== s.firstIndex) continue;
      if (s.kind === "video" && s.media && s.media.getAttribute("src") && !s.priming) {
        s.time = s.offset + s.media.currentTime * (s.vod ? (s.speed || 1) : 1);
      } else if (s.kind === "spotify" && !s.spApp && s.audio && s.audio.getAttribute("src")) {
        s.time = s.aconv ? (s.aOff + s.audio.currentTime * (s.speed || 1)) : s.audio.currentTime;
      }
      if (i === 0) time = s.time;
      if (s.time > 0) {
        if (i === 0 && slots.length === 1) send("backdrop:time:" + s.time);
        send("backdrop:slot_time:" + JSON.stringify({ url: s.url, time: s.time }));
      }
    }
  }

  function snapFps(raw) {
    if (!Number.isFinite(raw) || raw <= 0) return 0;
    const r = Math.round(raw);
    for (const std of [24, 25, 30, 48, 50, 60, 120]) {
      if (Math.abs(raw - std) <= 1.2) return std;
    }
    return r;
  }

  function sampleVideoFps() {
    let changed = false;
    const now = performance.now();
    for (const s of slots) {
      if (s.kind !== "video" || !s.media) continue;
      const v = s.media;
      if (v.paused || v.ended || v.readyState < 2 || typeof v.getVideoPlaybackQuality !== "function") {
        s.fpsSample = null;
        continue;
      }
      const frames = v.getVideoPlaybackQuality().totalVideoFrames || 0;
      if (!s.fpsSample || frames < s.fpsSample.frames) {
        s.fpsSample = { frames, t: now };
        continue;
      }
      const dt = (now - s.fpsSample.t) / 1000;
      const df = frames - s.fpsSample.frames;
      if (dt >= 1.5 && df > 0) {
        const measured = snapFps(df / dt);
        s.fpsSample = { frames, t: now };
        if (measured > 0 && measured !== s.measuredFps) {
          s.measuredFps = measured;
          changed = true;
          send("backdrop:fps:" + JSON.stringify({ url: s.url, fps: measured }));
        }
      }
    }
    if (changed) updateHint();
  }

  function updateHint() {
    const hintEl = panel && panel.querySelector(".bd-hint");
    const qBadge = panel && panel.querySelector(".bd-q-badge");
    if (!cfg) return;
    // The browser plays its own picture: Backdrop's quality and frame-rate note doesn't apply to it.
    let note = pmode() ? "" : (cfg.auto_note || "");
    const vals = Array.from(new Set(
      slots.map((s) => s.measuredFps || s.fps).filter((f) => typeof f === "number" && f > 0)
    )).sort((a, b) => a - b);
    if (vals.length && note) {
      const fpsLabel = vals.length === 1 ? `${vals[0]} fps` : `${vals[0]}–${vals[vals.length - 1]} fps`;
      const base = note.replace(/,\s*(?:up to\s+)?(?:\d+(?:[–-]\d+)?|uncapped|source)\s*fps$/i, "");
      note = `${base}, ${fpsLabel}`;
    }
    if (qBadge) {
      const m = /(?:up to\s+)?\d+(?:[–-]\d+)?\s*fps|uncapped\s*fps/i.exec(note);
      const v0 = slots[0] && slots[0].kind === "video" && slots[0].media;
      const h = v0 && v0.videoWidth ? Math.min(v0.videoWidth, v0.videoHeight) : 0;  // short edge (vertical videos too)
      qBadge.textContent = [h ? `Playing ${h}p` : "", m ? m[0] : ""].filter(Boolean).join(" · ");
    }
    if (hintEl) {
      const pk = cfg && typeof cfg.peek_key === "string" ? cfg.peek_key : "P";
      const peekHint = pk ? `Hold / 2× ${pk} to peek` : "";
      hintEl.textContent = peekHint && note ? `${peekHint} · ${note}` : (peekHint || note);
    }
  }

  // ---- Quick controls -------------------------------------------------------------------------

  const ICON = {
    film: '<path d="M4 5h16v14H4z M8 5v14 M16 5v14 M4 9h4 M4 15h4 M16 9h4 M16 15h4"/>',
    pause: '<path d="M8 5v14 M16 5v14"/>',
    play: '<path d="M7 5l12 7-12 7z"/>',
    eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    eyeOff: '<path d="M3 3l18 18 M10.6 5.1A10 10 0 0 1 12 5c6 0 10 7 10 7a17 17 0 0 1-3 3.7 M6.6 6.6C3.9 8.3 2 12 2 12s4 7 10 7a9.7 9.7 0 0 0 5.4-1.6"/>',
    power: '<path d="M12 3v9 M6.3 7.3a8 8 0 1 0 11.4 0"/>',
    coffee: '<path d="M17 8h1a4 4 0 0 1 0 8h-1 M3 8h14v9a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4V8z M6 2v3 M10 2v3 M14 2v3"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/>',
    volOn: '<path d="M11 5L6 9H2v6h4l5 4V5z M15.5 8.5a5 5 0 0 1 0 7 M18.5 5.5a9 9 0 0 1 0 13"/>',
    volOff: '<path d="M11 5L6 9H2v6h4l5 4V5z M22 9l-6 6 M16 9l6 6"/>',
    close: '<path d="M9 6l6 6-6 6"/>',
    x: '<path d="M6 6l12 12 M18 6L6 18"/>',
    reset: '<path d="M4 12a8 8 0 1 0 2.4-5.7 M4 4v5h5"/>',
    shuffle: '<path d="M16 3h5v5 M4 20L21 3 M21 16v5h-5 M15 15l6 6 M4 4l5 5"/>',
    repeat: '<path d="M17 2l4 4-4 4 M3 11V10a4 4 0 0 1 4-4h14 M7 22l-4-4 4-4 M21 13v1a4 4 0 0 1-4 4H3"/>',
    spotify: '<circle cx="12" cy="12" r="9"/><path d="M7.8 9.8c2.9-.8 6.1-.6 8.6.7 M8.4 13c2.3-.6 4.9-.4 7 .6 M9.1 16c1.7-.4 3.6-.3 5.2.4"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18 M12 3a14 14 0 0 1 0 18 M12 3a14 14 0 0 0 0 18"/>',
  };
  const svg = (name) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[name]}</svg>`;

  // The part of the window the player and the tabs can use: not under the Side Browser.
  function cardRoom() {
    const side = document.getElementById("bd-pane"), r = side && paneOpen() ? side.getBoundingClientRect() : null;
    if (!r || r.width < 20) return [0, innerWidth];
    return r.left > innerWidth - r.right ? [0, r.left] : [r.right, innerWidth];
  }

  // How hard an edge pulls on what's thrown between it and the middle, "half" pixels away: getting past the middle takes
  // about 1700 pixels a second from the edge itself, less from nearer the middle.
  const edgePull = (half) => Math.max(2200, 1700 * 1700 / 2 / Math.max(1, half));

  // ---- the little player: throw it to a corner, or off the side to tuck it away ----
  function makeMiniDrag(bar) {
    const p = { x: 0, y: 0, vx: 0, vy: 0, s: 0, sv: 0 };  // how far it is from its corner, and its squash
    const calm = window.matchMedia ? matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };
    let drag = null, frame = 0, last = 0, swallow = false, tip = null;
    const pos = () => (cfg && cfg.mini_position) || "right";
    // Left alone for a few seconds it naps in the edge, and comes out when the mouse gets near. Only a nap: it isn't
    // saved, and tucking it away yourself is different (then it stays until you click its arrow).
    const QUIET = 5000;
    let nap = false, shown = false, had = false, timer = 0, mouse = null, at = "";
    const onBreak = () => document.documentElement.classList.contains("bd-break");  // it fades by itself there
    const isTucked = () => !!(cfg && (cfg.mini_tucked || (nap && !onBreak())));

    function near() {
      if (!mouse) return false;
      const r = bar.getBoundingClientRect();
      return mouse[0] > r.left - 40 && mouse[0] < r.right + 40 && mouse[1] > r.top - 30 && mouse[1] < r.bottom + 30;
    }

    function rouse() {  // out of its nap, and start counting again
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (bar.hidden) return;
        if (drag || miniQueueOpen || onBreak() || bar.matches(":hover") || bar.querySelector(":focus-visible") || near()) return rouse();
        if (!cfg.mini_tucked) glide(() => { nap = true; });
      }, QUIET);
      if (nap) glide(() => { nap = false; });
    }

    // Anki loads a fresh page now and then: only the first one shows it off, the later ones start with it napping.
    function appear() {
      let before = false;
      try { before = !!sessionStorage.getItem("bd-mini-shown"); sessionStorage.setItem("bd-mini-shown", "1"); } catch (_) { /* no storage here */ }
      if (before && !had) nap = true; else rouse();
      shown = had = true;
    }

    function dress() {
      const at = pos(), tucked = isTucked();
      for (const el of [bar, miniQueuePop]) {
        if (!el) continue;
        el.classList.toggle("bd-mini-left", at.endsWith("left"));
        el.classList.toggle("bd-mini-top", at.startsWith("top"));
        el.style.setProperty("--bd-top-inset", ((cfg && cfg.top_inset) || 0) + "px");
      }
      bar.classList.toggle("bd-mini-tucked", tucked);
      makeWay();
      bar.querySelector(".bd-mini-grip").textContent = at.endsWith("left") ? "›" : "‹";
      bar.querySelector(".bd-mini-tuck").textContent = at.endsWith("left") ? "‹" : "›";
    }

    // An edge tab moved to the same spot: step aside so it doesn't cover the buttons.
    function makeWay() {
      if (drag) return;
      const h = home(), top = h.y - h.h / 2 - 4, bottom = h.y + h.h / 2 + 4;
      const [L, R] = cardRoom(), onLeft = (x) => x < (L + R) / 2;
      const hit = panel && [...panel.querySelectorAll(".bd-dock .bd-tab")].some((t) => {
        const r = t.getBoundingClientRect();
        return r.height && onLeft(r.left) === onLeft(h.x) && r.bottom > top && r.top < bottom;
      });
      const want = hit ? "34px" : "0px", was = bar.style.getPropertyValue("--bd-clear") || "0px";
      if (want === was) return;
      for (const el of [bar, miniQueuePop]) if (el) el.style.setProperty("--bd-clear", want);
      p.x += h.x - home().x;  // glide there
      wake();
    }

    function draw() {
      const still = !p.x && !p.y && !p.s, sp = Math.hypot(p.vx, p.vy);
      if (!still && sp > 40) tip = Math.atan2(p.vy, p.vx);
      const a = tip || 0;
      bar.style.transform = still ? "" : `translate(${p.x.toFixed(2)}px, ${p.y.toFixed(2)}px) rotate(${a.toFixed(3)}rad)`
        + ` scale(${(1 + p.s).toFixed(4)}, ${(1 - p.s * 0.7).toFixed(4)}) rotate(${(-a).toFixed(3)}rad)`;
    }

    function step(now) {
      frame = 0;
      let left = Math.min(0.05, (now - last) / 1000 || 0.016);
      last = now;
      const k = drag ? 1500 : 300, c = drag ? 68 : 23, tx = drag ? drag.tx : 0, ty = drag ? drag.ty : 0;
      for (; left > 0; left -= 0.004) {
        const dt = Math.min(0.004, left);
        p.vx += (k * (tx - p.x) - c * p.vx) * dt; p.x += p.vx * dt;
        p.vy += (k * (ty - p.y) - c * p.vy) * dt; p.y += p.vy * dt;
        const want = Math.min(0.13, Math.hypot(p.vx, p.vy) / 12000);
        p.sv += (460 * (want - p.s) - 15 * p.sv) * dt;
        p.s = Math.max(-0.12, Math.min(0.17, p.s + p.sv * dt));
      }
      const busy = drag || Math.abs(p.x) > 0.2 || Math.abs(p.y) > 0.2 || Math.hypot(p.vx, p.vy) > 4 || Math.abs(p.s) > 0.002 || Math.abs(p.sv) > 0.02;
      if (!busy) rest(); else { draw(); frame = requestAnimationFrame(step); }
    }
    const rest = () => { p.x = p.y = p.vx = p.vy = p.s = p.sv = 0; draw(); };
    function wake() {
      if (calm.matches) { if (drag) { p.x = drag.tx; p.y = drag.ty; p.s = 0; draw(); } else rest(); return; }
      if (!frame) { last = performance.now(); frame = requestAnimationFrame(step); }
    }

    // Where its corner is and how big it is there, leaving the animation out of it.
    function home() {
      const was = bar.style.transform;
      bar.style.transform = "none";
      const r = bar.getBoundingClientRect();
      bar.style.transform = was;
      return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height };
    }

    function settle(changes) {  // you put it there
      glide(() => { nap = false; Object.assign(cfg, changes); });
      rouse();
      set(changes);
    }

    function glide(change) {  // to a new corner, in or out of the edge: it goes there from where it is now
      const h0 = home(), cx = h0.x + p.x, cy = h0.y + p.y;
      change();
      dress();
      const h1 = home();
      p.x = cx - h1.x; p.y = cy - h1.y;
      wake();
    }

    function move(e) {
      const now = performance.now();
      if (!drag.on) {
        if (Math.hypot(e.clientX - drag.fx, e.clientY - drag.fy) < 5) return;  // still a click
        drag.on = true;
        bar.classList.add("bd-dragging");
        if (miniQueueOpen) { miniQueueOpen = false; renderMiniQueue(); updateMini(); }
        if (isTucked()) {  // pulled out of the edge
          cfg.mini_tucked = nap = false;
          dress();
          const h = home();
          drag.ox = e.clientX - h.x; drag.oy = e.clientY - h.y; drag.fx = e.clientX; drag.fy = e.clientY;
          p.x = drag.ox; p.y = drag.oy;
        }
      }
      drag.tx = drag.ox + e.clientX - drag.fx; drag.ty = drag.oy + e.clientY - drag.fy;
      drag.trail.push([now, e.clientX, e.clientY]);
      while (drag.trail.length > 2 && now - drag.trail[0][0] > 90) drag.trail.shift();
      wake();
    }

    function drop(e) {
      bar.removeEventListener("pointermove", move);
      bar.removeEventListener("pointerup", drop);
      bar.removeEventListener("pointercancel", drop);
      const d = drag;
      drag = null;
      if (!d.on) return;
      bar.classList.remove("bd-dragging");
      swallow = e.type === "pointerup";
      setTimeout(() => { swallow = false; }, 0);
      const h = home(), [L, R] = cardRoom(), a = d.trail[0], z = d.trail[d.trail.length - 1];
      const dt = Math.max(0.016, (z[0] - a[0]) / 1000), idle = performance.now() - z[0] > 80;
      const vx = idle ? 0 : (z[1] - a[1]) / dt, vy = idle ? 0 : (z[2] - a[2]) / dt;
      const cx = h.x + d.tx, cy = h.y + d.ty, px = cx + vx * 0.14;
      const over = (x) => Math.max(x + h.w / 2 - R, L - (x - h.w / 2));
      const atEdge = z[1] < L + 14 || z[1] > R - 14;  // the mouse can't go further than the screen
      const tuck = atEdge || over(cx) > h.w * 0.35 || (over(cx) > -40 && Math.abs(vx) > 700 && over(px) > h.w * 0.35);
      // Every side pulls on it: a light throw comes back, a hard one gets past the middle and goes to the other side.
      const far = (c, v, a, b) => {
        const mid = (a + b) / 2, half = Math.max(1, (b - a) / 2), low = c < mid;
        return (low ? v > 0 : v < 0) && v * v > 2 * edgePull(half) * Math.abs(mid - c) ? !low : low;  // true: left or top
      };
      const at = (far(cy, vy, 0, innerHeight) ? "top-" : "") + (far(cx, vx, L, R) ? "left" : "right");
      settle({ mini_position: at, mini_tucked: tuck });
    }

    bar.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || drag || e.target.closest("input")) return;
      drag = { fx: e.clientX, fy: e.clientY, ox: p.x, oy: p.y, tx: p.x, ty: p.y, on: false, trail: [[performance.now(), e.clientX, e.clientY]] };
      bar.addEventListener("pointermove", move);
      bar.addEventListener("pointerup", drop);
      bar.addEventListener("pointercancel", drop);
      try { e.target.setPointerCapture(e.pointerId); } catch (_) { /* a made-up pointer */ }
    });
    bar.addEventListener("click", (e) => {
      if (swallow) { swallow = false; e.stopPropagation(); e.preventDefault(); return; }
      if (e.target.closest(".bd-mini-grip")) { e.stopPropagation(); if (cfg.mini_tucked) settle({ mini_tucked: false }); else rouse(); }
      if (e.target.closest(".bd-mini-tuck")) {
        e.stopPropagation();
        if (miniQueueOpen) { miniQueueOpen = false; renderMiniQueue(); updateMini(); }
        settle({ mini_tucked: true });
      }
    }, true);
    document.addEventListener("mousemove", (e) => {
      mouse = [e.clientX, e.clientY];
      if (nap && !drag && !e.buttons && !bar.hidden && !cfg.mini_tucked && near()) rouse();
    }, { passive: true });
    document.documentElement.addEventListener("mouseleave", () => { mouse = null; });
    return { dress: () => {
      if (drag) return;
      if (!shown) appear(); else if (nap && at !== pos()) rouse();  // a new corner picked in Settings: show it there
      at = pos();
      dress();
    }, gone: () => { shown = false; nap = false; clearTimeout(timer); }, makeWay: () => { if (!bar.hidden) makeWay(); } };
  }

  // ---- the two edge tabs: drag them up and down, pull them apart, push them together ----
  // One outline is drawn behind both, so the join between them can stretch like gum and snap. Each tab follows its
  // place on a damped spring; a second spring squashes and stretches it. Nothing runs while they're at rest.
  let dockTabs = null;
  let miniDrag = null;
  function makeDock(dock) {
    const SNAP = 48, STICK = 12, EDGE = 8, ROUND = 10, LIFT = 30, TICK = 0.004;
    const NS = "http://www.w3.org/2000/svg";
    const tabs = [...dock.querySelectorAll(".bd-tab")];
    const goo = document.createElementNS(NS, "svg");
    goo.setAttribute("class", "bd-goo"); goo.setAttribute("aria-hidden", "true");
    const shape = goo.appendChild(document.createElementNS(NS, "path"));
    const edge = document.createElementNS(NS, "path");
    edge.setAttribute("class", "bd-goo-edge");
    goo.insertBefore(edge, shape);
    const line = goo.appendChild(document.createElementNS(NS, "path"));
    line.setAttribute("class", "bd-goo-line");
    dock.prepend(goo);
    const calm = window.matchMedia ? matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };
    // y: centre, in window pixels. x: 0 at the right edge, lx at the left one. n: how flat it ducks against its edge.
    // c: how much of a circle it is. air: off its edge. free: the gum has snapped, it's a loose ball.
    const t = tabs.map(() => ({ y: 0, v: 0, rest: 0, aim: 0, s: 0, sv: 0, x: 0, vx: 0, ax: 0, n: 0, nv: 0, c: 0, cv: 0, left: false, air: false, free: false, fly: false, to: null }));
    let joined = true, flip = false;  // flip: the globe is the upper one
    let h = 0, w = 0, lx = 0, drag = null, frame = 0, last = 0, behind = 0, laid = "", swallow = false;

    const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
    const low = () => EDGE + h / 2, high = () => Math.max(EDGE + h / 2, innerHeight - EDGE - h / 2);
    const up = () => (flip ? 1 : 0), sideOf = (i) => (i === up() ? -1 : 1), flipFor = (i, above) => (above ? i === 1 : i === 0);
    const edgeX = (p) => (p.left ? lx : 0), away = (p) => Math.abs(p.x - edgeX(p)), mates = () => t[0].left === t[1].left;
    const still = (p) => {
      p.y = p.aim; p.x = p.ax; p.v = p.s = p.sv = p.vx = p.n = p.nv = p.cv = 0;
      p.air = away(p) > 0.5; p.free = p.free && p.air; p.c = p.free ? 1 : 0;
    };

    // Everything below is drawn as if on the right edge (x = w is the edge); X mirrors it for a tab on the left one.
    function draw() {
      if (!h) return;
      const top = innerHeight / 2 - h;  // the dock is centred in the window, two tabs tall
      const box = t.map((p, i) => {
        const sy = 1 + p.s, sx = (1 - p.s * 0.55) * (1 - p.n);
        const off = p.y - top - h * (i + 0.5);
        const squash = p.s || p.n ? ` scale(${sx.toFixed(4)}, ${sy.toFixed(4)})` : "";
        tabs[i].style.transform = Math.abs(off) < 0.01 && !p.x && !squash ? "" : `translate(${p.x.toFixed(2)}px, ${off.toFixed(2)}px)${squash}`;
        tabs[i].style.transformOrigin = p.free ? "50% 50%" : p.left ? "0% 50%" : "100% 50%";
        tabs[i].classList.toggle("bd-out", p.air);
        return { x: w - w * sx, a: p.y - top - h * sy / 2, b: p.y - top + h * sy / 2, out: p.air ? away(p) : 0, free: p.free, c: p.c, sx, left: p.left };
      });
      const f = (n) => n.toFixed(2), A = box[up()], B = box[1 - up()];
      const X = (q, x) => f(q.left ? lx + w - x : x);
      const head = (q) => `M${X(q, w)} ${f(q.a)}H${X(q, q.x + ROUND)}Q${X(q, q.x)} ${f(q.a)} ${X(q, q.x)} ${f(q.a + ROUND)}`;
      const foot = (q) => `V${f(q.b - ROUND)}Q${X(q, q.x)} ${f(q.b)} ${X(q, q.x + ROUND)} ${f(q.b)}H${X(q, w)}`;
      // Being pulled: it bulges out of the edge on a neck of gum that thins as it goes.
      const hanging = (q) => {
        const g = q.out, k = Math.min(1, g / 20), half = (q.b - q.a) / 2, c = (q.a + q.b) / 2;
        const base = half * (1 - 0.1 * k), neck = half * (1 - 0.5 * k), l = q.x - g, r = w - g - 8 * k, m = w - g * 0.45, x = (n) => X(q, n);
        return `M${x(w)} ${f(c - base)}C${x(w)} ${f(c - neck)} ${x(m + g * 0.2)} ${f(c - neck)} ${x(m)} ${f(c - neck)}`
          + `C${x(m - g * 0.2)} ${f(c - neck)} ${x(r + 10 * k)} ${f(q.a)} ${x(r)} ${f(q.a)}`
          + `H${x(l + ROUND)}Q${x(l)} ${f(q.a)} ${x(l)} ${f(q.a + ROUND)}V${f(q.b - ROUND)}Q${x(l)} ${f(q.b)} ${x(l + ROUND)} ${f(q.b)}H${x(r)}`
          + `C${x(r + 10 * k)} ${f(q.b)} ${x(m - g * 0.2)} ${f(c + neck)} ${x(m)} ${f(c + neck)}`
          + `C${x(m + g * 0.2)} ${f(c + neck)} ${x(w)} ${f(c + neck)} ${x(w)} ${f(c + base)}`;
      };
      // Snapped off: a ball (or something between a tab and a ball, on the way).
      const ball = (q) => {
        const c = clamp(q.c, 0, 1), cx = w / 2 - q.out, y = (q.a + q.b) / 2, b = (q.b - q.a) / 2, a = (w + (h - w) * c) / 2 * q.sx;
        const ix = ROUND + (a - ROUND) * c, iy = ROUND + (b - ROUND) * c, ex = a * c, ey = b * c, x = (n) => X(q, n);  // corners: inner, edge
        const E = `${f(ex)} ${f(ey)} 0 0 ${q.left ? 0 : 1}`, I = `${f(ix)} ${f(iy)} 0 0 ${q.left ? 0 : 1}`;
        return `M${x(cx - a + ix)} ${f(y - b)}H${x(cx + a - ex)}A${E} ${x(cx + a)} ${f(y - b + ey)}V${f(y + b - ey)}A${E} ${x(cx + a - ex)} ${f(y + b)}`
          + `H${x(cx - a + ix)}A${I} ${x(cx - a)} ${f(y + b - iy)}V${f(y - b + iy)}A${I} ${x(cx - a + ix)} ${f(y - b)}Z`;
      };
      const gap = Math.max(0, B.a - A.b), pair = joined && mates() && !A.out && !B.out;
      if (pair) {
        const pull = Math.min(1, gap / SNAP), mid = (A.b + B.a) / 2, r = Math.min(ROUND, gap / 2), x = (n) => X(A, n);
        const neck = Math.min(w - 3, Math.max(A.x, B.x) + w * 0.92 * Math.sqrt(pull));
        const bend = gap ? r + gap * 0.32 : 0;
        shape.setAttribute("d", gap < 0.5 ? `${head(A)}V${f(mid)}H${x(B.x)}${foot(B)}`
          : `${head(A)}V${f(A.b - r)}C${x(A.x)} ${f(A.b - r + bend)} ${x(neck)} ${f(mid - gap * 0.25)} ${x(neck)} ${f(mid)}`
            + `C${x(neck)} ${f(mid + gap * 0.25)} ${x(B.x)} ${f(B.a + r - bend)} ${x(B.x)} ${f(B.a + r)}${foot(B)}`);
        line.setAttribute("d", `M${x(Math.max(A.x, B.x))} ${f(mid)}H${x(w)}`);
        line.style.opacity = Math.max(0, 1 - gap / 6);
      } else {  // a loose one on top
        shape.setAttribute("d", [...box].sort((a, b) => a.out - b.out).map((q) => (q.free ? ball(q) : q.out ? hanging(q) : head(q) + foot(q))).join(""));
        line.style.opacity = 0;
      }
      edge.setAttribute("d", shape.getAttribute("d"));
      const apart = !pair || gap > 2;
      tabs.forEach((tab, i) => {  // the highlight behind an icon has the outline's corners
        const T = apart || i === up() ? ROUND : 0, Z = apart || i !== up() ? ROUND : 0;
        tab.style.borderRadius = t[i].left ? `0 ${T}px ${Z}px 0` : `${T}px 0 0 ${Z}px`;
      });
    }

    function step(now) {
      frame = 0;
      let busy = !!drag;
      behind += Math.min(0.05, (now - last) / 1000 || 0.016);
      last = now;
      for (; behind >= TICK; behind -= TICK) {  // small, equal steps: the same at any frame rate
        const dt = TICK;
        t.forEach((p, i) => {
          const held = drag && drag.i === i;
          if (p.fly) {
            if (fall(p, dt)) touchDown(i);
          } else {
            p.v += ((held ? 1500 : 420) * (p.aim - p.y) - (held ? 62 : 25) * p.v) * dt;
            p.y += p.v * dt;
            p.vx += ((held ? 1300 : 480) * (p.ax - p.x) - (held ? 52 : 34) * p.vx) * dt;
            p.x = clamp(p.x + p.vx * dt, lx, 0);
          }
          const off = away(p);
          if (off > 1) p.air = true;
          else if (p.air && !p.free && p.ax === edgeX(p)) {  // a tug that sprang back
            p.air = false; p.x = p.ax; p.vx = 0;
            p.sv -= 4; if (mates()) t[1 - i].sv += 3;
          }
          p.nv += (-260 * p.n - 17 * p.nv) * dt;
          p.n = clamp(p.n + p.nv * dt, -0.12, 0.6);
          p.cv += (620 * ((p.free ? (held ? 1 : clamp(off / 26, 0, 1)) : 0) - p.c) - 26 * p.cv) * dt;
          p.c += p.cv * dt;
          const want = p.free ? clamp((Math.abs(p.v) - Math.abs(p.vx)) / 3600, -0.24, 0.26) : clamp(Math.abs(p.v) / 3600, 0, 0.26);
          p.sv += (520 * (want - p.s) - 15 * p.sv) * dt;
          p.s = clamp(p.s + p.sv * dt, -0.24, 0.34);
        });
      }
      for (const p of t) {
        if (p.fly || Math.abs(p.aim - p.y) > 0.1 || Math.abs(p.v) > 2 || Math.abs(p.s) > 0.002 || Math.abs(p.sv) > 0.02
          || Math.abs(p.ax - p.x) > 0.1 || Math.abs(p.vx) > 2 || Math.abs(p.n) > 0.002 || Math.abs(p.cv) > 0.02 || Math.abs(p.nv) > 0.02) busy = true;
      }
      if (!busy) t.forEach(still);
      draw();
      if (!busy && miniDrag) miniDrag.makeWay();
      if (busy) frame = requestAnimationFrame(step);
    }

    function wake() {
      if (calm.matches) {
        t.forEach((p, i) => { if (p.fly) touchDown(i); });
        t.forEach(still);
        draw();
        if (!drag && miniDrag) miniDrag.makeWay();
        return;
      }
      if (!frame) { last = performance.now(); frame = requestAnimationFrame(step); }
    }

    // Put both where they were left (or in the middle), without moving anything that's being dragged.
    // Saved as [video %, globe %, 1 if joined, 1 if the video one is on the left, 1 if the globe is].
    const keyOf = (saved) => JSON.stringify([saved, h, w, innerHeight, Math.round(lx)]);
    function place() {
      if (drag) return;
      const nh = tabs[0].offsetHeight, nw = dock.offsetWidth;
      if (!nh || !nw) return;  // hidden while the panel is open
      const old = cfg && Array.isArray(cfg.tabs) && cfg.tabs.length >= 3 ? cfg.tabs : [50, 50, 1];
      const saved = [old[0], old[1], old[2] ? 1 : 0, old[3] ? 1 : 0, old[4] ? 1 : 0];
      h = nh; w = nw; lx = Math.min(-1, cardRoom()[0] - dock.getBoundingClientRect().left);
      const key = keyOf(saved);
      if (key === laid) return;
      laid = key;
      goo.setAttribute("width", w); goo.setAttribute("height", h * 2);
      t.forEach((p, i) => { p.left = !!saved[3 + i]; });
      flip = saved[1] < saved[0]; joined = !!saved[2] && mates();
      let a = saved[up()] / 100 * innerHeight, b = saved[1 - up()] / 100 * innerHeight;
      if (joined) { const m = clamp((a + b) / 2, low() + h / 2, Math.max(low() + h / 2, high() - h / 2)); a = m - h / 2; b = m + h / 2; }
      else if (mates()) { b = clamp(b, low() + h, high()); a = clamp(a, low(), Math.max(low(), b - h - STICK)); }
      else { a = clamp(a, low(), high()); b = clamp(b, low(), high()); }
      cancelAnimationFrame(frame); frame = 0;
      [a, b].forEach((y, k) => { const p = t[k ? 1 - up() : up()]; p.rest = p.aim = y; p.ax = edgeX(p); p.free = p.fly = false; still(p); });
      draw();
      if (miniDrag) miniDrag.makeWay();
    }

    // Where a loose one lands if you let go here: straight across to the nearer edge. In the other one's way, it goes
    // right above it or below it, whichever side of its middle you were on (and that one only moves if there's no room).
    function landing(want, i, above = want < t[1 - i].rest) {
      const p = t[1 - i].rest, y = clamp(want, low(), high());
      if (!mates() || ((above ? p - want : want - p) - h > STICK && Math.abs(y - p) >= h)) return { joined: false, d: y, p, above };
      const u = clamp(above ? p - h : p, low(), high() - h);
      return { joined: true, d: above ? u : u + h, p: above ? u + h : u, above };
    }

    function move(e) {
      const i = drag.i, d = t[i], p = t[1 - i], dy = e.clientY - drag.from, y0 = drag.y + dy;
      const now = performance.now();
      drag.trail.push([now, e.clientX, e.clientY]);
      while (drag.trail.length > 2 && now - drag.trail[0][0] > 90) drag.trail.shift();
      const pull = d.left ? e.clientX - drag.fromX : drag.fromX - e.clientX;
      if (!drag.on) {
        if (Math.abs(dy) < 5 && pull < 10) return;  // still a click
        drag.on = true;
        dock.classList.add("bd-dragging");
      }
      if (!d.free && pull > LIFT) {  // the gum snaps: it's loose
        d.free = d.air = true; d.sv -= 6; d.cv = 9; if (mates()) p.sv += 5;
        drag.x0 = edgeX(d); joined = false; p.aim = p.rest;
      }
      if (d.free) {
        const x = clamp(drag.x0 + e.clientX - drag.fromX, lx, 0);
        d.left = x < lx / 2;
        const order = flipFor(i, y0 < p.rest), off = Math.abs(x - edgeX(d));
        if (order !== flip) {  // passing the other one's middle: it ducks out of the way
          flip = order;
          if (mates() && off < 110) { p.n = Math.max(p.n, 0.12); p.nv = 9; }
        }
        if (off >= 6) {
          d.ax = x; d.aim = clamp(y0, low(), high());
          return wake();
        }
        d.free = false; drag.fromX = e.clientX;  // against an edge again: an ordinary drag, from here
      }
      const bulge = pull > 10 && pull <= LIFT && Math.abs(dy) < pull ? (pull - 10) * 0.6 : 0;
      d.ax = edgeX(d) + (d.left ? bulge : -bulge);
      if (!mates()) { d.aim = clamp(y0, low(), high()); return wake(); }
      const side = sideOf(i);
      const y = side > 0 ? clamp(y0, low() + h, high()) : clamp(y0, low(), high() - h);
      let gap = (y - p.rest) * side - h;
      if (!joined && gap <= STICK) { joined = true; d.sv -= 3; p.sv -= 3; }  // they touch: stick
      if (joined && gap > SNAP) { joined = false; d.sv += 5; p.sv += 6; p.v -= side * 240; }  // the gum snaps
      if (gap < 0) { p.rest = y - side * h; gap = 0; }  // pushed along
      d.aim = y;
      p.aim = p.rest + (joined ? side * Math.min(9, gap * 0.2) : 0);
      wake();
    }

    // How fast it was going when you let go, in pixels a second; nothing if you held still first or barely moved.
    function throwOf(trail) {
      const a = trail[0], z = trail[trail.length - 1];
      if (performance.now() - z[0] > 60 || z[0] - a[0] < 8) return [0, 0];
      const dt = (z[0] - a[0]) / 1000, vx = (z[1] - a[1]) / dt, vy = (z[2] - a[2]) / dt, sp = Math.hypot(vx, vy);
      return sp < 120 ? [0, 0] : [vx, vy].map((n) => n * Math.min(1, 5000 / sp));
    }

    // Let go in the open, a ball is in the pull of the nearer edge, like gravity: a light throw makes an arc and falls
    // back, a hard one gets past the middle, where the other edge takes over. It bounces off the top and the bottom.
    // One step of that; true once it has come down on an edge.
    function fall(p, dt) {
      p.left = p.x < lx / 2;
      p.vx += (p.left ? -1 : 1) * edgePull(-lx / 2) * dt;
      p.x += p.vx * dt;
      p.v *= 1 - 1.1 * dt;
      p.y += p.v * dt;
      if (p.y < low() || p.y > high()) {
        p.y = clamp(p.y, low(), high());
        p.sv -= Math.min(9, Math.abs(p.v) / 160);
        p.v *= -0.55;
      }
      if (p.x > lx && p.x < 0) return false;
      p.x = clamp(p.x, lx, 0);
      if (Math.abs(p.vx) < 900) return true;
      p.vx *= -0.25;  // too fast to stick at once: a small hop
      return false;
    }

    function release(i, vx, vy, want) {
      const d = t[i];
      Object.assign(d, { fly: true, vx, v: vy });
      const q = { ...d };  // where this will end: the steps are always the same size, so the real flight ends there too
      for (let n = 0; n < 5000 && !fall(q, TICK); n++);
      d.left = q.left;
      d.to = { ...landing(vx || vy ? q.y + q.v * 0.08 : want, i), left: q.left };
    }

    function touchDown(i) {
      const d = t[i], p = t[1 - i], to = d.to, hit = Math.min(1, Math.abs(d.vx) / 1800);
      Object.assign(d, { fly: false, free: false, air: false, left: to.left, vx: 0, c: 0, cv: 0, rest: to.d, aim: to.d });
      d.x = d.ax = edgeX(d);
      d.sv -= 5 + 5 * hit; d.nv += 9 * hit;
      flip = flipFor(i, to.above); joined = to.joined;
      p.rest = p.aim = to.p;
      if (mates()) p.sv += joined ? 5 + 5 * hit : 3 * hit;
    }

    function drop(e) {
      const { i, on, y, from, trail } = drag;
      tabs[i].removeEventListener("pointermove", move);
      tabs[i].removeEventListener("pointerup", drop);
      tabs[i].removeEventListener("pointercancel", drop);
      drag = null;
      if (!on) return;
      dock.classList.remove("bd-dragging");
      swallow = e.type === "pointerup";
      setTimeout(() => { swallow = false; }, 0);
      const d = t[i], p = t[1 - i], [vx, vy] = e.type === "pointerup" ? throwOf(trail) : [0, 0];
      let end = null;
      if (d.free) {
        release(i, vx, vy, y + e.clientY - from);
        end = d.to;
      } else {
        if (joined) {  // flicked along the edge, a pair slides on together
          const s = sideOf(i), m = clamp(p.rest + vy * 0.12, s > 0 ? low() : low() + h, s > 0 ? high() - h : high());
          p.rest = m; d.rest = m + s * h;
        } else if (vy) {  // and a single one slides until it bumps into the other
          const to = landing(d.aim + vy * 0.12, i, mates() ? sideOf(i) < 0 : undefined);
          if (to.joined) { joined = true; d.sv -= 4; p.sv += 5; }
          d.rest = to.d; p.rest = to.p;
        } else d.rest = d.aim;
        d.aim = d.rest; d.ax = edgeX(d);
        end = { d: d.rest, p: p.rest, joined, left: d.left };
      }
      p.aim = p.rest;
      // Saved right away, also when it's still in the air: the next card may come first.
      const pct = (n) => Math.round(n / innerHeight * 10000) / 100, both = (a, b) => (i ? [b, a] : [a, b]);
      const tabsNow = [...both(pct(end.d), pct(end.p)), end.joined ? 1 : 0, ...both(end.left ? 1 : 0, p.left ? 1 : 0)];
      if (cfg) cfg.tabs = tabsNow;
      laid = keyOf(tabsNow);
      set({ tabs: tabsNow });
      wake();
    }

    tabs.forEach((tab, i) => {
      tab.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || drag) return;
        place();
        const p = t[i], caught = p.fly;  // caught in the air: hold it where it is
        if (caught) { p.fly = false; p.ax = p.x; p.aim = p.y; p.vx = p.v = 0; joined = false; dock.classList.add("bd-dragging"); }
        drag = { i, from: e.clientY, fromX: e.clientX, x0: p.x, y: caught ? p.y : p.rest, on: caught, trail: [[performance.now(), e.clientX, e.clientY]] };
        try { tab.setPointerCapture(e.pointerId); } catch (_) { /* a made-up pointer */ }
        tab.addEventListener("pointermove", move);
        tab.addEventListener("pointerup", drop);
        tab.addEventListener("pointercancel", drop);
        if (!calm.matches) { t[i].sv -= 1.6; wake(); }  // a little press
      });
      tab.addEventListener("dragstart", (e) => e.preventDefault());
    });
    dock.addEventListener("click", (e) => { if (swallow) { swallow = false; e.stopPropagation(); e.preventDefault(); } }, true);
    window.addEventListener("resize", place);
    return { place };
  }

  function buildPanel() {
    if (!breakPill) {
      breakPill = document.createElement("div");
      breakPill.id = "bd-break-pill";
      // One tap sets a timer (it starts from that moment and is kept for the next break); "Off" just counts up.
      breakPill.innerHTML = `<span class="bd-break-text">Break</span>
        <span class="bd-break-len" role="group" aria-label="Break timer" title="Break timer: counts down from when you pick it, and next break uses it too">
          <span class="bd-break-len-lbl">Timer</span>${[0, 5, 10, 15, 20, 30].map((m) =>
            `<button type="button" class="bd-len" data-min="${m}">${m ? m : "Off"}</button>`).join("")}<span class="bd-break-len-lbl">min</span>
        </span>
        <button type="button" class="bd-pill-pause" data-act="pause-all"></button>
        <button type="button" class="bd-pill-pause" data-act="show-all" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M13 13h7v7h-7z"/></svg><span>Show all</span></button>
        <button type="button" class="bd-back" data-act="back-study">Back to Study</button>
        <span class="bd-break-bar" aria-hidden="true"><span></span></span>`;
      breakPill.addEventListener("mousedown", (e) => e.preventDefault());  // the card keeps the keyboard
      // The bar stays open while the mouse rests on it.
      breakPill.addEventListener("pointerenter", () => { overPill = true; wake(); });
      breakPill.addEventListener("pointerleave", () => { overPill = false; wake(); });
      breakPill.addEventListener("click", (e) => {
        if (e.target.closest("[data-act=back-study]")) return send("backdrop:break:0");
        if (e.target.closest("[data-act=pause-all]")) return cfg && cfg.on && setPaused(!cfg.paused);
        if (e.target.closest("[data-act=show-all]")) return setZoom(null);
        const len = e.target.closest(".bd-len");
        if (!len) return;
        const m = parseInt(len.dataset.min, 10) || 0;
        const info = Object.assign({}, (cfg && cfg.break_info) || { active: true, elapsed: 0 }, { minutes: m });
        if (m) info.left = m * 60; else delete info.left;
        updateBreak(info);  // show it right away; the next tick from Anki agrees
        set({ break_minutes: m });
      });
      root.appendChild(breakPill);
    }
    if (!splitHandle) {
      splitHandle = document.createElement("div");
      splitHandle.id = "bd-split-handle";
      splitHandle.title = "Drag to resize split pane";
      splitHandle.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || (!root.classList.contains("bd-side") && !root.classList.contains("bd-browser-open"))) return;
        e.preventDefault();
        try { splitHandle.setPointerCapture(e.pointerId); } catch (_) {}
        root.classList.add("bd-resizing");
        if (paneOpen()) sendPlayer({ act: "pane_resizing", on: true });
        let curW = Math.max(18, Math.min(65, Math.round(typeof cfg?.side_width === "number" ? cfg.side_width : 38)));
        const move = (ev) => {
          const vw = Math.max(320, window.innerWidth || 1280);
          const onLeft = root.classList.contains("bd-side-left") || root.classList.contains("bd-browser-left");
          const rightShift = (!onLeft && root.classList.contains("bd-browser-open") && cfg && cfg.panel && vw >= 820) ? 290 : 0;
          const dist = onLeft ? ev.clientX : (vw - rightShift - ev.clientX);
          curW = Math.max(18, Math.min(65, Math.round((dist / vw) * 100)));
          if (cfg) cfg.side_width = curW;
          root.style.setProperty("--bd-side-w", curW + "vw");
          if (dockTabs) dockTabs.place();
          layoutSlots();
          updateCardScale();
          reportRect();
        };
        const up = () => {
          splitHandle.removeEventListener("pointermove", move);
          splitHandle.removeEventListener("pointerup", up);
          splitHandle.removeEventListener("pointercancel", up);
          root.classList.remove("bd-resizing");
          if (paneOpen()) sendPlayer({ act: "pane_resizing", on: false });
          set({ side_width: curW });
        };
        splitHandle.addEventListener("pointermove", move);
        splitHandle.addEventListener("pointerup", up);
        splitHandle.addEventListener("pointercancel", up);
      });
      root.appendChild(splitHandle);
    }
    if (!miniBar) {
      miniBar = document.createElement("div");
      miniBar.id = "bd-mini";
      miniBar.hidden = true;
      miniBar.innerHTML = `<button type="button" class="bd-mini-grip" data-act="mini-untuck" aria-label="Show the player" title="Show the player">‹</button>`
        + `<div class="bd-mini-head" title="Drag to any corner, or off the side to tuck it away">`
        + `<span class="bd-mini-title"></span>`
        + `<button type="button" class="bd-mini-qbtn" data-act="mini-queue" aria-label="Show queue" title="Show queue">▲</button>`
        + `<button type="button" class="bd-mini-tuck" data-act="mini-tuck" aria-label="Tuck away" title="Tuck away to the side">›</button>`
        + `</div>`
        + `<div class="bd-mini-ctrl">`
        + `<button type="button" class="bd-mini-mode bd-mini-shuffle" data-act="mini-shuffle" aria-label="Shuffle" title="Shuffle" hidden>${svg("shuffle")}</button>`
        + `<button type="button" class="bd-mini-ico" data-act="mini-prev" aria-label="Previous video or song" title="Previous (restarts first, tap again to go back)">⏮</button>`
        + `<button type="button" class="bd-mini-skip" data-act="mini-back10" aria-label="Back 10 seconds" title="Back 10s">-10</button>`
        + `<button type="button" class="bd-mini-pause" data-act="mini-pause" aria-label="Pause" title="Pause">${svg("pause")}</button>`
        + `<span class="bd-mini-live" hidden><span class="bd-mini-dot"></span><span class="bd-mini-live-txt">Live</span></span>`
        + `<button type="button" class="bd-mini-skip" data-act="mini-fwd10" aria-label="Forward 10 seconds" title="Forward 10s">+10</button>`
        + `<button type="button" class="bd-mini-ico" data-act="mini-next" aria-label="Next video or song" title="Next">⏭</button>`
        + `<button type="button" class="bd-mini-mode bd-mini-repeat" data-act="mini-repeat" aria-label="Repeat" title="Repeat">${svg("repeat")}</button>`
        + `</div>`
        + `<div class="bd-mini-seek" hidden>`
        + `<span class="bd-mini-t bd-mini-t-now">0:00</span>`
        + `<span class="bd-mini-track"><input type="range" class="bd-mini-range" min="0" max="100" value="0" aria-label="Scrub position">`
        + `<span class="bd-mini-bubble" hidden>0:00</span></span>`
        + `<span class="bd-mini-t bd-mini-t-dur">0:00</span>`
        + `</div>`;
      miniBar.addEventListener("mousedown", (e) => {
        if (!e.target.closest("input[type=range]")) e.preventDefault();
      });
      miniDrag = makeMiniDrag(miniBar);
      miniBar.addEventListener("click", (e) => {
        const b = e.target.closest("[data-act]");
        if (!b || !slots.length) return;
        const s0 = slots[0];
        const act = b.dataset.act;
        if (act === "mini-prev") {
          // Like Spotify: more than 3 s in, Previous restarts this one; near the start it goes back one.
          // (The Spotify app does this itself.)
          if (!s0.spApp && canSlotSeek(s0) && (s0.time || 0) > 3) seekSlotTo(s0, 0);
          else if (s0.album) albumStep(s0, -1);
          else send("backdrop:prev:" + s0.url);
        } else if (act === "mini-repeat") {
          const order = cfg.repeat_list ? ["off", "all", "one"] : ["off", "one", "shuffle"];
          const i = order.indexOf(cfg.repeat || "off");
          cfg.repeat = order[(i + 1) % order.length];
          if (cfg.up_next) cfg.up_next.repeat = cfg.repeat === "one";
          send("backdrop:repeat:" + cfg.repeat);
          updateMini();
          renderUpNext();
        } else if (act === "mini-shuffle") {
          if (cfg.up_next && (cfg.up_next.shuffle === true || cfg.up_next.shuffle === false)) {
            cfg.up_next.shuffle = !cfg.up_next.shuffle;
            set({ shuffle: cfg.up_next.shuffle });
            updateMini();
            update();
          }
        } else if (act === "mini-back10") {
          if (canSlotSeek(s0)) seekSlotTo(s0, (s0.time || 0) - 10);
        } else if (act === "mini-pause") {
          toggleOne(s0);
        } else if (act === "mini-fwd10") {
          if (canSlotSeek(s0)) seekSlotTo(s0, (s0.time || 0) + 10);
        } else if (act === "mini-next") {
          if (s0.album) albumStep(s0, 1);
          else send("backdrop:skip:" + s0.url);
        } else if (act === "mini-queue") {
          miniQueueOpen = !miniQueueOpen;
          renderMiniQueue();
          updateMini();
          if (miniQueueOpen && s0.spApp) send("backdrop:spotify_queue_refresh");
        }
      });
      const mr = miniBar.querySelector(".bd-mini-range");
      const bubble = miniBar.querySelector(".bd-mini-bubble");
      // The time bubble over the seek bar (like YouTube): where the pointer is, or where the thumb is while dragging.
      const showBubble = (sec, frac) => {
        bubble.textContent = fmtTime(sec);
        bubble.style.left = (Math.max(0, Math.min(1, frac)) * 100) + "%";
        bubble.hidden = false;
      };
      mr.addEventListener("pointermove", (e) => {
        const s0 = slots[0];
        if (!s0 || !(s0.duration > 0)) return;
        if (seeking) return;  // dragging: the input event shows the thumb's time
        const r = mr.getBoundingClientRect();
        const frac = r.width ? (e.clientX - r.left) / r.width : 0;
        showBubble(frac * (+mr.max || 0), frac);
      });
      mr.addEventListener("pointerleave", () => { if (!seeking) bubble.hidden = true; });
      mr.addEventListener("input", () => {
        const s0 = slots[0];
        if (!s0) return;
        seeking = true;
        s0.seeking = true;
        const max = +mr.max || 1;
        showBubble(+mr.value, +mr.value / max);
        const now = miniBar.querySelector(".bd-mini-t-now");
        if (now) now.textContent = fmtTime(+mr.value);
      });
      mr.addEventListener("change", () => {
        const s0 = slots[0];
        seeking = false;
        bubble.hidden = true;
        if (s0) {
          s0.seeking = false;
          seekSlotTo(s0, +mr.value);
        }
        mr.blur();
      });
      mr.addEventListener("pointerup", () => mr.blur());
      root.appendChild(miniBar);
    }
    if (!miniQueuePop) {
      miniQueuePop = document.createElement("div");
      miniQueuePop.id = "bd-mini-queue";
      miniQueuePop.hidden = true;
      miniQueuePop.addEventListener("mousedown", (e) => e.preventDefault());
      miniQueuePop.addEventListener("click", (e) => {
        if (qDrag) return;
        const b = e.target.closest("[data-act]");
        if (!b) return;
        const act = b.dataset.act;
        if (act === "mini-queue") {
          miniQueueOpen = false;
          renderMiniQueue();
          updateMini();
        } else if (act === "shuffle") {
          if (cfg && cfg.up_next) {
            cfg.up_next.shuffle = !cfg.up_next.shuffle;
            set({ shuffle: cfg.up_next.shuffle });
            renderMiniQueue();
            update();
          }
        } else if (act === "spotify") {
          send("backdrop:spotify_btn");
        } else if (act === "spotify-queue-auth") {
          send("backdrop:spotify_queue_auth");
        } else if (act === "q-refresh") {
          send("backdrop:spotify_queue_refresh");
        } else if (act === "q-next") {
          const s0 = slots[0];
          if (s0 && s0.album) albumStep(s0, 1);
          else if (s0) send("backdrop:skip:" + s0.url);
        } else if (act === "q-jump") {
          const row = b.closest(".bd-q-item");
          if (row) {
            const qj = { source: row.dataset.qSource, index: parseInt(row.dataset.qIndex, 10) };
            if (row.dataset.qUri) qj.uri = row.dataset.qUri;
            set({ queue_jump: qj });
          }
        } else if (act === "q-remove") {
          const row = b.closest(".bd-q-item");
          if (row) set({ queue_remove: { source: row.dataset.qSource, index: parseInt(row.dataset.qIndex, 10) } });
        }
      });
      miniQueuePop.addEventListener("pointerdown", (e) => {
        const handle = e.target.closest(".bd-q-drag");
        if (!handle || e.button !== 0) return;
        const row = handle.closest(".bd-q-item");
        if (!row) return;
        e.preventDefault();
        try { handle.setPointerCapture(e.pointerId); } catch (_) {}
        const src = row.dataset.qSource;
        const fromIdx = parseInt(row.dataset.qIndex, 10);
        const siblings = Array.from(miniQueuePop.querySelectorAll(`.bd-q-item[data-q-source="${src}"]`));
        qDrag = { handle, row, src, fromIdx, toIdx: fromIdx, siblings };
        row.classList.add("bd-q-dragging");
      });
      miniQueuePop.addEventListener("pointermove", (e) => {
        if (!qDrag) return;
        const { siblings, row } = qDrag;
        let best = qDrag.toIdx;
        for (let i = 0; i < siblings.length; i++) {
          const r = siblings[i].getBoundingClientRect();
          if (e.clientY >= r.top && e.clientY <= r.bottom) {
            best = i;
            break;
          }
        }
        if (best !== qDrag.toIdx) {
          qDrag.toIdx = best;
          for (const el of siblings) el.classList.remove("bd-q-over");
          if (siblings[best] && siblings[best] !== row) siblings[best].classList.add("bd-q-over");
        }
      });
      const endQDrag = () => {
        if (!qDrag) return;
        const { row, src, fromIdx, toIdx, siblings } = qDrag;
        qDrag = null;
        row.classList.remove("bd-q-dragging");
        for (const el of siblings) el.classList.remove("bd-q-over");
        if (fromIdx !== toIdx && Number.isFinite(fromIdx) && Number.isFinite(toIdx)) {
          const items = (cfg && cfg.queue_view && cfg.queue_view.items) || [];
          const sameSrc = items.filter((it) => it.source === src);
          if (fromIdx >= 0 && fromIdx < sameSrc.length && toIdx >= 0 && toIdx < sameSrc.length) {
            const moved = sameSrc.splice(fromIdx, 1)[0];
            sameSrc.splice(toIdx, 0, moved);
            sameSrc.forEach((it, idx) => { it.index = idx; });
            const other = items.filter((it) => it.source !== src);
            cfg.queue_view.items = src === "queue" ? [...sameSrc, ...other] : [...other, ...sameSrc];
            renderMiniQueue();
          }
          set({ queue_move: { source: src, from: fromIdx, to: toIdx } });
        }
      };
      miniQueuePop.addEventListener("pointerup", endQDrag);
      miniQueuePop.addEventListener("pointercancel", endQDrag);
      root.appendChild(miniQueuePop);
    }
    if (panel) return;
    panel = document.createElement("div");
    panel.id = "bd-panel";
    panel.innerHTML = `
      <div class="bd-dock" role="group" aria-label="Backdrop and Side Browser">
        <button type="button" class="bd-tab bd-tab-backdrop" data-act="toggle" aria-label="Show backdrop video controls" title="Backdrop Video controls (drag to move; pull it out and drop it anywhere on either side)">${svg("film")}</button>
        <button type="button" class="bd-tab bd-tab-browser" data-act="toggle-browser" aria-label="Toggle Side Browser" title="Side Browser (drag to move; pull it out and drop it anywhere on either side)">${svg("globe")}</button>
      </div>
      <div class="bd-box" role="region" aria-label="Backdrop video">
        <div class="bd-head">
          <div class="bd-head-title"><span>Backdrop Video</span><span class="bd-now"></span></div>
          <div class="bd-head-btns">
            <button type="button" class="bd-icon bd-head-browser" data-act="toggle-browser" aria-label="Toggle Side Browser" title="Side Browser">${svg("globe")}</button>
            <button type="button" class="bd-icon" data-act="toggle" aria-label="Hide controls" title="Hide">${svg("close")}</button>
          </div>
        </div>
        <div class="bd-buttons">
          <button class="bd-icon" data-act="pause"></button>
          <button class="bd-icon" data-act="reset"></button>
          <button class="bd-icon" data-act="picture"></button>
          <button class="bd-icon" data-act="break"></button>
          <button class="bd-icon" data-act="power"></button>
        </div>
        <div class="bd-nav" role="tablist" aria-label="Backdrop sections">
          <button type="button" class="bd-nav-btn" role="tab" data-act="switch-tab" data-tab="controls">Controls</button>
          <button type="button" class="bd-nav-btn" role="tab" data-act="switch-tab" data-tab="library">Library</button>
        </div>
        <div class="bd-pane" data-pane="controls">
          <div class="bd-card bd-slots-card">
            <div class="bd-card-head">
              <span class="bd-label bd-slots-title">Now Playing</span>
              <div class="bd-head-actions">
                <button type="button" class="bd-sec-btn" data-act="browse" title="Find or add another video">+ Browse</button>
                <button type="button" class="bd-sec-btn bd-spotify-btn" data-act="spotify" aria-label="Connect Spotify" title="Connect Spotify">${svg("spotify")}</button>
              </div>
            </div>
            <div class="bd-slots"></div>
            <div class="bd-upnext" hidden></div>
            <div class="bd-empty-play" hidden>
              <span>No video playing yet.</span>
              <div class="bd-empty-actions">
                <button type="button" class="bd-primary-btn" data-act="browse">${svg("search")}<span>Browse Videos</span></button>
                <button type="button" class="bd-sec-btn bd-spotify-btn" data-act="spotify" aria-label="Connect Spotify" title="Connect Spotify">${svg("spotify")}</button>
              </div>
              <label class="bd-check bd-solo-check" title="Show the narrow study card on a plain background (sized by Auto-scale / Card size) when no video is on">
                <input type="checkbox" data-key="resize_cards"><span>Card window when nothing plays</span>
              </label>
            </div>
          </div>
          <div class="bd-card bd-vol-card">
            <label class="bd-slider"><span class="bd-slider-head"><span>Volume</span><span class="bd-val" data-val="volume"></span></span><input type="range" min="0" max="100" data-key="volume"></label>
          </div>
          <div class="bd-card bd-adv">
            <button type="button" class="bd-adv-toggle" data-act="toggle-adv" aria-expanded="false"><span>Advanced</span><span class="bd-adv-chev" aria-hidden="true">▸</span></button>
            <div class="bd-adv-body" hidden>
              <div class="bd-behind-only" hidden>
                <label class="bd-slider" title="How much of Anki's background shows over the show behind it (0 = fully clear)"><span class="bd-slider-head"><span>Background</span><span class="bd-val" data-val="glass_bg"></span></span><input type="range" min="0" max="100" data-key="glass_bg"></label>
                <label class="bd-slider" title="How solid the card is"><span class="bd-slider-head"><span>Study card</span><span class="bd-val" data-val="plate_opacity"></span></span><input type="range" min="0" max="100" data-key="plate_opacity"></label>
              </div>
              <div class="bd-backdrop-only">
                <label class="bd-slider"><span class="bd-slider-head"><span>Backdrop</span><span class="bd-val" data-val="strength"></span></span><input type="range" min="0" max="100" data-key="strength"></label>
                <label class="bd-slider"><span class="bd-slider-head"><span>Study card</span><span class="bd-val" data-val="plate_opacity"></span></span><input type="range" min="0" max="100" data-key="plate_opacity"></label>
                <label class="bd-check" title="Also fade the card's blur and shadow as you slide Study card down (a thin edge stays)">
                  <input type="checkbox" data-key="true_transparency"><span>Clear card (no blur)</span>
                </label>
                <label class="bd-check" title="Fill the whole background edge-to-edge (trims a little top/bottom or sides when the window shape differs from the video)">
                  <input type="checkbox" data-key="fill_screen"><span>Fill screen (no borders)</span>
                </label>
              </div>
              <label class="bd-check bd-dock-video-check" title="Show your Backdrop video in a clear column beside your cards instead of blurred behind them">
                <input type="checkbox" data-key="side_by_side"><span>Dock video to side</span>
              </label>
              <div class="bd-side-only" hidden>
                <div class="bd-pills bd-side-pos-pills" role="group" aria-label="Video side">
                  <button type="button" class="bd-mode-pill" data-side-pos="left" title="Show video on the left, cards on the right">Left</button>
                  <button type="button" class="bd-mode-pill" data-side-pos="right" title="Show video on the right, cards on the left">Right</button>
                </div>
              </div>
              <label class="bd-check" title="Proportionally scale review cards up as the window gets larger (stays at 100% on smaller windows)">
                <input type="checkbox" data-key="auto_scale"><span>Auto-scale card with window</span>
              </label>
              <div class="bd-card-size-wrap" hidden>
                <div class="bd-slider">
                  <span class="bd-slider-head">
                    <span>Card size</span>
                    <span class="bd-size-meta">
                      <span class="bd-val" data-val="card_scale">100%</span>
                      <button type="button" class="bd-mini-btn" data-act="reset-card-scale" title="Reset card size to Anki's normal 100%">Reset</button>
                    </span>
                  </span>
                  <input type="range" min="70" max="180" step="5" data-key="card_scale" aria-label="Card size">
                </div>
              </div>
              <div class="bd-adv-sep"></div>
              <div class="bd-quality" title="Highest quality to play. A video never plays above its own quality. Live streams (Twitch) use more battery at higher settings.">
                <div class="bd-card-head"><span class="bd-label">Stream Quality</span><span class="bd-q-badge"></span></div>
                <div class="bd-pills" role="group" aria-label="Stream quality">
                  <button type="button" class="bd-pill" data-quality="auto">Auto</button>
                  <button type="button" class="bd-pill" data-quality="360">360</button>
                  <button type="button" class="bd-pill" data-quality="480">480</button>
                  <button type="button" class="bd-pill" data-quality="720">720</button>
                  <button type="button" class="bd-pill" data-quality="1080">1080</button>
                  <button type="button" class="bd-pill" data-quality="1440">1440</button>
                  <button type="button" class="bd-pill" data-quality="2160" title="The video's own best quality (up to 4K). Never above what the video has">Max</button>
                </div>
                <div class="bd-sub-label" title="Lower uses less CPU and battery; the backdrop is blurred, so 24 or 30 usually looks the same.">Frame rate</div>
                <div class="bd-pills" role="group" aria-label="Frame rate">
                  <button type="button" class="bd-pill" data-fps="auto" title="Picks 30–60 fps for you, based on your computer and how many videos are playing">Auto</button>
                  <button type="button" class="bd-pill" data-fps="15" title="Lowest that still looks like smooth motion. Saves the most CPU and battery; the blur hides the difference">15</button>
                  <button type="button" class="bd-pill" data-fps="24" title="Film rate. Most movies and many online videos are 24, so nothing is dropped">24</button>
                  <button type="button" class="bd-pill" data-fps="30" title="The usual rate for web videos and most live streams (Twitch, YouTube Live)">30</button>
                  <button type="button" class="bd-pill" data-fps="45" title="A middle step for 60 fps streams on slower computers">45</button>
                  <button type="button" class="bd-pill" data-fps="0" title="The stream's own frame rate, no limit (60 fps streams stay 60). Uses the most CPU">Source</button>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="bd-pane" data-pane="library">
          <div class="bd-card">
            <div class="bd-card-head"><span class="bd-label">Add a Video</span></div>
            <button type="button" class="bd-primary-btn bd-browse-full" data-act="browse" aria-label="Browse or search for a video" title="Search / Browse in Anki">${svg("search")}<span>Browse / Search Videos</span></button>
            <button class="bd-offer" data-act="offer" hidden></button>
            <form class="bd-link">
              <input type="text" placeholder="Paste a link…" aria-label="Video link" spellcheck="false">
              <button type="submit">Play</button>
              <button type="button" class="bd-add" data-act="add" title="Add alongside current video (up to 4)" hidden>+</button>
            </form>
          </div>
          <div class="bd-card bd-favorites"></div>
          <div class="bd-card bd-recent"></div>
        </div>
        <div class="bd-hint">Hold / 2× P to peek</div>
      </div>`;
    root.appendChild(panel);

    const input = panel.querySelector(".bd-link input");
    // Buttons never take keyboard focus, so Space and the answer keys keep working on the card.
    panel.addEventListener("mousedown", (e) => { if (!e.target.closest("input[type=text], input[type=range]")) e.preventDefault(); });
    panel.addEventListener("click", (e) => {
      const el = e.target.closest("[data-act], [data-url], [data-quality], [data-fps], [data-layout], [data-side-pos]");
      if (!el) return;
      const act = el.dataset.act;
      if (act === "toggle-adv") {
        advOpen = !advOpen;
        syncAdv();
        return;
      }
      if (act === "reset-card-scale") {
        cfg.card_scale = 100;
        syncCardScaleUI();
        updateCardScale();
        set({ card_scale: 100 });
        return;
      }
      if (act === "switch-tab") {
        activeTab = el.dataset.tab === "library" ? "library" : "controls";
        update(true);
        if (activeTab === "library") askLive(true);
        return;
      }
      if (act === "browse-url") {
        if (el.dataset.browseUrl) send("backdrop:browse_url:" + el.dataset.browseUrl);
        return;
      }
      if (act === "toggle-slot-seek") {
        const u = el.dataset.slotUrl;
        const s = slots.find((x) => x.url === u);
        if (!canSlotSeek(s)) return;
        seekOpenSlots.has(u) ? seekOpenSlots.delete(u) : seekOpenSlots.add(u);
        update(true);
        return;
      }
      if (act === "hold-slot") {
        const s = slots.find((x) => x.url === el.dataset.slotUrl);
        if (s) toggleOne(s);
        return;
      }
      if (act === "album-slot") {
        const s = slots.find((x) => x.url === el.dataset.slotUrl);
        if (s) albumStep(s, parseInt(el.dataset.delta || "0", 10));
        return;
      }
      if (act === "skip-slot") {
        const u = el.dataset.slotUrl;
        const s = slots.find((x) => x.url === u);
        const delta = parseFloat(el.dataset.delta || "0");
        if (s && Number.isFinite(delta)) seekSlotTo(s, (s.time || 0) + delta);
        return;
      }
      if (act === "speed-slot") {
        const u = el.dataset.slotUrl;
        const s = slots.find((x) => x.url === u);
        const spd = parseFloat(el.dataset.speed || "1");
        if (s && Number.isFinite(spd)) {
          cfg.speeds = Object.assign({}, cfg.speeds || {}, { [s.url]: spd });
          applySlotSpeed(s, true);
          set({ speeds: { [s.url]: slotSpeed(s.url) } });
          update(true);
        }
        return;
      }
      if (act === "mute-slot") {
        const u = el.dataset.slotUrl;
        const cur = new Set(cfg.muted || []);
        cur.has(u) ? cur.delete(u) : cur.add(u);
        cfg.muted = Array.from(cur);
        setVolume(cfg.volume, true, true);
        set({ muted: cfg.muted });
        update();
        return;
      }
      if (act === "remove-slot") return set({ remove_url: el.dataset.slotUrl });
      if (act === "toggle-fav") {
        const u = el.dataset.saveUrl, t = el.dataset.saveTitle || "";
        if (!u) return;
        cfg.favorites = cfg.favorites || [];
        const has = cfg.favorites.some((it) => it.url === u);
        if (has) {
          cfg.favorites = cfg.favorites.filter((it) => it.url !== u);
          selectedUrls.delete(u);
        } else {
          cfg.favorites.unshift({ url: u, title: t });
        }
        update(true);
        return set({ toggle_favorite: { url: u, title: t } });
      }
      if (act === "toggle-select") {
        selectMode = !selectMode;
        if (!selectMode) selectedUrls.clear();
        update(true);
        return;
      }
      if (act === "toggle-select-item") {
        const u = el.dataset.saveUrl;
        if (selectedUrls.has(u)) selectedUrls.delete(u);
        else if (selectedUrls.size < maxSlots()) selectedUrls.add(u);
        update(true);
        return;
      }
      if (act === "clear-selected") {
        selectedUrls.clear();
        update(true);
        return;
      }
      if (act === "play-selected") {
        if (selectedUrls.size > 0) {
          const list = Array.from(selectedUrls).slice(0, maxSlots());
          selectMode = false;
          selectedUrls.clear();
          update(true);
          set({ play_urls: list });
        }
        return;
      }
      if (act === "add-saved") {
        if (el.dataset.saveUrl) set({ add_url: el.dataset.saveUrl });
        return;
      }
      if (act === "replace-pick") {
        replacing = { url: el.dataset.saveUrl, title: el.dataset.saveTitle || "" };
        activeTab = "controls";  // Now Playing is there
        update(true);
        return;
      }
      if (act === "replace-cancel") {
        replacing = null;
        update(true);
        return;
      }
      if (act === "replace-slot") {
        const pick = replacing;
        replacing = null;
        if (pick) set({ replace: { old: el.dataset.slotUrl, new: pick.url } });
        update(true);
        return;
      }
      if (act === "rename-fav") {
        renaming = el.dataset.saveUrl;
        update(true);
        return;
      }
      if (act === "remove-fav") {
        const u = el.dataset.saveUrl;
        cfg.favorites = (cfg.favorites || []).filter((it) => it.url !== u);
        selectedUrls.delete(u);
        update(true);
        return set({ remove_favorite: u });
      }
      if (act === "toggle-browser") {
        sendPlayer({ act: "pane_toggle" });
        return;
      }
      if (act === "forget-recent") {
        const u = el.dataset.recentUrl;
        cfg.recent = (cfg.recent || []).filter((r) => r.url !== u);
        if (!cfg.on && cfg.url === u) cfg.url = "";
        update();
        return set({ forget_recent: u });
      }
      if (act === "add") {
        const val = input.value.trim();
        if (val) {
          set({ add_url: val });
          input.value = "";
          input.blur();
        }
        return;
      }
      if (el.dataset.url) {
        if (e.shiftKey) {
          send("backdrop:browse_url:" + el.dataset.url);
          return;
        }
        return set({ url: el.dataset.url });
      }
      if (el.dataset.sidePos) {
        const pos = el.dataset.sidePos === "left" ? "left" : "right";
        cfg.side_position = pos;
        const docked = videoDocked();
        root.classList.toggle("bd-side-left", !!(docked && pos === "left"));
        root.classList.toggle("bd-browser-left", !!(paneOpen() && pos === "left"));
        layoutSlots();
        updateCardScale();
        reportRect();
        update();
        return set({ side_position: pos });
      }
      if (el.dataset.fps) {
        cfg.fps = el.dataset.fps;
        set({ fps: cfg.fps });
        update();
        return;
      }
      if (el.dataset.quality) {
        cfg.quality = el.dataset.quality;
        report();  // so the other file starts where this one is
        set({ quality: cfg.quality });
        update();
        return;
      }
      if (act === "toggle") {
        cfg.panel = !cfg.panel;
        if (!cfg.panel) advOpen = false;
        root.classList.toggle("bd-panel-open", cfg.panel);
        syncAdv();
        updateCardScale();
        reportRect();  // the browser beside the card makes room for the panel
        set({ panel: cfg.panel });
        if (cfg.panel) {
          miniQueueOpen = false;
          renderMiniQueue();
          send("backdrop:clip");
          askLive(true);  // dots right away (answers are cached in Python, so this is cheap)
        }
      }
      if (act === "pause") setPaused(!cfg.paused);
      if (act === "reset") send("backdrop:reset");
      if (act === "skip-next" && slots[0]) send("backdrop:skip:" + slots[0].url);
      if (act === "shuffle" && cfg.up_next) {
        cfg.up_next.shuffle = !cfg.up_next.shuffle;
        set({ shuffle: cfg.up_next.shuffle });
        update();
      }
      if (act === "menu-pick") return menuPick(el.dataset.pick);
      if (act === "picture") {
        cfg.picture = cfg.picture === false;
        root.classList.toggle("bd-nopic", !cfg.picture);
        updateCardScale();
        set({ picture: cfg.picture });
        update();
      }
      if (act === "power") set({ on: !cfg.on });
      if (act === "break") {
        const nextBreak = !(cfg && cfg.break_info && cfg.break_info.active);
        if (nextBreak && cfg.panel) {
          closePanel();
          set({ panel: false });
        }
        send("backdrop:break:" + (nextBreak ? "1" : "0"));
      }
      if (act === "browse") send("backdrop:browse");
      if (act === "spotify") send("backdrop:spotify_btn");
      if (act === "yt-signin") send("backdrop:yt_signin");
      if (act === "offer") set({ url: el.dataset.link });
    });
    panel.addEventListener("contextmenu", (e) => {
      const spBtn = e.target.closest(".bd-spotify-btn");
      if (spBtn && cfg && cfg.spotify_connected) {
        e.preventDefault();
        openSpotifyMenu(e.clientX, e.clientY);
        return;
      }
      const item = e.target.closest(".bd-item[data-url]");
      if (!item || !item.dataset.url) return;
      e.preventDefault();
      openMenu(item, e.clientX, e.clientY);
    });
    document.addEventListener("mousedown", (e) => {
      if (menu && !menu.contains(e.target)) closeMenu();
      if (miniQueueOpen && miniQueuePop && !miniQueuePop.contains(e.target) && (!miniBar || !miniBar.contains(e.target))) {
        miniQueueOpen = false;
        renderMiniQueue();
        updateMini();
      }
    }, true);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (menu) closeMenu();
        if (miniQueueOpen) {
          miniQueueOpen = false;
          renderMiniQueue();
          updateMini();
        }
      }
    }, true);
    for (const range of panel.querySelectorAll("input[type=range]")) {
      const key = range.dataset.key;
      if (!key) continue;
      range.addEventListener("input", () => {
        if (key === "card_scale") {
          cfg.card_scale = Math.max(70, Math.min(180, Math.round(+range.value)));
          syncCardScaleUI();
          updateCardScale();
          return;
        }
        cfg[key] = +range.value;
        for (const valEl of panel.querySelectorAll(`[data-val="${key}"]`)) valEl.textContent = cfg[key] + "%";
        for (const twin of panel.querySelectorAll(`input[type=range][data-key="${key}"]`)) if (twin !== range) twin.value = range.value;
        if (key === "strength" || key === "plate_opacity") style(cfg.strength);
        else if (key === "glass_bg" && pmode() === "behind") showGlass();
        else if (key === "volume") {
          setVolume(cfg.volume, true, false);
          if (slots.length === 1) {
            const sv = panel.querySelector(".bd-slot-vol");
            if (sv) sv.value = String(cfg.volume);
            const svv = panel.querySelector(".bd-slot-vol-val");
            if (svv && !isMuted(slots[0].url)) svv.textContent = cfg.volume + "%";
          }
        }
      });
      range.addEventListener("change", () => {
        const val = key === "card_scale" ? manualCardScale() : +range.value;
        if (key === "volume") setVolume(cfg.volume, true, true);
        set({ [key]: val });
        range.blur();
      });
      range.addEventListener("pointerup", () => range.blur());
    }
    const tt = panel.querySelector("input[data-key=true_transparency]");
    if (tt) {
      tt.addEventListener("change", () => {
        cfg.true_transparency = tt.checked;
        style(cfg.strength);
        set({ true_transparency: cfg.true_transparency });
        tt.blur();
      });
    }
    const fs = panel.querySelector("input[data-key=fill_screen]");
    if (fs) {
      fs.addEventListener("change", () => {
        cfg.fill_screen = fs.checked;
        root.classList.toggle("bd-fill", cfg.fill_screen);
        layoutSlots();
        set({ fill_screen: cfg.fill_screen });
        fs.blur();
      });
    }
    const rc = panel.querySelector("input[data-key=resize_cards]");
    if (rc) {
      rc.addEventListener("change", () => {
        cfg.resize_cards = rc.checked;
        updateCardScale();
        set({ resize_cards: cfg.resize_cards });
        rc.blur();
      });
    }
    const sbs = panel.querySelector("input[data-key=side_by_side]");
    if (sbs) {
      sbs.addEventListener("change", () => {
        const side = sbs.checked;
        cfg.side_by_side = side;
        if (side && selectedUrls.size > 3) {
          const kept = Array.from(selectedUrls).slice(0, 3);
          selectedUrls.clear();
          kept.forEach((u) => selectedUrls.add(u));
        }
        const docked = videoDocked();
        root.classList.toggle("bd-side", docked);
        root.classList.toggle("bd-side-left", !!(docked && cfg.side_position === "left"));
        readPlate();
        layoutSlots();
        updateCardScale();
        update();
        set({ side_by_side: side });
        sbs.blur();
      });
    }
    const as = panel.querySelector("input[data-key=auto_scale]");
    if (as) {
      as.addEventListener("change", () => {
        cfg.auto_scale = as.checked;
        syncCardScaleUI();
        updateCardScale();
        set({ auto_scale: cfg.auto_scale });
        as.blur();
      });
    }
    const form = panel.querySelector(".bd-link");
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      if (input.value.trim()) set({ url: input.value.trim() });
      input.value = "";
      input.blur();
    });
    input.addEventListener("keydown", (e) => { if (e.key === "Escape") input.blur(); });
    if (cfg.panel) send("backdrop:clip");
  }

  // A small menu for a saved or Recent link (right-click): queue it, or open it in Browse.
  let menu = null, menuItem = null;
  function openMenu(item, x, y) {
    closeMenu();
    menuItem = { url: item.dataset.url, title: (item.title || "").split("\n")[0] };
    menu = document.createElement("div");
    menu.className = "bd-menu";
    const opts = [["next", "Play next"], ["queue", "Add to queue"]];
    if (cfg.queue_n > 0) opts.push(["clear", `Clear queue (${cfg.queue_n})`]);
    opts.push(["browse", "Open in Browse"]);
    for (const [k, label] of opts) {
      const b = document.createElement("button");
      b.type = "button";
      b.dataset.act = "menu-pick";
      b.dataset.pick = k;
      b.textContent = label;
      menu.appendChild(b);
    }
    panel.appendChild(menu);
    const r = panel.getBoundingClientRect();
    menu.style.left = Math.max(4, Math.min(x - r.left, r.width - menu.offsetWidth - 4)) + "px";
    menu.style.top = Math.max(4, Math.min(y - r.top, r.height - menu.offsetHeight - 4)) + "px";
  }
  function openSpotifyMenu(x, y) {
    closeMenu();
    menuItem = { spotify: true };
    menu = document.createElement("div");
    menu.className = "bd-menu";
    const qAuthLbl = (cfg && cfg.queue_view && cfg.queue_view.spotify_api_connected) ? "Spotify Live Queue…" : "Connect Live Queue…";
    for (const [k, label] of [["spotify-open", "Open Spotify"], ["spotify-queue-auth", qAuthLbl], ["spotify-disconnect", "Disconnect Spotify"]]) {
      const b = document.createElement("button");
      b.type = "button";
      b.dataset.act = "menu-pick";
      b.dataset.pick = k;
      b.textContent = label;
      menu.appendChild(b);
    }
    panel.appendChild(menu);
    const r = panel.getBoundingClientRect();
    menu.style.left = Math.max(4, Math.min(x - r.left, r.width - menu.offsetWidth - 4)) + "px";
    menu.style.top = Math.max(4, Math.min(y - r.top, r.height - menu.offsetHeight - 4)) + "px";
  }
  function closeMenu() {
    if (menu) menu.remove();
    menu = null;
  }
  function menuPick(k) {
    const it = menuItem;
    closeMenu();
    if (!it) return;
    if (k === "spotify-open") return send("backdrop:spotify_btn");
    if (k === "spotify-queue-auth") return send("backdrop:spotify_queue_auth");
    if (k === "spotify-disconnect") return send("backdrop:spotify_disconnect");
    if (k === "browse") return send("backdrop:browse_url:" + it.url);
    if (k === "clear") return set({ queue_clear: true });
    set({ queue_add: { url: it.url, title: it.title === it.url ? "" : it.title, front: k === "next" } });
  }

  // "Up next: <title> · ⤨ · Skip ›" under Now Playing (the first video): the queue first, then the playlist, then
  // YouTube's own next video (Settings → When a video ends). Shuffle shows only while a playlist plays.
  function renderUpNext() {
    const box = panel.querySelector(".bd-upnext");
    if (!box) return;
    const info = cfg.on && slots.length && !replacing ? cfg.up_next : null;
    box.hidden = !info;
    box.textContent = "";
    if (!info) return;
    const lbl = document.createElement("span");
    lbl.className = "bd-upnext-lbl";
    const t = info.title || "";
    lbl.textContent = (info.repeat ? "Repeats this one" : "Up next: " + (t || "…")) + (info.queued > 1 ? `  (+${info.queued - 1} queued)` : "");
    lbl.title = info.repeat ? "The repeat button in the mini player turns this off" : "Up next: " + (t || "looking it up…");
    box.appendChild(lbl);
    if (info.signed_out) {
      // Quiet: a faint word, no pop-up. YouTube picks a different Up next for you when you're signed in.
      const so = document.createElement("button");
      so.type = "button";
      so.className = "bd-upnext-signin";
      so.dataset.act = "yt-signin";
      so.textContent = "(signed out)";
      so.title = "This is YouTube's pick for everyone. Click to sign in to YouTube once, so its suggestions are picked for you.";
      box.appendChild(so);
    }
    if (info.shuffle === true || info.shuffle === false) {
      const sh = document.createElement("button");
      sh.type = "button";
      sh.className = "bd-slot-btn bd-shuffle" + (info.shuffle ? " bd-active" : "");
      sh.dataset.act = "shuffle";
      sh.textContent = "⤨";
      sh.title = info.shuffle ? "Shuffle is on (a new order each time). Click for the playlist's order" : "Shuffle this playlist";
      sh.setAttribute("aria-label", sh.title);
      sh.setAttribute("aria-pressed", info.shuffle ? "true" : "false");
      box.appendChild(sh);
    }
    const sk = document.createElement("button");
    sk.type = "button";
    sk.className = "bd-slot-btn bd-skip-next";
    sk.dataset.act = "skip-next";
    sk.textContent = "Skip ›";
    sk.title = "Play what's up next now";
    box.appendChild(sk);
  }

  // A video reached its end: Repeat plays it again here; anything else is Python's choice (queue, playlist, Up next).
  function endOf(s) {
    if (!s || !cfg) return;
    if (cfg.repeat === "one" && slots[0] === s) return repeat(s.url);  // repeat one / loop: plays again here
    send("backdrop:ended:" + s.url);
  }
  function repeat(url) {
    const s = slots.find((x) => x.url === url);
    if (!s || !s.media) return;
    if (s.kind === "youtube") {
      ytSend(s, { event: "command", func: "seekTo", args: [0, true] });
      ytSend(s, { event: "command", func: "playVideo", args: [] });
    } else if (s.kind === "spotify") {
      if (s.spApp) seekSlotTo(s, 0);
      else if (s.audio) {
        if (s.aconv) seekSlotTo(s, 0);
        else { s.audio.currentTime = 0; s.audio.play().catch(() => {}); }
      }
    } else if (s.live && s.vod) restartAt(s, 0);
    else if (s.kind === "video" && !s.live) {
      s.media.currentTime = 0;
      s.media.play().catch(() => {});
    }
  }

  // Watchdog: a video whose clock stops while it should be playing gets fixed without a click.
  // YouTube's own player -> played directly; direct YouTube -> fresh files; a converted stream -> reconnect
  // (a new converter; Twitch ad breaks freeze the old one), then a fresh lookup if that keeps failing.
  const STALL_MS = 8000;
  function watch() {
    if (!cfg || !cfg.on) return;
    const now = Date.now();
    for (const s of slots) {
      if (s.follow) s.follow();
      let t = 0, playing = false;
      if (cfg.paused || s.held || s.priming || zoomPaused.has(s.url) || s.kind === "page" || s.spApp || !s.media) {
        s.stuckSince = 0;
        continue;
      }
      if (s.kind === "spotify") {
        if (!s.audio || !s.audio.getAttribute("src")) { s.stuckSince = 0; continue; }
        t = s.time || 0;
        playing = !s.audio.paused && !s.audio.ended;
        if (!s.started) {
          if (s.audio.readyState >= 2 && t > 0) s.started = true;
          else continue;
        }
      } else if (s.kind === "video") {
        const m = s.media;
        if (!m.getAttribute("src")) { s.stuckSince = 0; continue; }
        t = m.currentTime;
        playing = !m.paused && !m.ended;
        if (!s.started) {
          if (m.readyState >= 3 && t > 0) s.started = true;
          else if (s.yt && s.mountedAt && now - s.mountedAt > 20000) { s.mountedAt = 0; recover(s); continue; }  // never started
          else continue;  // still starting (a converter needs a few seconds)
        }
      } else if (s.kind === "youtube") {
        if (!/^https:/.test(s.src || "")) continue;  // waiting for a lookup
        t = s.time || 0;
        playing = s.ytState === 1 || s.ytState === 3 || (s.started && s.ytState === -1);
        if (!s.started) {
          if (s.ytState === 1) s.started = true;
          else continue;
        }
      }
      if (!playing || s.lastT === undefined || Math.abs(t - s.lastT) > 0.05) {
        s.lastT = t;
        s.stuckSince = 0;
        continue;
      }
      if (!s.stuckSince) { s.stuckSince = now; continue; }
      if (now - s.stuckSince < STALL_MS || now - (s.renewing || 0) < 15000) continue;  // (new links are on their way)
      s.stuckSince = 0;
      s.started = false;
      s.lastT = undefined;
      recover(s);
    }
  }
  function recover(s) {
    s.recoveries = (s.recoveries || []).filter((at) => Date.now() - at < 120000);
    s.recoveries.push(Date.now());
    if (s.kind === "youtube") return send("backdrop:error:ytstall:" + s.url);
    if (s.kind === "spotify") return send("backdrop:error:spotify:" + s.url);
    if (s.yt) return send("backdrop:error:ytdirect:" + s.url);
    if (s.live) {
      if (s.recoveries.length > 2) return send("backdrop:error:stream:" + s.url);  // reconnecting didn't help
      if (s.vod) return restartAt(s, s.time || 0);
      holdFrame(s);
      s.media.src = s.baseSrc + "?r=" + Date.now();  // the local server starts a fresh converter
      s.media.play().catch(() => {});
      releaseFrame(s);
      return;
    }
    const at = s.media.currentTime;
    s.media.load();
    s.media.currentTime = at;
    s.media.play().catch(() => {});
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    for (const s of slots) {  // back on screen: the picture catches up with the sound
      if (!s.audio || !s.media || s.audio.paused) continue;
      const at = (s.aOff || 0) + s.audio.currentTime * (s.aconv ? (s.speed || 1) : 1);
      if (Math.abs(at - s.media.currentTime) > 0.3) {
        if (s.aconv) s.aSync = true;
        s.media.currentTime = at;
        s.media.play().catch(() => {});
      }
    }
  });

  function isSavedUrl(url) {
    return (cfg && cfg.favorites || []).some((it) => it.url === url);
  }

  function renderFavorites(activeSet, force) {
    const box = panel.querySelector(".bd-favorites");
    if (!box) return;
    if (!force && box.contains(document.activeElement)) return;
    box.textContent = "";
    const items = (cfg && cfg.favorites) || [];
    if (items.length < 2 && selectMode) {
      selectMode = false;
      selectedUrls.clear();
    }

    const head = document.createElement("div");
    head.className = "bd-sec-head";
    const lbl = document.createElement("span");
    lbl.className = "bd-label";
    lbl.textContent = items.length ? `Favorites (${items.length})` : "Favorites";
    const actions = document.createElement("div");
    actions.className = "bd-sec-actions";
    if (items.length >= 2) {
      const selBtn = document.createElement("button");
      selBtn.type = "button";
      selBtn.className = "bd-sec-btn" + (selectMode ? " bd-active" : "");
      selBtn.dataset.act = "toggle-select";
      selBtn.textContent = selectMode ? "Done" : "Select";
      selBtn.title = `Select up to ${maxSlots()} favorites to play together`;
      actions.appendChild(selBtn);
    }
    head.append(lbl, actions);
    box.appendChild(head);

    if (selectMode) {
      const bar = document.createElement("div");
      bar.className = "bd-select-bar";
      const playSel = document.createElement("button");
      playSel.type = "button";
      playSel.className = "bd-play-sel";
      playSel.dataset.act = "play-selected";
      playSel.disabled = selectedUrls.size === 0;
      playSel.textContent = `Play selected (${selectedUrls.size}/${maxSlots()})`;
      bar.appendChild(playSel);
      if (selectedUrls.size > 0) {
        const clr = document.createElement("button");
        clr.type = "button";
        clr.className = "bd-sec-btn";
        clr.dataset.act = "clear-selected";
        clr.textContent = "Clear";
        bar.appendChild(clr);
      }
      box.appendChild(bar);
    }

    if (!items.length) {
      const emptyHint = document.createElement("div");
      emptyHint.className = "bd-folder-empty";
      emptyHint.textContent = "Click ★ on any playing or recent video to favorite it.";
      box.appendChild(emptyHint);
      return;
    }

    const body = document.createElement("div");
    body.className = "bd-fav-body";
    for (const it of items) {
      if (selectMode) {
        const picked = selectedUrls.has(it.url);
        const row = document.createElement("button");
        row.type = "button";
        row.className = "bd-item bd-selectable" + (picked ? " bd-selected" : "");
        row.dataset.act = "toggle-select-item";
        row.dataset.saveUrl = it.url;
        row.disabled = !picked && selectedUrls.size >= maxSlots();
        row.title = it.title || it.url;
        row.textContent = (picked ? "☑ " : "☐ ") + (it.title || shortLink(it.url));
        body.appendChild(row);
      } else {
        const row = document.createElement("div");
        row.className = "bd-recent-row";
        const b = document.createElement("button");
        b.type = "button";
        b.className = "bd-item";
        b.dataset.url = it.url;
        b.textContent = it.title || shortLink(it.url);
        b.title = (it.title || it.url) + "\nClick to play · Right-click to queue or open in Browse";
        const fdot = liveDot(it.url);
        if (fdot) b.prepend(fdot);
        row.appendChild(b);
        addOrSwapButton(row, it.url, it.title);
        if (renaming && renaming === it.url) {
          const inp = document.createElement("input");
          inp.type = "text";
          inp.className = "bd-rename-input";
          inp.value = it.title || "";
          inp.placeholder = shortLink(it.url);
          inp.maxLength = 120;
          inp.setAttribute("aria-label", "New name");
          inp.addEventListener("keydown", (e) => {
            e.stopPropagation();
            if (e.key === "Escape") { renaming = null; update(true); }
            if (e.key === "Enter") {
              const title = inp.value.trim();
              if (title) {
                it.title = title;
                set({ rename_favorite: { url: it.url, title } });
              }
              renaming = null;
              update(true);
            }
          });
          inp.addEventListener("blur", () => { if (renaming) { renaming = null; setTimeout(() => update(true), 0); } });
          b.replaceWith(inp);
          setTimeout(() => { inp.focus(); inp.select(); }, 0);
        } else {
          const ren = document.createElement("button");
          ren.type = "button";
          ren.className = "bd-recent-del";
          ren.dataset.act = "rename-fav";
          ren.dataset.saveUrl = it.url;
          ren.title = "Rename";
          ren.setAttribute("aria-label", "Rename");
          ren.textContent = "✎";
          row.appendChild(ren);
        }
        const del = document.createElement("button");
        del.type = "button";
        del.className = "bd-recent-del";
        del.dataset.act = "remove-fav";
        del.dataset.saveUrl = it.url;
        del.title = "Remove from Favorites";
        del.textContent = "×";
        row.appendChild(del);
        body.appendChild(row);
      }
    }
    box.appendChild(body);
  }

  function button(act, icon, shortText, label, disabled) {
    const b = panel.querySelector(`[data-act=${act}]`);
    b.innerHTML = `${svg(icon)}<span class="bd-act-lbl">${shortText}</span>`;
    b.title = label;
    b.setAttribute("aria-label", label);
    b.disabled = !!disabled;
  }

  // Pause/Play look for one video's button: paused (on its own or with everything) shows Play.
  function holdLook(b, s, base) {
    const stopped = isStopped(s);
    const tip = stopped ? (slots.length > 1 ? "Play this video" : "Play")
      : (slots.length > 1 ? "Pause just this video (the others keep playing)" : "Pause");
    b.className = base + (stopped ? " bd-held" : "");
    b.title = tip;
    b.setAttribute("aria-label", tip);
    b.innerHTML = svg(stopped ? "play" : "pause");
  }

  // The break bar's Pause/Play (every video at once: "Pause all" with 2+) and each break tile's own (just that one).
  function syncPause() {
    if (breakPill && cfg) {
      const b = breakPill.querySelector("[data-act=pause-all]");
      const p = !!cfg.paused, all = slots.length > 1 && !zoomed ? " all" : "";
      b.innerHTML = svg(p ? "play" : "pause") + `<span>${p ? "Play" : "Pause"}${all}</span>`;
      b.title = p ? `Play${all}` : (all ? "Pause all videos (each video's own button pauses just that one)" : "Pause");
      b.setAttribute("aria-label", b.title);
      const back = breakPill.querySelector("[data-act=show-all]");
      back.hidden = !zoomed;
      back.title = "Show all streams again";
    }
    for (const s of slots) {
      const t = s.el && s.el.querySelector(":scope > .bd-tile-hold");
      if (t) holdLook(t, s, "bd-tile-hold");
    }
  }

  // Now Playing while the browser player is open (title, pause, close), or the offer for a link that won't
  // play inside Anki.
  function renderPlayerRow() {
    const card = panel && panel.querySelector(".bd-slots-card");
    if (!card) return;
    let row = card.querySelector(".bd-player-row");
    const p = (cfg && cfg.player) || {};
    const want = p.mode === "behind" ? "open-behind" : p.offer ? "offer" : "";
    const slotsBox = card.querySelector(".bd-slots");
    if (slotsBox) slotsBox.hidden = p.mode === "behind";
    if (!want) { if (row) row.remove(); return; }
    if (!row || row.dataset.kind !== want) {
      if (row) row.remove();
      row = document.createElement("div");
      row.className = "bd-player-row";
      row.dataset.kind = want;
      if (p.mode === "behind") {
        row.innerHTML = `<span class="bd-player-title"></span>
          <button type="button" class="bd-icon" data-pl="pause"></button>
          <button type="button" class="bd-icon" data-pl="close" title="Close Behind Anki" aria-label="Close Behind Anki">${svg("x")}</button>`;
      } else {
        row.innerHTML = `<span class="bd-player-note">This won't play inside Anki.</span>
          <button type="button" class="bd-primary-btn" data-pl="behind">Play behind Anki</button>`;
      }
      row.addEventListener("click", (e) => {
        const b = e.target.closest("[data-pl]");
        if (!b) return;
        if (b.dataset.pl === "behind") sendPlayer({ act: "behind", url: (cfg.player && cfg.player.offer) || "" });
        else sendPlayer({ act: b.dataset.pl });
      });
      card.insertBefore(row, slotsBox);
    }
    if (p.mode === "behind") {
      const pb = row.querySelector("[data-pl=pause]");
      pb.innerHTML = svg(p.paused ? "play" : "pause");
      pb.title = p.paused ? "Play" : "Pause";
      pb.setAttribute("aria-label", pb.title);
      playerInfo(p);
    }
  }

  function update(force = false) {
    if (!panel) return;
    syncPause();
    if (cfg && cfg.panel) setTimeout(() => askLive(false), 0);  // after the lists below are drawn
    panel.classList.toggle("bd-dark", night());
    if (!dockTabs || dockTabs.panel !== panel) dockTabs = Object.assign(makeDock(panel.querySelector(".bd-dock")), { panel });
    setTimeout(() => dockTabs.place(), 0);  // once the classes below decide whether the tabs show
    const isBrowser = paneOpen();
    const sc = (cfg && cfg.pane && cfg.pane.shortcut) || "";
    const brTip = (isBrowser ? "Hide Side Browser" : "Open Side Browser") + (sc ? ` (${sc})` : "");
    for (const bBtn of panel.querySelectorAll("[data-act=toggle-browser]")) {
      bBtn.classList.toggle("bd-active", isBrowser);
      bBtn.setAttribute("aria-pressed", isBrowser ? "true" : "false");
      bBtn.title = brTip;
      bBtn.setAttribute("aria-label", brTip);
    }
    const nowEl = panel.querySelector(".bd-now");
    if (!cfg.on) {
      nowEl.textContent = pmode() === "behind" ? "Behind Anki" : "Off";
    } else if (slots.length > 1) {
      nowEl.textContent = (cfg.paused ? "Paused · " : "") + slots.length + " playing";
    } else {
      const s0 = slots[0];
      nowEl.textContent = cfg.paused ? "Paused" : (s0 && s0.live ? "Live" : "Playing");
    }
    nowEl.classList.toggle("bd-live", !!(cfg.on && !cfg.paused));
    button("pause", cfg.paused ? "play" : "pause", cfg.paused ? "Play" : "Pause", cfg.paused ? "Play" : "Pause", !cfg.on);
    button("reset", "reset", "Reset", "Reset: reload every video where it is (if something looks stuck)", !cfg.on);
    button("picture", cfg.picture === false ? "eyeOff" : "eye", cfg.picture === false ? "Show" : "Hide", cfg.picture === false ? "Show picture" : "Hide picture (keep sound)", !cfg.on);
    const onBreak = !!(cfg.break_info && cfg.break_info.active);
    button("break", "coffee", "Break", onBreak ? "Exit break zone" : "Break zone (pauses timers, watch clearly)", !onBreak && !cfg.on && !cfg.url);
    panel.querySelector(".bd-buttons [data-act=break]").classList.toggle("bd-active", onBreak);
    button("power", "power", cfg.on ? "Off" : "On", cfg.on ? "Turn off" : "Turn on", !cfg.on && !cfg.url);
    panel.querySelector(".bd-buttons [data-act=power]").classList.toggle("bd-active", !!cfg.on);

    const tab = activeTab || (shown() ? "controls" : "library");
    for (const tb of panel.querySelectorAll(".bd-nav-btn")) {
      const isAct = tb.dataset.tab === tab;
      tb.classList.toggle("bd-active", isAct);
      tb.setAttribute("aria-selected", isAct ? "true" : "false");
    }
    for (const pane of panel.querySelectorAll(".bd-pane")) {
      pane.hidden = pane.dataset.pane !== tab;
    }

    const cap = maxSlots();
    const addBtn = panel.querySelector("[data-act=add]");
    if (addBtn) {
      addBtn.hidden = !(cfg.on && slots.length >= 1 && slots.length < cap);
      addBtn.title = `Add alongside current video (up to ${cap})`;
    }
    for (const range of panel.querySelectorAll("input[type=range]")) {
      const key = range.dataset.key;
      if (!key || key === "seek" || key === "card_scale") continue;
      if (document.activeElement !== range && typeof cfg[key] === "number") range.value = cfg[key];
      for (const valEl of panel.querySelectorAll(`[data-val="${key}"]`)) if (typeof cfg[key] === "number") valEl.textContent = cfg[key] + "%";
    }
    const tt = panel.querySelector("input[data-key=true_transparency]");
    if (tt) tt.checked = !!cfg.true_transparency;
    for (const el of panel.querySelectorAll(".bd-behind-only")) el.hidden = pmode() !== "behind";
    const rc = panel.querySelector("input[data-key=resize_cards]");
    if (rc) rc.checked = !!cfg.resize_cards;
    const fs = panel.querySelector("input[data-key=fill_screen]");
    if (fs) fs.checked = cfg.fill_screen !== false;
    const as = panel.querySelector("input[data-key=auto_scale]");
    if (as) as.checked = cfg.auto_scale !== false;
    syncCardScaleUI();
    syncAdv();
    updateSeek();
    const sbs = panel.querySelector("input[data-key=side_by_side]");
    if (sbs) sbs.checked = !!(cfg && cfg.side_by_side);
    const isSide = !!(cfg && cfg.side_by_side);
    const sidePos = cfg && cfg.side_position === "left" ? "left" : "right";
    for (const el of panel.querySelectorAll(".bd-backdrop-only")) el.hidden = isSide && !paneOpen();
    for (const el of panel.querySelectorAll(".bd-side-only")) el.hidden = !isSide;
    const q = cfg.quality || "auto";
    const f = cfg.fps || "auto";
    for (const pill of panel.querySelectorAll(".bd-pill, .bd-mode-pill")) {
      const active = pill.dataset.sidePos
        ? pill.dataset.sidePos === sidePos
        : (pill.dataset.fps ? pill.dataset.fps === f : pill.dataset.quality === q);
      pill.classList.toggle("bd-active", active);
      pill.setAttribute("aria-pressed", active ? "true" : "false");
    }
    updateHint();
    const slotsTitle = panel.querySelector(".bd-slots-title");
    if (slotsTitle) slotsTitle.textContent = cfg.on && slots.length ? `Now Playing (${slots.length}/${cap})` : "Now Playing";
    const slotsAddBtn = panel.querySelector(".bd-slots-card [data-act=browse]");
    if (slotsAddBtn) slotsAddBtn.hidden = !(cfg.on && slots.length < cap);
    const showSp = cfg.show_spotify_button !== false;
    const spConn = !!cfg.spotify_connected;
    const emptyPlay = panel.querySelector(".bd-empty-play");
    const nothing = !((cfg.on && slots.length >= 1) || pmode() || (cfg.player && cfg.player.offer));
    for (const spBtn of panel.querySelectorAll(".bd-spotify-btn")) {
      // With nothing playing the empty box has its own Spotify button: one is enough.
      spBtn.hidden = !showSp || (nothing && !!spBtn.closest(".bd-head-actions"));
      spBtn.classList.toggle("bd-connected", spConn);
      spBtn.title = spConn ? "Open Spotify (right-click to disconnect)" : "Connect Spotify";
      spBtn.setAttribute("aria-label", spConn ? "Open Spotify" : "Connect Spotify");
    }
    if (emptyPlay) emptyPlay.hidden = !nothing;
    renderPlayerRow();
    const slotsBox = panel.querySelector(".bd-slots");
    if (force || !slots.some((s) => s.seeking)) {
      slotsBox.textContent = "";
      if (replacing && !(cfg.on && slots.length >= cap)) replacing = null;  // a spot opened up meanwhile
      if (replacing) {
        const ask = document.createElement("div");
        ask.className = "bd-replace-ask";
        const txt = document.createElement("span");
        txt.textContent = "Replace which stream with “" + (replacing.title || shortLink(replacing.url)) + "”?";
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "bd-slot-btn";
        cancel.dataset.act = "replace-cancel";
        cancel.textContent = "Cancel";
        ask.append(txt, cancel);
        slotsBox.appendChild(ask);
      }
      if (cfg.on && slots.length >= 1) {
        for (const s of slots) {
          const seekable = canSlotSeek(s);
          if (!seekable) seekOpenSlots.delete(s.url);
          const isSeekOpen = seekable && seekOpenSlots.has(s.url);
          const row = document.createElement("div");
          row.className = "bd-slot-row" + (isSeekOpen ? " bd-seek-open" : "");
          row.dataset.slotUrl = s.url;
          const top = document.createElement("div");
          top.className = "bd-slot-top";
          let name;
          if (seekable) {
            name = document.createElement("button");
            name.type = "button";
            name.className = "bd-slot-name bd-seekable";
            name.dataset.act = "toggle-slot-seek";
            name.dataset.slotUrl = s.url;
            name.title = isSeekOpen
              ? "Click to close time controls"
              : ((s.title || s.url) + (s.album ? ` — Video ${s.album.index + 1} of ${s.album.count}. Click to pick a video, skip or jump` : " — Click for timestamp & skip controls"));
            const txt = document.createElement("span");
            txt.className = "bd-slot-title-txt";
            txt.textContent = s.title || shortLink(s.url);
            name.appendChild(txt);
            if (!isSeekOpen) {
              const chip = document.createElement("span");
              chip.className = "bd-slot-chip";
              chip.textContent = (s.duration > 0 || s.time > 0) ? fmtTime(s.time) : "⏱";
              name.appendChild(chip);
            }
          } else {
            name = document.createElement("span");
            name.className = "bd-slot-name";
            name.textContent = s.title || shortLink(s.url);
            name.title = s.title || s.url;
            if (s.spwait) {
              const chip = document.createElement("span");
              chip.className = "bd-slot-chip";
              chip.textContent = "Loading…";
              name.appendChild(chip);
            }
          }
          top.appendChild(name);
          if (replacing) {
            // Picking which stream to swap out: one clear button per row, nothing else.
            const rb = document.createElement("button");
            rb.type = "button";
            rb.className = "bd-slot-btn bd-replace-btn";
            rb.dataset.act = "replace-slot";
            rb.dataset.slotUrl = s.url;
            rb.textContent = "Replace";
            rb.title = "Replace " + (s.title || shortLink(s.url));
            top.appendChild(rb);
            row.appendChild(top);
            slotsBox.appendChild(row);
            continue;
          }
          if (isSeekOpen) {
            const closeBtn = document.createElement("button");
            closeBtn.type = "button";
            closeBtn.className = "bd-slot-btn bd-seek-close";
            closeBtn.dataset.act = "toggle-slot-seek";
            closeBtn.dataset.slotUrl = s.url;
            closeBtn.title = "Close time controls";
            closeBtn.setAttribute("aria-label", "Close time controls");
            closeBtn.textContent = "↩";
            top.appendChild(closeBtn);
            row.appendChild(top);
            const seekBar = document.createElement("div");
            seekBar.className = "bd-slot-seek bd-seek";
            const seekHead = document.createElement("div");
            seekHead.className = "bd-seek-head";
            const posLbl = document.createElement("span");
            posLbl.textContent = "Position";
            const timeLbl = document.createElement("span");
            timeLbl.className = "bd-slot-time bd-seek-time";
            timeLbl.textContent = s.duration > 0 ? `${fmtTime(s.time)} / ${fmtTime(s.duration)}` : fmtTime(s.time);
            seekHead.append(posLbl, timeLbl);
            const seekCtrl = document.createElement("div");
            seekCtrl.className = "bd-seek-ctrl";
            const backBtn = document.createElement("button");
            backBtn.type = "button";
            backBtn.className = "bd-slot-btn bd-skip-btn";
            backBtn.dataset.act = "skip-slot";
            backBtn.dataset.slotUrl = s.url;
            backBtn.dataset.delta = "-10";
            backBtn.title = "Skip back 10 seconds";
            backBtn.textContent = "-10s";
            const fwdBtn = document.createElement("button");
            fwdBtn.type = "button";
            fwdBtn.className = "bd-slot-btn bd-skip-btn";
            fwdBtn.dataset.act = "skip-slot";
            fwdBtn.dataset.slotUrl = s.url;
            fwdBtn.dataset.delta = "10";
            fwdBtn.title = "Skip forward 10 seconds";
            fwdBtn.textContent = "+10s";
            seekCtrl.appendChild(backBtn);
            // Length unknown (some converted videos): only the ±10 s buttons, no slider that would map to the wrong time.
            if (s.duration > 0) {
              const range = document.createElement("input");
              range.type = "range";
              range.className = "bd-slot-range";
              const max = Math.max(1, Math.floor(s.duration || 100));
              range.min = "0";
              range.max = String(max);
              range.value = String(Math.min(Math.floor(s.time || 0), max));
              range.dataset.slotUrl = s.url;
              range.setAttribute("aria-label", "Video position");
              range.addEventListener("input", () => {
                s.seeking = true;
                timeLbl.textContent = s.duration > 0 ? `${fmtTime(+range.value)} / ${fmtTime(s.duration)}` : fmtTime(+range.value);
              });
              range.addEventListener("change", () => {
                s.seeking = false;
                seekSlotTo(s, +range.value);
                range.blur();
              });
              range.addEventListener("pointerup", () => range.blur());
              seekCtrl.appendChild(range);
            }
            seekCtrl.appendChild(fwdBtn);
            seekBar.append(seekHead, seekCtrl);
            if (!s.spApp) {
              const speedRow = document.createElement("div");
              speedRow.className = "bd-speed-row";
              const speedLbl = document.createElement("span");
              speedLbl.className = "bd-speed-lbl";
              speedLbl.textContent = "Speed";
              speedRow.appendChild(speedLbl);
              const curSpd = slotSpeed(s.url);
              for (const sp of SPEEDS) {
                const sb = document.createElement("button");
                sb.type = "button";
                sb.className = "bd-speed-pill" + (Math.abs(curSpd - sp) < 0.01 ? " bd-active" : "");
                sb.dataset.act = "speed-slot";
                sb.dataset.slotUrl = s.url;
                sb.dataset.speed = String(sp);
                sb.textContent = sp + "×";
                sb.setAttribute("aria-pressed", Math.abs(curSpd - sp) < 0.01 ? "true" : "false");
                speedRow.appendChild(sb);
              }
              seekBar.appendChild(speedRow);
            }
            if (s.album) {
              const pick = document.createElement("div");
              pick.className = "bd-album";
              const isSp = s.kind === "spotify";
              const mk = (delta, text, tip) => {
                const b = document.createElement("button");
                b.type = "button";
                b.className = "bd-slot-btn bd-skip-btn bd-album-btn";
                b.dataset.act = "album-slot";
                b.dataset.slotUrl = s.url;
                b.dataset.delta = String(delta);
                b.title = tip;
                b.setAttribute("aria-label", tip);
                b.textContent = text;
                return b;
              };
              const lbl = document.createElement("span");
              lbl.className = "bd-album-lbl";
              lbl.textContent = s.albumBusy
                ? "Loading…"
                : (s.album.app ? "Spotify" : `${isSp ? "Track" : "Video"} ${s.album.index + 1} of ${s.album.count}`);
              pick.append(mk(-1, "‹", isSp ? "Previous track" : "Previous video"), lbl, mk(1, "›", isSp ? "Next track" : "Next video"));
              seekBar.appendChild(pick);
            }
            row.appendChild(seekBar);
          } else {
            const rmBtn = document.createElement("button");
            rmBtn.type = "button";
            rmBtn.className = "bd-slot-btn";
            rmBtn.dataset.act = "remove-slot";
            rmBtn.dataset.slotUrl = s.url;
            rmBtn.title = "Remove stream";
            rmBtn.textContent = "×";
            // Pause/Play this video (with 2+, the others keep playing).
            const holdBtn = document.createElement("button");
            holdBtn.type = "button";
            holdBtn.dataset.act = "hold-slot";
            holdBtn.dataset.slotUrl = s.url;
            holdLook(holdBtn, s, "bd-slot-btn bd-slot-ico");
            if (s.spApp) {
              top.append(holdBtn, rmBtn);
            } else {
              const openBtn = document.createElement("button");
              openBtn.type = "button";
              openBtn.className = "bd-slot-btn bd-slot-open";
              openBtn.dataset.act = "browse-url";
              openBtn.dataset.browseUrl = s.url;
              openBtn.title = "Open page in Browse";
              openBtn.setAttribute("aria-label", "Open page in Browse");
              openBtn.textContent = "↗";
              const starBtn = document.createElement("button");
              starBtn.type = "button";
              starBtn.className = "bd-slot-btn bd-star" + (isSavedUrl(s.url) ? " bd-saved" : "");
              starBtn.dataset.act = "toggle-fav";
              starBtn.dataset.saveUrl = s.url;
              starBtn.dataset.saveTitle = s.title || "";
              starBtn.title = isSavedUrl(s.url) ? "Remove from Favorites" : "Add to Favorites";
              starBtn.textContent = "★";
              top.append(openBtn, starBtn, holdBtn, rmBtn);
            }
            row.appendChild(top);
          }
          // Every playing stream (live or VOD, 1 or multiple) gets inline Mute + Volume right on its row.
          const volRow = document.createElement("div");
          volRow.className = "bd-slot-vol-row";
          const muted = isMuted(s.url);
          const muteBtn = document.createElement("button");
          muteBtn.type = "button";
          muteBtn.className = "bd-slot-btn bd-slot-ico" + (muted ? " bd-muted" : "");
          muteBtn.dataset.act = "mute-slot";
          muteBtn.dataset.slotUrl = s.url;
          muteBtn.title = muted ? "Unmute stream" : "Mute stream";
          muteBtn.setAttribute("aria-label", muted ? "Unmute stream" : "Mute stream");
          muteBtn.innerHTML = svg(muted ? "volOff" : "volOn");
          const curVol = slots.length === 1 ? cfg.volume : slotLevel(s.url);
          const vol = document.createElement("input");
          vol.type = "range";
          vol.min = "0";
          vol.max = "100";
          vol.className = "bd-slot-vol";
          vol.value = String(curVol);
          vol.dataset.slotUrl = s.url;
          const label = "Volume for " + (s.title || shortLink(s.url));
          vol.title = label;
          vol.setAttribute("aria-label", label);
          const volVal = document.createElement("span");
          volVal.className = "bd-slot-vol-val";
          volVal.textContent = muted ? "Muted" : curVol + "%";
          let unmutedByDrag = false;
          vol.addEventListener("input", () => {
            const v = +vol.value;
            if (v > 0 && isMuted(s.url)) {
              cfg.muted = (cfg.muted || []).filter((u) => u !== s.url);
              unmutedByDrag = true;
              muteBtn.classList.remove("bd-muted");
              muteBtn.title = "Mute stream";
              muteBtn.setAttribute("aria-label", "Mute stream");
              muteBtn.innerHTML = svg("volOn");
            }
            if (slots.length === 1) {
              cfg.volume = v;
              setVolume(v, true, false);
              const mainVol = panel.querySelector('input[data-key="volume"]');
              if (mainVol) mainVol.value = String(v);
              const mainLbl = panel.querySelector('[data-val="volume"]');
              if (mainLbl) mainLbl.textContent = v + "%";
            } else {
              cfg.volumes = Object.assign({}, cfg.volumes || {}, { [s.url]: v });
              applySlotVolume(s, true, false);
            }
            volVal.textContent = isMuted(s.url) ? "Muted" : v + "%";
          });
          vol.addEventListener("change", () => {
            const v = +vol.value;
            if (slots.length === 1) setVolume(v, true, true);
            else applySlotVolume(s, true, true);
            const payload = slots.length === 1 ? { volume: v } : { volumes: { [s.url]: v } };
            if (unmutedByDrag) {
              payload.muted = cfg.muted;
              unmutedByDrag = false;
            }
            set(payload);
            vol.blur();
          });
          vol.addEventListener("pointerup", () => vol.blur());
          volRow.append(muteBtn, vol, volVal);
          row.appendChild(volRow);
          slotsBox.appendChild(row);
        }
      }
    }
    renderUpNext();
    updateSeek();
    const activeSet = new Set(slots.map((s) => s.url));
    renderFavorites(activeSet, force);
    const recent = panel.querySelector(".bd-recent");
    recent.textContent = "";
    const others = (cfg.recent || []).filter((r) => !activeSet.has(r.url)).slice(0, 5);
    recent.hidden = others.length === 0;
    if (others.length) {
      const head = document.createElement("div");
      head.className = "bd-card-head";
      const lbl = document.createElement("span");
      lbl.className = "bd-label";
      lbl.textContent = "Recent";
      head.appendChild(lbl);
      recent.appendChild(head);
    }
    for (const r of others) {
      const row = document.createElement("div");
      row.className = "bd-recent-row";
      const b = document.createElement("button");
      b.className = "bd-item";
      b.dataset.url = r.url;
      b.textContent = r.title || shortLink(r.url);  // text, never HTML: titles come from the web
      b.title = (r.title || r.url) + "\nClick to play · Right-click or Shift+click to open in Browse";
      const rdot = liveDot(r.url);
      if (rdot) b.prepend(rdot);
      row.appendChild(b);
      addOrSwapButton(row, r.url, r.title);
      const star = document.createElement("button");
      star.type = "button";
      star.className = "bd-recent-del bd-star" + (isSavedUrl(r.url) ? " bd-saved" : "");
      star.dataset.act = "toggle-fav";
      star.dataset.saveUrl = r.url;
      star.dataset.saveTitle = r.title || "";
      star.title = isSavedUrl(r.url) ? "Remove from Favorites" : "Add to Favorites";
      star.textContent = "★";
      const del = document.createElement("button");
      del.type = "button";
      del.className = "bd-recent-del";
      del.dataset.act = "forget-recent";
      del.dataset.recentUrl = r.url;
      del.title = "Remove from recent";
      del.textContent = "×";
      row.append(star, del);
      recent.appendChild(row);
    }
  }

  const shortLink = (url) => (url || "").replace(/^https?:\/\/(www\.)?/, "");

  // Green/red dot for saved streams that are live/offline now. Python looks them up (cached a few minutes)
  // only while the panel is open; links that aren't streams get no dot.
  function liveDot(url) {
    const st = cfg && cfg.live_status && cfg.live_status[url];
    if (st !== "live" && st !== "offline") return null;
    const d = document.createElement("span");
    d.className = "bd-live-dot " + (st === "live" ? "bd-is-live" : "bd-is-off");
    d.title = st === "live" ? "Live now" : "Offline";
    return d;
  }
  let liveAskedAt = 0;
  function askLive(forceNow) {
    if (!cfg || !cfg.panel || !panel) return;
    if (!forceNow && Date.now() - liveAskedAt < 60000) return;
    liveAskedAt = Date.now();
    const urls = [];
    // Favorites first, then Recent (Python skips cached ones).
    for (const it of cfg.favorites || []) {
      if (it.url && !urls.includes(it.url)) urls.push(it.url);
    }
    for (const b of panel.querySelectorAll(".bd-recent .bd-item")) {
      if (b.dataset.url && !urls.includes(b.dataset.url)) urls.push(b.dataset.url);
    }
    if (urls.length) send("backdrop:livecheck:" + JSON.stringify(urls.slice(0, 120)));
  }
  setInterval(() => askLive(false), 60000);
  function liveStatus(map) {
    if (!cfg || !map || typeof map !== "object") return;
    cfg.live_status = Object.assign({}, cfg.live_status || {}, map);
    update();
  }

  function fmtTime(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const pad = (n) => (n < 10 ? "0" + n : "" + n);
    return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
  }

  function canSlotSeek(s) {
    if (!s) return false;
    // Another website: its own video, reached through the bridge script (see BRIDGE_JS in __init__.py).
    if (s.kind === "page") return !!(s.bridge && !s.bridge.live && s.duration > 0 && Date.now() - s.bridge.at < 6000);
    if (s.kind === "spotify") return s.spApp ? s.duration > 0 : !!s.audio;
    if (s.live) return !!s.vod;
    return !s.isLiveStream && (s.kind === "youtube" || s.kind === "video");
  }

  // A converted normal video can't jump inside its stream, so the converter restarts at the new time.
  // Next (1) or previous (-1) video of an album or YouTube playlist.
  function albumStep(s, step) {
    if (!s || !s.album || s.albumBusy || (step !== 1 && step !== -1)) return;
    if (s.kind === "youtube") {
      ytSend(s, { event: "command", func: step > 0 ? "nextVideo" : "previousVideo", args: [] });
      return;
    }
    if (s.spApp) {
      send("backdrop:album:" + JSON.stringify({ url: s.url, step }));
      return;
    }
    s.albumBusy = true;  // Python looks the new video up, then rebuilds this slot
    const lbl = panel && panel.querySelector(`.bd-slot-row[data-slot-url="${CSS.escape(s.url)}"] .bd-album-lbl`);
    if (lbl) lbl.textContent = "Loading…";
    send("backdrop:album:" + JSON.stringify({ url: s.url, step }));
  }

  function restartAt(s, sec) {
    holdFrame(s);  // keep the old frame until the new one arrives (no blank flash)
    s.offset = Math.max(0, Math.floor(sec));
    s.time = s.offset;
    const still = cfg.paused || s.held;
    s.media.autoplay = !still;
    s.priming = still;  // paused: show the new frame, then stop the converter
    const q = [];
    if (s.offset) q.push("start=" + s.offset);
    if (s.speed && Math.abs(s.speed - 1) > 0.01) q.push("speed=" + s.speed);
    s.media.src = s.baseSrc + (q.length ? "?" + q.join("&") : "");
    if (!still) s.media.play().catch(() => {});
    releaseFrame(s);
  }

  function renderMiniQueue() {
    if (!miniQueuePop) return;
    const hide = !miniQueueOpen || !cfg || !cfg.on || !slots.length || cfg.show_mini_bar === false
      || cfg.panel || root.classList.contains("bd-peek") || (root.classList.contains("bd-break") && root.classList.contains("bd-idle"));
    miniQueuePop.hidden = !!hide;
    if (hide) return;
    miniQueuePop.classList.toggle("bd-dark", night());
    miniQueuePop.classList.toggle("bd-mini-sp", slots[0].kind === "spotify");
    miniDrag.dress();
    miniQueuePop.textContent = "";

    const head = document.createElement("div");
    head.className = "bd-q-head";
    const lbl = document.createElement("span");
    lbl.className = "bd-q-head-lbl";
    lbl.textContent = "Up Next Queue";
    head.appendChild(lbl);
    if (cfg.up_next && (cfg.up_next.shuffle === true || cfg.up_next.shuffle === false)) {
      const sh = document.createElement("button");
      sh.type = "button";
      sh.className = "bd-q-btn bd-shuffle" + (cfg.up_next.shuffle ? " bd-active" : "");
      sh.dataset.act = "shuffle";
      sh.textContent = "⤨";
      sh.title = cfg.up_next.shuffle ? "Shuffle is on" : "Shuffle";
      sh.setAttribute("aria-pressed", cfg.up_next.shuffle ? "true" : "false");
      head.appendChild(sh);
    }
    const cls = document.createElement("button");
    cls.type = "button";
    cls.className = "bd-q-btn";
    cls.dataset.act = "mini-queue";
    cls.textContent = "×";
    cls.title = "Close queue";
    head.appendChild(cls);
    miniQueuePop.appendChild(head);

    const list = document.createElement("div");
    list.className = "bd-q-list";
    const qv = cfg.queue_view || {};
    const items = Array.isArray(qv.items) ? qv.items : [];
    if (!items.length) {
      const emp = document.createElement("div");
      emp.className = "bd-q-empty";
      if (qv.is_spotify_app) {
        const spTxt = document.createElement("span");
        const actRow = document.createElement("div");
        actRow.className = "bd-q-actions";
        const mkOpen = (primary = false) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = primary ? "bd-q-sp-btn" : "bd-sec-btn";
          b.dataset.act = "spotify";
          b.textContent = "Open Spotify";
          return b;
        };
        const mkAuth = (label, primary = false) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = primary ? "bd-q-sp-btn" : "bd-sec-btn";
          b.dataset.act = "spotify-queue-auth";
          b.textContent = label;
          return b;
        };
        const mkRef = (label) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "bd-sec-btn";
          b.dataset.act = "q-refresh";
          b.textContent = label;
          return b;
        };
        if (!qv.spotify_api_connected) {
          spTxt.textContent = "Queue is managed in your Spotify app.";
          actRow.append(mkOpen(true), mkAuth("Sync queue (optional)", false));
        } else if (qv.spotify_api_error === "expired") {
          spTxt.textContent = "Spotify queue session expired — reconnect to resume.";
          actRow.append(mkAuth("Reconnect Queue", true), mkOpen(false));
        } else if (qv.spotify_api_error === "premium") {
          spTxt.textContent = "Spotify Premium is required by Spotify for live queue access.";
          actRow.append(mkOpen(true));
        } else if (qv.spotify_api_error === "rate_limit") {
          spTxt.textContent = "Spotify paused updates briefly — try again in a moment.";
          actRow.append(mkRef("Retry"), mkOpen(false));
        } else {
          spTxt.textContent = "Nothing queued in Spotify right now.";
          actRow.append(mkRef("Refresh"), mkOpen(false));
        }
        emp.append(spTxt, actRow);
      } else if (cfg.up_next && cfg.up_next.title && !cfg.up_next.repeat && cfg.up_next.title !== "Stops after this one") {
        // Nothing queued, but Backdrop knows what plays next (the site's own pick, "Stops after this one", …).
        const nx = document.createElement("button");
        nx.type = "button";
        nx.className = "bd-q-title";
        nx.dataset.act = "q-next";
        nx.textContent = "Next: " + cfg.up_next.title;
        nx.title = "Play it now";
        const hint = document.createElement("span");
        hint.textContent = "Right-click a saved link to queue it before this.";
        emp.append(nx, hint);
      } else {
        emp.textContent = "Queue is empty — right-click a saved link to queue.";
      }
      list.appendChild(emp);
    } else {
      for (const it of items) {
        const row = document.createElement("div");
        row.className = "bd-q-item";
        const src = it.source || "queue";
        row.dataset.qSource = src;
        row.dataset.qIndex = String(it.index ?? 0);
        if (it.uri) row.dataset.qUri = it.uri;
        const titleBtn = document.createElement("button");
        titleBtn.type = "button";
        titleBtn.className = "bd-q-title";
        titleBtn.dataset.act = "q-jump";
        titleBtn.textContent = it.title || it.url || it.uri || "Untitled";
        titleBtn.title = "Play now: " + (it.title || it.url || it.uri || "");
        if (src === "spotify_api") {
          const num = document.createElement("span");
          num.className = "bd-q-num";
          num.textContent = String((it.index ?? 0) + 1);
          row.append(num, titleBtn);
        } else {
          const drag = document.createElement("span");
          drag.className = "bd-q-drag";
          drag.title = "Drag to reorder";
          drag.setAttribute("aria-label", "Drag to reorder");
          drag.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4h12 M2 8h12 M2 12h12"/></svg>';
          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "bd-q-del";
          delBtn.dataset.act = "q-remove";
          delBtn.title = "Remove from queue";
          delBtn.textContent = "×";
          row.append(drag, titleBtn, delBtn);
        }
        list.appendChild(row);
      }
    }
    miniQueuePop.appendChild(list);
    if (qv.is_spotify_app && qv.spotify_api_connected && items.length) {
      const foot = document.createElement("div");
      foot.className = "bd-q-foot";
      const fTxt = document.createElement("span");
      fTxt.textContent = "Synced from Spotify · Click a song to play";
      const refBtn = document.createElement("button");
      refBtn.type = "button";
      refBtn.className = "bd-q-btn";
      refBtn.dataset.act = "q-refresh";
      refBtn.textContent = "↻";
      refBtn.title = "Refresh Spotify queue";
      foot.append(fTxt, refBtn);
      miniQueuePop.appendChild(foot);
    }
  }

  function updateMini() {
    if (!miniBar) return;
    const show = !!(cfg && cfg.on && slots.length >= 1 && cfg.show_mini_bar !== false);
    miniBar.hidden = !show;
    if (!show) {
      miniDrag.gone();
      miniQueueOpen = false;
      renderMiniQueue();
      return;
    }
    const s = slots[0];
    miniBar.classList.toggle("bd-dark", night());
    miniBar.classList.toggle("bd-mini-sp", s.kind === "spotify");
    miniDrag.dress();
    miniBar.classList.toggle("bd-q-open", miniQueueOpen);
    const baseTitle = s.title || shortLink(s.url);
    const titleEl = miniBar.querySelector(".bd-mini-title");
    if (titleEl) titleEl.textContent = baseTitle;
    const pauseBtn = miniBar.querySelector("[data-act=mini-pause]");
    if (pauseBtn) {
      const stopped = isStopped(s);
      pauseBtn.innerHTML = svg(stopped ? "play" : "pause");
      pauseBtn.title = stopped ? "Play" : "Pause";
      pauseBtn.setAttribute("aria-label", stopped ? "Play" : "Pause");
    }
    const qBtn = miniBar.querySelector("[data-act=mini-queue]");
    if (qBtn) {
      const qCount = (cfg.queue_view && Array.isArray(cfg.queue_view.items)) ? cfg.queue_view.items.length : 0;
      qBtn.textContent = miniQueueOpen ? "▾" : (qCount > 0 ? `▲ ${qCount}` : "▲");
      qBtn.classList.toggle("bd-active", miniQueueOpen);
      qBtn.title = miniQueueOpen ? "Hide queue" : "Show queue";
    }
    const seekable = canSlotSeek(s);
    const hasDur = seekable && s.duration > 0;
    const backBtn = miniBar.querySelector("[data-act=mini-back10]");
    const fwdBtn = miniBar.querySelector("[data-act=mini-fwd10]");
    const range = miniBar.querySelector(".bd-mini-range");
    const liveBadge = miniBar.querySelector(".bd-mini-live");
    const liveTxt = miniBar.querySelector(".bd-mini-live-txt");
    if (backBtn) backBtn.hidden = !seekable;
    if (fwdBtn) fwdBtn.hidden = !seekable;
    const seekRow = miniBar.querySelector(".bd-mini-seek");
    if (seekRow) seekRow.hidden = !hasDur;
    if (range) {
      if (hasDur && !seeking && !s.seeking) {
        const max = Math.max(1, Math.floor(s.duration || 100));
        range.max = String(max);
        if (document.activeElement !== range) range.value = String(Math.min(Math.floor(s.time || 0), max));
        const now = miniBar.querySelector(".bd-mini-t-now");
        const dur = miniBar.querySelector(".bd-mini-t-dur");
        if (now) now.textContent = fmtTime(Math.min(s.time || 0, s.duration));
        if (dur) dur.textContent = fmtTime(s.duration);
      }
    }
    // Shuffle (lists only) and repeat: a list cycles off → all → one (Spotify); a single video off → loop → shuffle.
    const shufBtn = miniBar.querySelector("[data-act=mini-shuffle]");
    const up = cfg.up_next || {};
    if (shufBtn) {
      const can = !!cfg.repeat_list && (up.shuffle === true || up.shuffle === false);
      shufBtn.hidden = !can;
      shufBtn.classList.toggle("bd-active", can && up.shuffle === true);
      shufBtn.setAttribute("aria-pressed", up.shuffle ? "true" : "false");
      shufBtn.title = up.shuffle ? "Shuffle is on" : "Shuffle";
    }
    const repBtn = miniBar.querySelector("[data-act=mini-repeat]");
    if (repBtn) {
      const m = cfg.repeat || "off";
      const kind = s.spApp || s.kind === "spotify" ? "song" : "video";
      const tips = cfg.repeat_list
        ? { off: "Repeat: off. Click to repeat all", all: "Repeating all. Click to repeat this " + kind, one: "Repeating this " + kind + ". Click to turn repeat off" }
        : { off: "When it ends: Settings → When a video ends. Click to loop this video", one: "Looping this video. Click to shuffle your saved links", shuffle: "Shuffle: a random saved link plays next. Click for the default" };
      repBtn.innerHTML = svg(m === "shuffle" ? "shuffle" : "repeat") + (m === "one" ? '<span class="bd-mini-badge"></span>' : "");
      repBtn.classList.toggle("bd-active", m !== "off");
      repBtn.title = tips[m] || tips.off;
      repBtn.setAttribute("aria-label", repBtn.title);
    }
    if (liveBadge) {
      liveBadge.hidden = hasDur;
      if (!hasDur && liveTxt) {
        liveTxt.textContent = s.spwait ? "Loading…" : (s.spApp ? "Spotify" : "Live");
      }
    }
    miniBar.title = hasDur ? `${baseTitle} (${fmtTime(s.time)} / ${fmtTime(s.duration)})` : baseTitle;
    if (miniQueueOpen && !qDrag) renderMiniQueue();
  }

  function updateSeek() {
    updateMini();
    if (!panel) return;
    const slotRows = panel.querySelectorAll(".bd-slot-row");
    for (const r of slotRows) {
      const s = slots.find((x) => x.url === r.dataset.slotUrl);
      if (!s) continue;
      const chip = r.querySelector(".bd-slot-chip");
      if (chip) chip.textContent = (s.duration > 0 || s.time > 0) ? fmtTime(s.time) : "⏱";
      const range = r.querySelector(".bd-slot-range");
      const timeLbl = r.querySelector(".bd-slot-time");
      if (!range && timeLbl && s.duration > 0 && r.classList.contains("bd-seek-open") && !s.seeking) {
        setTimeout(() => update(true), 0);  // the length just became known: draw the slider
        return;
      }
      if (timeLbl && !range && !s.seeking) timeLbl.textContent = fmtTime(s.time);
      if (range && timeLbl && !s.seeking) {
        const max = Math.max(1, Math.floor(s.duration || 100));
        range.max = String(max);
        if (document.activeElement !== range) range.value = String(Math.min(Math.floor(s.time || 0), max));
        timeLbl.textContent = s.duration > 0 ? `${fmtTime(s.time)} / ${fmtTime(s.duration)}` : fmtTime(s.time);
      }
    }
  }

  function seekSlotTo(s, sec) {
    if (!cfg || !canSlotSeek(s)) return;
    const dur = s.duration > 0 ? s.duration : 0;
    sec = Math.max(0, dur ? Math.min(sec, dur) : sec);
    s.time = sec;
    if (slots[0] === s) time = sec;
    if (s.kind === "video" && s.media) s.live ? restartAt(s, sec) : (s.media.currentTime = sec);
    if (s.kind === "spotify") {
      if (s.spApp) send("backdrop:spotify_cmd:" + JSON.stringify({ cmd: "seek", val: sec }));
      else if (s.audio) {
        if (s.aconv) {
          s.aOff = Math.floor(sec);
          const spd = (s.speed && Math.abs(s.speed - 1) > 0.01) ? "&speed=" + s.speed : "";
          s.audio.src = s.aBase + "?start=" + s.aOff + spd;
          if (!cfg.paused && !s.held) s.audio.play().catch(() => {});
        } else {
          s.audio.currentTime = sec;
        }
      }
    }
    if (s.kind === "youtube") ytSend(s, { event: "command", func: "seekTo", args: [sec, true] });
    if (s.kind === "page" && s.media && s.media.contentWindow) s.media.contentWindow.postMessage({ bdBridge: "seek", t: sec }, "*");
    if (slots[0] === s) send("backdrop:time:" + sec);
    send("backdrop:slot_time:" + JSON.stringify({ url: s.url, time: sec }));
    updateSeek();
  }

  function seekTo(sec) {
    seekSlotTo(slots[0], sec);
  }

  // Python answers "backdrop:clip" with a copied video link, if there is one.
  function offer(link) {
    const b = panel && panel.querySelector(".bd-offer");
    if (!b) return;
    const already = slots.some((s) => s.url === link);
    b.hidden = !link || link === cfg.url || already;
    b.dataset.link = link || "";
    b.textContent = "Play copied link: " + shortLink(link || "");
  }

  const DOUBLE_TAP_MS = 350;
  const TAP_HOLD_MS = 300;
  let peekHeld = false;         // P is currently held down
  let peekLocked = false;       // toggled on by double-tapping P
  let lastReportedLock = false; // last lock state synced to Python _PeekFilter
  let peekDownAt = 0;           // timestamp of current P press
  let lastTapAt = 0;            // timestamp of previous quick P tap release
  let skipNextRelease = false;  // unlocked on this P press, ignore its keyup

  function applyPeek() {
    const allowed = !!(cfg && shown() && cfg.picture !== false);
    if (!allowed) peekLocked = false;
    const active = allowed && (peekHeld || peekLocked);
    root.classList.toggle("bd-peek", active);
    if (active && miniQueueOpen) {
      miniQueueOpen = false;
      renderMiniQueue();
    }
    layoutSlots();
    updateCardScale();
    // Behind Anki: while you peek, clicks go through Anki to the show.
    const throughNow = active && pmode() === "behind";
    if (throughNow !== lastPeekSent) {
      lastPeekSent = throughNow;
      sendPlayer({ act: "peek", on: throughNow });
    }
    const lockedNow = peekLocked && active;
    if (lockedNow !== lastReportedLock) {
      lastReportedLock = lockedNow;
      send("backdrop:peek_locked:" + (lockedNow ? "1" : "0"));
    }
  }

  function peek(on) {
    peekHeld = !!on;
    if (!on) {
      peekLocked = false;
      lastTapAt = 0;
      skipNextRelease = false;
    }
    applyPeek();
  }

  function peekKey(down) {
    const now = Date.now();
    if (down) {
      if (!cfg || !shown() || cfg.picture === false || root.classList.contains("bd-break")) return;
      if (peekLocked) {
        peekLocked = false;
        peekHeld = false;
        lastTapAt = 0;
        skipNextRelease = true;
        applyPeek();
        return;
      }
      if (lastTapAt && now - lastTapAt <= DOUBLE_TAP_MS) {
        peekLocked = true;
        peekHeld = true;
        lastTapAt = 0;
        skipNextRelease = false;
        applyPeek();
        return;
      }
      peekHeld = true;
      peekDownAt = now;
      skipNextRelease = false;
      applyPeek();
      return;
    }
    if (skipNextRelease) {
      skipNextRelease = false;
      return;
    }
    if (peekHeld && !peekLocked && now - peekDownAt <= TAP_HOLD_MS) {
      lastTapAt = now;
    } else if (!peekLocked) {
      lastTapAt = 0;
    }
    peekHeld = false;
    applyPeek();
  }

  // Python handles Hold-P even when another website's frame has the keyboard (its keys never reach this page),
  // so it needs to know where focus is: in a text box (P types), in a backdrop frame, or on the card.
  let focusKind = null;  // null: not reported yet, so a reloaded page always tells Python once
  function reportFocus() {
    let a = document.activeElement;
    if (a && a.tagName === "IFRAME" && a.closest("#bd-layer") && !root.classList.contains("bd-side") && !root.classList.contains("bd-break")) {
      // A backdrop website grabbed the keyboard (sites can't be clicked, so it focused itself): hand it back to the card,
      // so Space, the answer keys and P keep working. Python still catches P if this ever fails.
      try { a.blur(); window.focus(); } catch (_) {}
      a = document.activeElement;
    }
    const k = isEditable(a) ? "typing" : (a && a.tagName === "IFRAME" && a.closest("#bd-layer") ? "frame" : "");
    if (k !== focusKind) {
      focusKind = k;
      send("backdrop:focus:" + k);
    }
  }

  // Hold the configured peek key (or double-tap to toggle) to clear the card and see the video; ignored while typing.
  const isEditable = (el) => el && el.closest && el.closest("input, textarea, select, [contenteditable]");
  const typing = (e) => isEditable(e.target) || isEditable(document.activeElement);
  const isPeekKey = (e) => {
    const k = cfg && typeof cfg.peek_key === "string" ? cfg.peek_key : "P";
    if (!k) return false;
    if (k === "`") return e.code === "Backquote" || e.key === "`";
    if (/^[A-Z]$/.test(k)) return e.code === "Key" + k || (e.key || "").toUpperCase() === k;
    if (/^[0-9]$/.test(k)) return e.code === "Digit" + k || e.key === k;
    return (e.key || "").toUpperCase() === k.toUpperCase() || e.code === k;
  };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && peekLocked && !typing(e)) {
      e.preventDefault();
      e.stopImmediatePropagation();
      peek(false);
      return;
    }
    if (!isPeekKey(e) || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || typing(e)) return;
    if (!e.repeat) peekKey(true);
  }, true);
  document.addEventListener("keyup", (e) => { if (isPeekKey(e)) peekKey(false); }, true);
  document.addEventListener("pointerdown", (e) => {
    if (!cfg || !cfg.panel || !panel || panel.contains(e.target)) return;
    closePanel();
    set({ panel: false });
  }, true);
  // Focus moving into a frame on this page also blurs the window; only a real switch away ends a held peek.
  window.addEventListener("blur", () => setTimeout(() => {
    if (!document.hasFocus() && peekHeld) {
      peekHeld = false;
      applyPeek();
    }
    reportFocus();
  }, 0));
  document.addEventListener("focusin", reportFocus, true);
  setTimeout(reportFocus, 0);
  document.addEventListener("focusout", () => setTimeout(reportFocus, 0), true);
  window.addEventListener("pagehide", stop);
  window.addEventListener("resize", () => { layoutSlots(); updateCardScale(); reportRect(); });
  window.addEventListener("focus", () => { if (cfg && cfg.panel) send("backdrop:clip"); });

  function closePanel() {
    if (!cfg) return;
    cfg.panel = false;
    advOpen = false;
    root.classList.remove("bd-panel-open");
    syncAdv();
    updateCardScale();
    reportRect();  // the browser beside the card makes room for the panel
  }

  // During a break with 2+ streams: click a stream to fill the screen with it (the others pause and go quiet),
  // click again to go back; drag one onto another to swap their places.
  let zoomed = null;  // url of the stream filling the screen
  const zoomPaused = new Set();  // streams the zoom paused (not ones you paused yourself)

  function breakTiles(active) {
    for (const u of Array.from(zoomPaused)) if (!slots.some((x) => x.url === u)) zoomPaused.delete(u);
    if (zoomed && !slots.some((x) => x.url === zoomed)) {
      zoomed = null;
      if (layer) layer.classList.remove("bd-has-zoom");
    }
    const on = active && slots.length > 1;
    if (!on && zoomed) setZoom(null);
    for (const s of slots) {
      let hit = s.el.querySelector(":scope > .bd-hit");
      let hold = s.el.querySelector(":scope > .bd-tile-hold");
      // Its own Pause only in the grid (one stream on screen: the bar's Pause is that one).
      if (!on || zoomed) { if (hold) hold.remove(); }
      else if (!hold) {
        hold = document.createElement("button");
        hold.type = "button";
        hold.className = "bd-tile-hold";
        // Its own button above the tile: pressing it never zooms or drags, and the card keeps the keyboard.
        hold.addEventListener("pointerdown", (e) => { e.stopPropagation(); e.preventDefault(); });
        hold.addEventListener("click", (e) => { e.stopPropagation(); toggleOne(s); });
        s.el.appendChild(hold);
      }
      // The focused stream has no click layer, so the website's own controls work; the bar's "Show all" goes back.
      if (!on || zoomed === s.url) { if (hit) hit.remove(); continue; }
      if (!hit) {
        hit = document.createElement("div");
        hit.className = "bd-hit";
        // Mouse tracking, not the browser's drag-and-drop: Anki's card window refuses drops, so those never land.
        hit.addEventListener("pointerdown", (e) => tilePointerDown(e, s, hit));
        s.el.appendChild(hit);
      }
      hit.title = "Click to fill the screen with this stream · drag onto another to swap places";
    }
    syncPause();
    syncChrome();
  }

  // Websites' own title, buttons and pause screens: hidden in the break grid (2+ streams) or once the mouse rests
  // in Break mode, and restored on mouse/key activity or when leaving Break (via the bridge in __init__.py).
  const chromeShown = new Map();
  const bridgePeekSent = new Map();
  function syncChrome() {
    const inBreak = root.classList.contains("bd-break");
    const grid = inBreak && slots.length > 1;
    const idle = inBreak && root.classList.contains("bd-idle");
    const pk = cfg && typeof cfg.peek_key === "string" ? cfg.peek_key : "P";
    for (const s of slots) {
      if ((s.kind !== "page" && s.kind !== "youtube") || !s.media || !s.media.contentWindow) continue;
      if (bridgePeekSent.get(s.media) !== pk) {
        bridgePeekSent.set(s.media, pk);
        try { s.media.contentWindow.postMessage({ bdBridge: "config", peekKey: pk }, "*"); } catch (_) {}
      }
      const show = !((grid && zoomed !== s.url) || idle);
      if (show && (!chromeShown.has(s.media) || chromeShown.get(s.media) === true)) continue;  // already showing
      chromeShown.set(s.media, show);
      try { s.media.contentWindow.postMessage({ bdBridge: "chrome", show }, "*"); } catch (_) {}
    }
  }

  // Press a tile: a plain click fills the screen with it; moving it a little picks it up, and letting go over another
  // tile swaps the two at once (outlined in blue while you're over it).
  let tileDrag = null;  // {slot, x, y, moved, target}
  const tileAt = (x, y, except) => slots.find((t) => t !== except && t.el && t.el.style.display !== "none" && (() => {
    const r = t.el.getBoundingClientRect();
    return r.width > 0 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
  })());
  function markDrop(target) {
    for (const t of slots) {
      const h = t.el && t.el.querySelector(":scope > .bd-hit");
      if (h) h.classList.toggle("bd-drop", t === target);
    }
  }
  function endTileDrag() {
    if (!tileDrag) return;
    if (tileDrag.slot.el) {
      tileDrag.slot.el.classList.remove("bd-lifted");
      tileDrag.slot.el.style.transform = "";
      tileDrag.slot.el.style.transformOrigin = "";
    }
    if (layer) layer.classList.remove("bd-dragging");
    markDrop(null);
    tileDrag = null;
  }
  function tilePointerDown(e, s, hit) {
    if (e.button !== 0) return;
    e.preventDefault();
    try { hit.setPointerCapture(e.pointerId); } catch (_) {}
    const box = s.el.getBoundingClientRect();
    tileDrag = { slot: s, x: e.clientX, y: e.clientY, ox: e.clientX - box.left, oy: e.clientY - box.top, moved: false, target: null };
    const move = (ev) => {
      if (!tileDrag) return;
      if (!tileDrag.moved && Math.hypot(ev.clientX - tileDrag.x, ev.clientY - tileDrag.y) < 6) return;
      if (zoomed) return;  // one stream fills the screen: nothing to swap with
      if (!tileDrag.moved) {
        tileDrag.moved = true;
        s.el.classList.add("bd-lifted");
        s.el.style.transformOrigin = `${tileDrag.ox}px ${tileDrag.oy}px`;  // it shrinks toward the mouse
        layer && layer.classList.add("bd-dragging");
      }
      // A shrunken, see-through copy of the stream follows the mouse (the stream itself, moved: nothing reloads).
      s.el.style.transform = `translate(${ev.clientX - tileDrag.x}px, ${ev.clientY - tileDrag.y}px) scale(0.42)`;
      tileDrag.target = tileAt(ev.clientX, ev.clientY, s) || null;
      markDrop(tileDrag.target);
    };
    const up = (ev) => {
      hit.removeEventListener("pointermove", move);
      hit.removeEventListener("pointerup", up);
      hit.removeEventListener("pointercancel", up);
      const d = tileDrag;
      endTileDrag();
      if (!d || ev.type === "pointercancel") return;
      if (!d.moved) { setZoom(zoomed === s.url ? null : s.url); return; }
      if (d.target) swapTiles(s.url, d.target.url);
    };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerup", up);
    hit.addEventListener("pointercancel", up);
  }
  function swapTiles(a, b) {
    const urls = slots.map((x) => x.url);
    const i = urls.indexOf(a), j = urls.indexOf(b);
    if (i < 0 || j < 0 || i === j) return;
    [urls[i], urls[j]] = [urls[j], urls[i]];
    // Move them on screen right away (no frame reloads: only the CSS position changes), then save the order.
    slots.sort((x, y) => urls.indexOf(x.url) - urls.indexOf(y.url));
    slots.forEach((x, k) => { x.el.style.order = String(k); x.el.dataset.pos = String(k + 1); });
    if (cfg) { cfg.urls = urls.slice(); cfg.url = urls[0]; }
    layoutSlots();
    set({ order: urls });
  }

  function setZoom(url) {
    zoomed = url && slots.some((s) => s.url === url) ? url : null;
    layer && layer.classList.toggle("bd-has-zoom", !!zoomed);
    for (const s of slots) {
      const big = s.url === zoomed;
      s.el.classList.toggle("bd-zoom", big);
      if (zoomed && !big && !s.held && !cfg.paused && !zoomPaused.has(s.url)) {
        zoomPaused.add(s.url);
        pauseSlot(s);
      } else if ((!zoomed || big) && zoomPaused.has(s.url)) {
        zoomPaused.delete(s.url);
        if (!s.held && !cfg.paused) resumeSlot(s);
      }
      applySlotVolume(s);
    }
    breakTiles(!!(cfg && cfg.break_info && cfg.break_info.active && cfg.on));
    layoutSlots();
  }

  // On a break, once the mouse rests for a moment the pause buttons hide and the bar shrinks to just its timer;
  // any mouse movement (over a website video too, via the bridge) brings them back.
  const IDLE_MS = 1500;
  let idleTimer = null, overPill = false, lastWake = 0;
  function wake() {
    if (!root.classList.contains("bd-break")) return;
    const now = Date.now();
    const wasIdle = root.classList.contains("bd-idle");
    if (now - lastWake < 150 && !wasIdle) return;  // mouse moves fire very often
    lastWake = now;
    if (wasIdle) {
      root.classList.remove("bd-idle");
      syncChrome();
    }
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      if (overPill) return;
      if (root.classList.contains("bd-break")) {
        root.classList.add("bd-idle");
        syncChrome();
      }
    }, IDLE_MS);
  }
  for (const ev of ["pointermove", "pointerdown", "wheel", "keydown"]) document.addEventListener(ev, wake, { capture: true, passive: true });
  window.addEventListener("message", (e) => {
    const m = e.data;
    if (m && typeof m === "object" && m.bdBridge === "activity" &&
        slots.some((x) => x.media && x.media.contentWindow && fromFrame(e.source, x.media.contentWindow))) wake();
  });

  function updateBreak(info) {
    if (cfg) cfg.break_info = info || null;
    const active = !!(info && info.active && cfg && cfg.on);
    const was = root.classList.contains("bd-break");
    root.classList.toggle("bd-break", active);
    if (active && !was) { lastWake = 0; overPill = false; peek(false); wake(); }
    if (!active) { clearTimeout(idleTimer); root.classList.remove("bd-idle"); }
    breakTiles(active);
    layoutSlots();
    updateCardScale();
    if (active !== was) reportRect(true);
    if (!breakPill) return;
    const txt = breakPill.querySelector(".bd-break-text");
    if (!active) {
      breakPill.classList.remove("bd-rest-done");
      return;
    }
    const lens = breakPill.querySelector(".bd-break-len");
    const pomodoro = typeof info.rest_left === "number" || !!info.rest_done;
    lens.hidden = pomodoro;  // a Pomodoro add-on's rest timer is shown instead
    for (const b of lens.querySelectorAll(".bd-len")) b.classList.toggle("bd-on", +b.dataset.min === (info.minutes || 0));
    const over = !!info.rest_done || (!pomodoro && info.minutes > 0 && info.left === 0);
    breakPill.classList.toggle("bd-rest-done", over);
    const counting = !pomodoro && info.minutes > 0;
    breakPill.classList.toggle("bd-counting", counting);
    breakPill.querySelector(".bd-break-bar > span").style.width =
      counting ? Math.max(0, Math.min(100, (info.left / (info.minutes * 60)) * 100)).toFixed(1) + "%" : "0%";
    if (info.rest_done) {
      txt.textContent = "Rest complete!";
    } else if (typeof info.rest_left === "number") {
      txt.textContent = "Break · Rest " + fmtTime(info.rest_left);
    } else if (info.minutes > 0) {
      txt.textContent = over ? "Break's over" : fmtTime(info.left) + " left";
    } else {
      txt.textContent = "Break · " + fmtTime(info.elapsed || 0);
    }
  }

  // Re-read the plate colour on card swaps or theme changes (not on every inner cloze/timer DOM mutation).
  let watching = false, platePending = false;
  function schedulePlate() {
    if (platePending) return;
    platePending = true;
    requestAnimationFrame(() => {
      platePending = false;
      readPlate();
      if (panel) panel.classList.toggle("bd-dark", night());
      if (miniBar) miniBar.classList.toggle("bd-dark", night());
      if (miniQueuePop) miniQueuePop.classList.toggle("bd-dark", night());
    });
  }
  function watchCards() {
    if (watching) return;
    watching = true;
    const qa = document.getElementById("qa");
    if (qa) new MutationObserver(schedulePlate).observe(qa, { childList: true });
    if (document.body) new MutationObserver(schedulePlate).observe(document.body, { attributes: true, attributeFilter: ["class"] });
    new MutationObserver(schedulePlate).observe(root, { attributes: true, attributeFilter: ["data-rf-theme"] });
  }

  function spotifyState(data) {
    if (!cfg || !cfg.on || !data || typeof data !== "object") return;
    const s = slots.find((x) => x.spApp);
    if (!s) return;
    const wasSeekable = canSlotSeek(s);
    applySpotifyVisuals(s, data);
    if (typeof data.title === "string" && data.title) {
      s.title = data.title;
      if (slots[0] === s) cfg.title = s.title;
    }
    if (typeof data.duration === "number" && Number.isFinite(data.duration)) {
      s.duration = Math.max(0, data.duration);
      if (slots[0] === s) duration = s.duration;
    }
    if (typeof data.time === "number" && Number.isFinite(data.time) && !s.seeking) {
      s.time = Math.max(0, data.time);
      if (slots[0] === s) time = s.time;
    }
    s.spPlaying = !!data.playing;
    s.spRunning = !!data.running;
    if (typeof data.shuffling === "boolean") {
      s.spShuffling = data.shuffling;
      if (cfg.up_next && cfg.up_next.spotify_app) {
        cfg.up_next.shuffle = data.shuffling;
      }
    }
    if (data.queue_view && typeof data.queue_view === "object") {
      cfg.queue_view = data.queue_view;
    }
    if (typeof data.up_next_title === "string" && cfg.up_next && cfg.up_next.spotify_app) {
      cfg.up_next.title = data.up_next_title;
    }
    if (cfg.up_next && cfg.up_next.spotify_app && (typeof data.shuffling === "boolean" || typeof data.up_next_title === "string")) {
      renderUpNext();
    }
    if (slots.length === 1 && slots[0] === s && s.spRunning) {
      cfg.paused = !s.spPlaying;
    }
    syncPause();
    if (panel) {
      button("pause", cfg.paused ? "play" : "pause", cfg.paused ? "Play" : "Pause", cfg.paused ? "Play" : "Pause", !cfg.on);
      const row = panel.querySelector(`.bd-slot-row[data-slot-url="${CSS.escape(s.url)}"]`);
      if (row) {
        const txt = row.querySelector(".bd-slot-title-txt");
        if (txt) txt.textContent = s.title || "Spotify";
        else {
          const nm = row.querySelector(".bd-slot-name");
          if (nm) nm.textContent = s.title || "Spotify";
        }
        const btn = row.querySelector(".bd-slot-name");
        if (btn && s.title) btn.title = s.title + " — Click for timestamp & skip controls";
        const holdBtn = row.querySelector("[data-act=hold-slot]");
        if (holdBtn) holdLook(holdBtn, s, "bd-slot-btn bd-slot-ico");
      }
      const nowLbl = panel.querySelector(".bd-now");
      if (nowLbl && slots[0] === s) nowLbl.textContent = s.title || "";
    }
    updateSeek();
    if (canSlotSeek(s) !== wasSeekable) update(true);
  }

  return { start, style, setVolume, duck, offer, peek, peekKey, liveStatus, spotifyState, closePanel, updateBreak, repeat, playerInfo, paneInfo, togglePanel: () => panel && panel.querySelector(".bd-tab-backdrop").click(), toggleBrowser: () => sendPlayer({ act: "pane_toggle" }) };
})();
