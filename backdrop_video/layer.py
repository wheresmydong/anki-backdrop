"""Backdrop's browser layer: a whole web page drawn inside Anki's own window, either right behind the card (the
review page is see-through) or beside it. Being part of Anki's window, it moves, resizes, goes full screen and
changes desktops with Anki; nothing can come between them.

It uses Anki's own browser engine, so it plays what that engine plays (YouTube-style VP9/AV1 video with Opus
sound, also behind sign-in). Pages that need H.264/AAC (much copy-protected streaming) don't play here: the
panel's "Open in your browser" hands those to the computer's browser.
"""
import json
import re
import time

from aqt import mw

HOME_URL = "https://www.google.com/"
_KEY = "__bdkey:"

# Runs in every page and every frame (other sites' players inside a page included).
FRAME_SCRIPT = r"""(() => {
  if (window.__bdLayer) return; window.__bdLayer = true;
  const typing = (t) => t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || ""));
  // The peek key, or Esc, outside a text box goes back to Anki, so the card's own keys work again (Anki reads
  // this line). Esc in a page's full screen leaves that first.
  const key = (kind, e) => {
    if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
    const esc = e.key === "Escape" && kind === "down" && !document.fullscreenElement;
    const pk = typeof window.__bdPeek === "string" ? window.__bdPeek : "P";
    if (!esc && (!pk || (e.key || "").toUpperCase() !== pk)) return;
    console.log("__bdkey:" + kind);
  };
  addEventListener("keydown", (e) => { if (!e.repeat) key("down", e); }, true);
  addEventListener("keyup", (e) => key("up", e), true);
  let touched = 0;  // your own click or key on the page: the site's volume and play are yours for a moment
  for (const ev of ["pointerdown", "keydown", "wheel"]) addEventListener(ev, () => { touched = Date.now(); }, true);
  const vol = (e) => { if (typeof window.__bdVol === "number" && e.target.volume !== undefined) e.target.volume = window.__bdVol; };
  for (const ev of ["play", "playing", "loadeddata"]) addEventListener(ev, vol, true);
  addEventListener("volumechange", (e) => {
    const v = window.__bdVol, m = e.target;
    if (typeof v === "number" && Date.now() - touched > 1500 && Math.abs(m.volume - v) > 0.01) m.volume = v;
  }, true);
  // Paused from Anki: a video the site starts by itself (autoplay, the next one) waits too; your own click plays it.
  addEventListener("play", (e) => {
    if (window.__bdPaused && Date.now() - touched > 1500) { e.target.__bdHeld = true; e.target.pause(); }
  }, true);
  const apply = (act) => {
    if (typeof act.volume === "number") window.__bdVol = act.volume;
    if (typeof act.pause === "boolean") window.__bdPaused = act.pause;
    if (typeof act.peek === "string") window.__bdPeek = act.peek;
    for (const m of document.querySelectorAll("video, audio")) {
      if (typeof act.volume === "number") m.volume = act.volume;
      // Anki resumes only what it paused: a video you paused yourself stays paused.
      if (act.pause === true && !m.paused) { m.__bdHeld = true; m.pause(); }
      if (act.pause === false && m.__bdHeld) { m.__bdHeld = false; if (m.paused) m.play().catch(() => {}); }
    }
    for (const f of document.querySelectorAll("iframe")) {
      try { f.contentWindow.postMessage({ __bdMedia: act }, "*"); } catch (_) {}
    }
  };
  window.__bdApply = apply;
  // Only these few settings travel to frames this way; a page sending them can only change its own sound.
  addEventListener("message", (e) => { if (e.data && typeof e.data.__bdMedia === "object") apply(e.data.__bdMedia); });
})()"""

# -- fitting pages into the narrow Side Browser ------------------------------------------------------------------
# Some sites always lay themselves out for a whole computer screen, so in a narrow panel the page slides sideways
# into a cut-off second column. Those get their phone page; what still doesn't fit is shrunk a little, then locked.
MIN_ZOOM = 0.75
FIT_SLACK = 8  # pixels a page may stick out before it counts
# site -> the width its computer page needs (0: its phone page is no narrower, never ask again). Learned as you browse.
_phone_sites = {"duckduckgo.com": 1072, "wikipedia.org": 784, "chatgpt.com": 0}

# Sites that look at the browser's name inside the page, not only in the request. The engine leaves that script out when
# you arrive by clicking a link or going back (Qt 6.11), so those are loaded once more, right at the start.
_named_sites = {"duckduckgo.com"}
NAMED = "/Android/.test(navigator.userAgent)"

# A page may send you to another site by itself only this soon after your own click, key or address (sign-ins do).
AUTO_MOVE_SECONDS = 10
blocked_host = lambda host: False  # known ad and tracker hosts (set by __init__.py)

# How wide the page is, whether it can be slid sideways (the window takes <html>'s overflow, else <body>'s), and
# whether anything you'd see sticks out (ChatGPT only has empty space there).
MEASURE = r"""(() => {
  const h = document.documentElement, b = document.body;
  if (!h || !b) return null;
  const lock = document.getElementById("bd-fit-lock"); if (lock) lock.remove();
  const ox = (e) => getComputedStyle(e).overflowX, v = ox(h) !== "visible" ? ox(h) : ox(b);
  const s = document.scrollingElement || h, wide = Math.max(s.scrollWidth, h.scrollWidth);
  if (lock) h.appendChild(lock);
  const room = h.clientWidth, slides = v !== "hidden" && v !== "clip";
  let shows = false;
  if (slides && wide > room) for (const e of [...b.querySelectorAll("*")].slice(0, 6000)) {
    const r = e.getBoundingClientRect();
    if (r.right + scrollX <= room + 8 || r.width < 24 || r.height < 8) continue;
    const c = getComputedStyle(e);
    if (c.position === "fixed" || c.visibility === "hidden" || c.opacity === "0") continue;
    let p = e.parentElement;  // inside a part that scrolls or cuts off by itself
    while (p && p !== b && getComputedStyle(p).overflowX === "visible") p = p.parentElement;
    if (!p || p === b) { shows = true; break; }
  }
  return [wide, room, slides, shows, /Android/.test(navigator.userAgent)];
})()"""
# When only a wide table, code block or picture sticks out, that part alone scrolls or shrinks; the text stays full size.
TAME = r"""(() => {
  const room = document.documentElement.clientWidth, tall = document.documentElement.scrollHeight;
  let n = 0;
  for (const e of document.querySelectorAll("table, pre, img, video, iframe, canvas")) {
    const b = e.getBoundingClientRect();
    if (b.right + scrollX <= room + 1 || b.width < 40 || e.parentElement.closest("table, pre")) continue;
    if (e.tagName === "TABLE" || e.tagName === "PRE") {
      if (e.tagName === "TABLE" && b.height > tall * 0.6) continue;  // the page itself is built from this table
      if (e.tagName === "TABLE") e.style.setProperty("display", "block", "important");
      e.style.setProperty("overflow-x", "auto", "important");
    } else if (e.tagName !== "IFRAME" && e.tagName !== "CANVAS") e.style.setProperty("height", "auto", "important");
    e.style.setProperty("max-width", "100%", "important"); n++;
  }
  return n;
})()"""
LOCK = r"""((on) => {
  let l = document.getElementById("bd-fit-lock");
  if (!on) { if (l) l.remove(); return; }
  if (!l) { l = document.createElement("style"); l.id = "bd-fit-lock"; l.textContent = "html{overflow-x:hidden!important}"; document.documentElement.appendChild(l); }
  const back = () => { if (window.scrollX && document.getElementById("bd-fit-lock")) window.scrollTo(0, window.scrollY); };
  back();
  if (!window.__bdFitBack) { window.__bdFitBack = true; addEventListener("scroll", back, { passive: true }); }
})(%s)"""

# Some sites (DuckDuckGo) also ask the page itself which browser this is, so the page must give the same answer.
PHONE_SCRIPT = r"""(() => {
  const need = %s, host = location.hostname, site = Object.keys(need).find((k) => host === k || host.endsWith("." + k));
  if (!site || !(innerWidth < need[site])) return;
  const say = (k, v) => { try { Object.defineProperty(Navigator.prototype, k, { get: () => v, configurable: true }); } catch (_) {} };
  say("userAgent", %s); say("platform", "Linux armv81"); say("maxTouchPoints", 5);
  const d = navigator.userAgentData;
  if (d) say("userAgentData", { brands: d.brands, mobile: true, platform: "Android",
    getHighEntropyValues: (h) => d.getHighEntropyValues(h).then((v) => Object.assign({}, v, { mobile: true, platform: "Android" })),
    toJSON: () => ({ brands: d.brands, mobile: true, platform: "Android" }) });
})()"""


def site_of(host: str) -> str:
    """en.wikipedia.org -> wikipedia.org, www.bbc.co.uk -> bbc.co.uk"""
    parts = (host or "").lower().strip(".").split(".")
    if parts[-1].isdigit():
        return host  # a bare address
    if len(parts) > 2 and len(parts[-1]) == 2 and len(parts[-2]) <= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def computer_link(url: str) -> str:
    """The page to open in a normal browser: Wikipedia's phone address becomes its usual one."""
    return re.sub(r"^(https?://[\w-]+)\.m\.((?:wikipedia|wiktionary|wikibooks|wikimedia|wikiversity|wikisource)\.org)", r"\1.\2", url or "")


def home_for(web):
    """The widget the panel belongs in: around Anki's page, but never a splitter itself. AnkiHub and AMBOSS put the card
    in one, and a splitter gives everything added to it a column of its own (an empty strip beside the panel)."""
    from aqt.qt import QSplitter
    home = web.parentWidget()
    while isinstance(home, QSplitter) and home.parentWidget() is not None:
        home = home.parentWidget()
    return home


def corner_in(web, home):
    """Where Anki's page starts inside that widget."""
    from aqt.qt import QPoint
    return home.mapFromGlobal(web.mapToGlobal(QPoint(0, 0)))


def phone_agent(agent: str) -> str:
    """The same browser, as an Android phone would name it."""
    agent = re.sub(r"\([^)]*\)", "(Linux; Android 10; K)", agent or "", count=1)
    agent = re.sub(r"QtWebEngine/\S+ ", "", agent)
    return agent if " Mobile " in agent else agent.replace(" Safari/", " Mobile Safari/")


def _view_class():
    from aqt.qt import QEvent, Qt, QTimer, QUrl, QWebEnginePage, QWebEngineScript, QWebEngineSettings, QWebEngineView, QWidget
    from aqt.qt import QMenu, QWebEngineUrlRequestInterceptor

    class _PhonePages(QWebEngineUrlRequestInterceptor):
        """Asks for a site's phone page while the panel is narrower than its computer page."""
        def __init__(self, owner):
            super().__init__(owner)
            self._owner = owner
            self.asked = False  # the page on screen was asked for as a phone
            self.get = True
            self.posted = set()  # pages that answered a filled-in form: never loaded again by themselves

        def interceptRequest(self, info):  # noqa: N802 - Qt's name
            try:
                main = info.resourceType() == info.ResourceType.ResourceTypeMainFrame
                first = info.requestUrl() if main else info.firstPartyUrl()
                phone = self._owner.wants_phone(first.host())
                if main:
                    self.asked, self.get = phone, bytes(info.requestMethod()) == b"GET"
                    (self.posted.discard if self.get else self.posted.add)(info.requestUrl().toString())
                if phone:
                    info.setHttpHeader(b"User-Agent", self._owner.phone_name)
                    info.setHttpHeader(b"Sec-CH-UA-Mobile", b"?1")
                    info.setHttpHeader(b"Sec-CH-UA-Platform", b'"Android"')
            except Exception:
                pass

    class _Page(QWebEnginePage):
        def __init__(self, profile, owner):
            super().__init__(profile, owner)
            self._owner = owner

        def javaScriptConsoleMessage(self, level, message, line, source):  # noqa: N802 - Qt's name
            if isinstance(message, str) and message.startswith(_KEY):
                self._owner._event("key", message[len(_KEY):])

        def acceptNavigationRequest(self, url, kind, main):  # noqa: N802 - Qt's name
            if main and not self._owner.may_go(url, kind in (
                    self.NavigationType.NavigationTypeTyped, self.NavigationType.NavigationTypeBackForward,
                    self.NavigationType.NavigationTypeReload)):
                return False
            return super().acceptNavigationRequest(url, kind, main)

        # Message boxes only right after you did something: some pages trap you in an endless row of them.
        def javaScriptAlert(self, origin, text):  # noqa: N802 - Qt's name
            if self._owner.acted():
                super().javaScriptAlert(origin, text)

        def javaScriptConfirm(self, origin, text):  # noqa: N802 - Qt's name
            return super().javaScriptConfirm(origin, text) if self._owner.acted() else False

        def javaScriptPrompt(self, origin, text, default):  # noqa: N802 - Qt's name
            return super().javaScriptPrompt(origin, text, default) if self._owner.acted() else (False, "")

    class Layer(QWebEngineView):
        def __init__(self, parent, profile, on_event):
            super().__init__(parent)
            self.on_event = on_event
            self.closed = False
            self.mode = None
            self.info = {"url": "", "title": ""}
            self._media = {}
            page = _Page(profile, self)
            s = page.settings()
            WA = QWebEngineSettings.WebAttribute
            s.setAttribute(WA.PlaybackRequiresUserGesture, False)  # Anki starts it: it plays without a click
            s.setAttribute(WA.FullScreenSupportEnabled, True)
            if hasattr(s, "setUnknownUrlSchemePolicy"):  # a page can't start other apps
                s.setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
            for name in ("PluginsEnabled", "PdfViewerEnabled"):  # the engine's own PDF viewer, nothing else
                if hasattr(WA, name):
                    s.setAttribute(getattr(WA, name), True)
            # A site's own full-screen button fills the layer (Anki's window), never a screen of its own.
            page.fullScreenRequested.connect(lambda req: req.accept())
            script = QWebEngineScript()
            script.setName("backdrop-layer")
            script.setSourceCode(FRAME_SCRIPT)
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            script.setRunsOnSubFrames(True)
            page.scripts().insert(script)
            self.setPage(page)
            page.titleChanged.connect(lambda _t: self._changed())
            page.urlChanged.connect(lambda _u: self._changed())
            page.loadFinished.connect(lambda ok: (self._reapply(), self._loaded(ok)))
            page.renderProcessTerminated.connect(lambda *_a: self._event("crashed", None))
            self._stack_timer = QTimer(self)
            self._stack_timer.setSingleShot(True)
            self._stack_timer.timeout.connect(self._restack)
            self.phone_name = phone_agent(profile.httpUserAgent() if profile is not None else "").encode()
            self._acted_at = time.monotonic()
            self._renamed = (None, 0.0)
            self.urlChanged.connect(self._arrived)
            self._phone = _PhonePages(self)
            page.newWindowRequested.connect(self._new_window)
            if hasattr(page, "permissionRequested"):  # camera, microphone, location, notifications: no
                page.permissionRequested.connect(lambda ask: ask.deny())
            else:
                page.featurePermissionRequested.connect(lambda origin, what: page.setFeaturePermission(
                    origin, what, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser))
            page.setUrlRequestInterceptor(self._phone)
            self._know_phone_sites()
            self._width = 0  # last width the page was fitted to
            self._fit_timer = QTimer(self)
            self._fit_timer.setSingleShot(True)
            self._fit_timer.timeout.connect(lambda: self.fit())

        # -- where it sits ------------------------------------------------------------------------------------
        def event(self, ev):  # noqa: D401 - Qt's name
            if ev.type() == QEvent.Type.ChildAdded and isinstance(ev.child(), QWidget):
                ev.child().installEventFilter(self)  # your clicks and keys arrive at the engine's drawing surface
            timer = getattr(self, "_stack_timer", None)  # not yet there while the view is being built
            if timer is not None and ev.type() == QEvent.Type.ChildAdded:  # the engine swaps its drawing surface
                timer.start(0)
            return super().event(ev)

        def showEvent(self, ev):  # noqa: N802 - Qt's name
            super().showEvent(ev)
            self._restack()

        # -- pages that go somewhere by themselves ------------------------------------------------------------
        def eventFilter(self, w, ev):  # noqa: N802 - Qt's name
            if ev.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.TouchBegin):
                self._acted_at = time.monotonic()
            return super().eventFilter(w, ev)

        def acted(self) -> bool:
            return time.monotonic() - self._acted_at < AUTO_MOVE_SECONDS

        def may_go(self, url, yours: bool = False) -> bool:
            """Stops ad pages, app links and pages that jump to another site while you're just reading."""
            if self.mode != "side" or self.closed:
                return True
            if url.scheme().lower() not in ("http", "https", "about", "blob", "data", "chrome-extension"):
                self._event("blocked", {"why": "app", "url": url.toString()})
                return False
            here, there = site_of(self.url().host()), site_of(url.host())
            if blocked_host(url.host()):
                self._event("blocked", {"why": "ad", "url": url.toString()})
                return False
            if not yours and there and here and there != here and not self.acted():
                self._event("blocked", {"why": "moved", "url": url.toString()})
                return False
            return True

        def _new_window(self, ask) -> None:
            """A link meant for a new tab opens right here; Cmd/Ctrl+click opens it in your browser; pop-ups you didn't
            click for don't open."""
            url = ask.requestedUrl()
            if self.mode == "side":
                if not ask.isUserInitiated() or blocked_host(url.host()):
                    self._event("blocked", {"why": "popup", "url": url.toString()})
                    return
                if ask.destination() == ask.DestinationType.InNewBackgroundTab and url.scheme() in ("http", "https"):
                    self._event("external", url.toString())
                    return
                self._acted_at = time.monotonic()
            ask.openIn(self.page())

        def contextMenuEvent(self, ev):  # noqa: N802 - Qt's name
            menu = self.side_menu()
            if menu is None:
                super().contextMenuEvent(ev)
            else:
                menu.popup(ev.globalPos())

        def side_menu(self):
            if self.mode != "side":
                return None
            menu, page, A = QMenu(self), self.page(), QWebEnginePage.WebAction
            menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            ask = self.lastContextMenuRequest()
            link = ask.linkUrl() if ask is not None else QUrl()
            if link.scheme() in ("http", "https"):
                menu.addAction("Open link in your browser", lambda: self._event("external", link.toString()))
                menu.addAction(page.action(A.CopyLinkToClipboard))
            else:
                menu.addAction("Open this page in your browser", lambda: self._event("external", self.url().toString()))
            menu.addSeparator()
            if ask is not None and ask.isContentEditable():
                for a in (A.Cut, A.Copy, A.Paste):
                    menu.addAction(page.action(a))
            elif ask is not None and ask.selectedText():
                menu.addAction(page.action(A.Copy))
            for a in (A.Back, A.Forward, A.Reload):
                menu.addAction(page.action(a))
            return menu

        # -- making the page fit (Side Browser only) ------------------------------------------------------------
        def wants_phone(self, host: str) -> bool:
            return self.mode == "side" and self.width() < _phone_sites.get(site_of(host), 0)

        def _know_phone_sites(self) -> None:
            scripts = self.page().scripts()
            for old in scripts.find("backdrop-phone"):
                scripts.remove(old)
            sc = QWebEngineScript()
            sc.setName("backdrop-phone")
            sc.setSourceCode(PHONE_SCRIPT % (json.dumps({k: v for k, v in _phone_sites.items() if v}),
                                             json.dumps(self.phone_name.decode())))
            sc.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            sc.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            sc.setRunsOnSubFrames(False)
            scripts.insert(sc)

        def resizeEvent(self, ev):  # noqa: N802 - Qt's name
            super().resizeEvent(ev)
            if self.mode == "side" and self.width() != self._width and hasattr(self, "_fit_timer"):
                self._fit_timer.start(300)

        def _load_named(self, at) -> bool:
            """Load this page once more so it sees the phone's name; not twice in a row for one address."""
            if at.toString() in self._phone.posted or (self._renamed[0] == at and time.monotonic() - self._renamed[1] < 8):
                return False
            self._renamed = (at, time.monotonic())
            self.reload()
            return True

        def _arrived(self, at) -> None:
            if self._renamed[0] != at:
                self._renamed = (None, 0.0)  # you've been elsewhere since
            if self.mode == "side" and site_of(at.host()) in _named_sites and self.wants_phone(at.host()):
                self.page().runJavaScript(NAMED, lambda named: None if named is not False or self.closed
                                          or self.url() != at else self._load_named(at))

        def _loaded(self, ok: bool) -> None:
            if self.mode == "side" and self.url().scheme() in ("http", "https"):
                self.fit(fresh=ok)
                QTimer.singleShot(1500, lambda: None if self.closed else self.fit())  # pages that fill in late

        def fit(self, fresh: bool = False) -> None:
            """Measure at normal size, then: phone page (only right after loading), shrink, lock."""
            if self.closed or self.mode != "side" or self.width() < 50:
                return
            at, self._width = self.url(), self.width()
            if self.zoomFactor() != 1.0:
                self.setZoomFactor(1.0)
                QTimer.singleShot(120, lambda: self._measure(at, fresh))
            else:
                self._measure(at, fresh)

        def _measure(self, at, fresh: bool) -> None:
            if self.closed or self.url() != at:
                return
            self.page().runJavaScript(MEASURE, lambda got: self._fitted(got, at, fresh))

        def _fitted(self, got, at, fresh: bool, tamed: bool = False, sure: bool = False) -> None:
            if self.closed or self.url() != at or not isinstance(got, list) or len(got) != 5:
                return
            wide, room, slides, shows = int(got[0]), int(got[1]), bool(got[2]), bool(got[3])
            site = site_of(at.host())
            if not slides or wide <= room + FIT_SLACK:
                self.page().runJavaScript(LOCK % "false")
                return
            if not shows:
                self.page().runJavaScript(LOCK % "true")
                return
            if not sure:  # still being put together, perhaps: look once more before changing anything
                QTimer.singleShot(400, lambda: None if self.closed else self.page().runJavaScript(
                    MEASURE, lambda g: self._fitted(g, at, fresh, False, True)))
                return
            if not tamed:
                def again(n):
                    if n and not self.closed and self.url() == at:
                        self.page().runJavaScript(MEASURE, lambda g: self._fitted(g, at, fresh, True, True))
                    else:
                        self._fitted(got, at, fresh, True, True)
                self.page().runJavaScript(TAME, again)
                return
            if self.wants_phone(at.host()) and not got[4]:  # (Back and Forward can show a page without asking for it)
                _named_sites.add(site)
                if self._load_named(at):
                    return
            elif self._phone.asked and wide >= 0.85 * _phone_sites.get(site, 0):
                _phone_sites[site] = 0  # its phone page is no narrower
                self._know_phone_sites()
            elif fresh and not self._phone.asked and self._phone.get and site not in _phone_sites:
                _phone_sites[site] = wide
                self._know_phone_sites()
                self.setUrl(at)  # again, as a phone
                return
            self.setZoomFactor(max(MIN_ZOOM, room / wide))
            if room / wide < MIN_ZOOM:
                self.page().runJavaScript(LOCK % "true")

        def set_mode(self, mode: str) -> None:
            self.mode = mode
            self._restack()

        def _restack(self) -> None:
            """Behind: under Anki's see-through card page. Beside: on top of it (Anki's page always draws on top of
            plain widgets, so the layer's own surface must be marked the same way to come above it)."""
            on_top = self.mode == "side"
            for w in self.findChildren(QWidget):  # the engine's drawing surface
                try:
                    w.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop, on_top)
                except Exception:
                    pass
            if on_top:
                self.raise_()
            else:
                self.lower()

        # -- what it shows ------------------------------------------------------------------------------------
        def navigate(self, url: str) -> None:
            self._acted_at = time.monotonic()
            self.setUrl(QUrl(url))

        def history(self, step: int) -> None:
            self._acted_at = time.monotonic()
            (self.back if step < 0 else self.forward)()

        def media(self, **act) -> None:
            act = {k: v for k, v in act.items() if v is not None}
            self._media.update(act)
            self.page().runJavaScript("window.__bdApply && window.__bdApply(%s)" % json.dumps(act))

        def _reapply(self) -> None:
            if self._media:  # a new page: Anki's volume, pause and peek key again
                self.page().runJavaScript("window.__bdApply && window.__bdApply(%s)" % json.dumps(self._media))

        def _changed(self) -> None:
            url = self.url().toString()
            title = self.title() or ""
            if title in (url, self.url().toString(self.url().UrlFormattingOption.RemoveScheme).lstrip("/")):
                title = ""  # the address until the page has a real title
            new = {"url": url, "title": title or (self.info.get("title") if url == self.info.get("url") else "")}
            if new != self.info:
                self.info = new
                self._event("info", dict(new))

        def _event(self, kind, data) -> None:
            if self.on_event is not None and not self.closed:
                self.on_event(kind, data)

        def close_layer(self) -> None:
            if self.closed:
                return
            self.closed = True
            self.on_event = None
            try:
                self.page().runJavaScript("for (const m of document.querySelectorAll('video, audio')) m.pause();")
                self.setUrl(QUrl("about:blank"))
            except Exception:
                pass
            self.hide()
            self.setParent(None)
            self.deleteLater()

    return Layer


_Layer = None


def new_layer(parent, profile, on_event):
    global _Layer
    if _Layer is None:
        _Layer = _view_class()
    return _Layer(parent, profile, on_event)


def set_widget_pass_clicks(widget, on: bool) -> None:
    """Temporarily pass mouse events through a layer (e.g. while dragging the split divider across it)."""
    if widget is None:
        return
    from aqt.qt import Qt, QWidget
    for w in [widget, *widget.findChildren(QWidget)]:
        try:
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, bool(on))
        except Exception:
            pass


def set_pass_clicks(on: bool) -> None:
    """While you peek behind the card: clicks go through Anki's card page to the layer under it."""
    set_widget_pass_clicks(getattr(mw, "web", None), on)
