"""Backdrop's browser layer: a whole web page drawn inside Anki's own window, either right behind the card (the
review page is see-through) or beside it. Being part of Anki's window, it moves, resizes, goes full screen and
changes desktops with Anki; nothing can come between them.

It uses Anki's own browser engine, so it plays what that engine plays (YouTube-style VP9/AV1 video with Opus
sound, also behind sign-in). Pages that need H.264/AAC (much copy-protected streaming) don't play here: the
panel's "Open in your browser" hands those to the computer's browser.
"""
import json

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


def _view_class():
    from aqt.qt import QEvent, Qt, QTimer, QUrl, QWebEnginePage, QWebEngineScript, QWebEngineSettings, QWebEngineView, QWidget

    class _Page(QWebEnginePage):
        def __init__(self, profile, owner):
            super().__init__(profile, owner)
            self._owner = owner

        def javaScriptConsoleMessage(self, level, message, line, source):  # noqa: N802 - Qt's name
            if isinstance(message, str) and message.startswith(_KEY):
                self._owner._event("key", message[len(_KEY):])

        def createWindow(self, _kind):  # noqa: N802 - Qt's name
            # A link meant for a new tab or a sign-in pop-up opens right here instead.
            return self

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
            page.loadFinished.connect(lambda _ok: self._reapply())
            page.renderProcessTerminated.connect(lambda *_a: self._event("crashed", None))
            self._stack_timer = QTimer(self)
            self._stack_timer.setSingleShot(True)
            self._stack_timer.timeout.connect(self._restack)

        # -- where it sits ------------------------------------------------------------------------------------
        def event(self, ev):  # noqa: D401 - Qt's name
            timer = getattr(self, "_stack_timer", None)  # not yet there while the view is being built
            if timer is not None and ev.type() == QEvent.Type.ChildAdded:  # the engine swaps its drawing surface
                timer.start(0)
            return super().event(ev)

        def showEvent(self, ev):  # noqa: N802 - Qt's name
            super().showEvent(ev)
            self._restack()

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
            self.setUrl(QUrl(url))

        def history(self, step: int) -> None:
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
