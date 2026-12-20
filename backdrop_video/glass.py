"""Glass mode: Anki's main window turns see-through, so a show playing in another app (Safari, a
streaming app) shows behind the cards, and Anki stays on top of it.

Mac: real per-pixel transparency. A window can only be see-through if it was made that way, so the
first time Glass turns on in a session the main window is rebuilt once (hidden, made translucent,
shown again: one short flicker). After that it switches live, both ways. Anki's own pages are drawn
clear (the card keeps its plate), and Anki's windows float above other apps (its other windows float too,
so none is hidden behind the main one).
Elsewhere: the whole window fades instead (Background slider = how solid) and stays on top.

Everything here is guarded: if any step fails, Glass mode turns itself off for the session and the
window goes back to normal.
"""
import ctypes
import ctypes.util
import sys

from aqt import mw

IS_MAC = sys.platform == "darwin"
FLOATING_LEVEL = 3  # NSFloatingWindowLevel: above normal app windows, below menus and alerts
NORMAL_LEVEL = 0
# Pages that aren't Backdrop's own (Backdrop draws its tint itself on the review and deck-overview pages).
OTHER_PAGES = {"TopToolbar", "BottomToolbar", "ReviewerBottomBar", "OverviewBottomBar", "DeckBrowserBottomBar",
               "DeckBrowser"}
STYLE_ID = "bd-glass-css"

_on = False
_bg = 0
_prepped = False  # the main window has been rebuilt as translucent (once per session)
_broken = False  # something failed: Glass stays off until Anki restarts
_watching = False  # focus changes move the window between floating and normal
_container_fill = None  # the central widget's own background setting, put back when Glass turns off
_keeper = None  # timer: themes (Onigiri) paint Anki's page background solid again on screen changes
_state_filter = None
_objc = None


def _objc_lib():
    global _objc
    if _objc is None:
        _objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        _objc.sel_registerName.restype = ctypes.c_void_p
        _objc.objc_getClass.restype = ctypes.c_void_p
    return _objc


def _send(obj, sel: str, *args, res=ctypes.c_void_p, types=()):
    lib = _objc_lib()
    fn = ctypes.CFUNCTYPE(res, ctypes.c_void_p, ctypes.c_void_p, *types)(("objc_msgSend", lib))
    return fn(obj, lib.sel_registerName(sel.encode()), *args)


def _nswindow():
    view = int(mw.winId())
    win = _send(view, "window") if view else None
    if not win:
        raise RuntimeError("no native window")
    return win


def _set_level(level: int) -> None:
    _send(_nswindow(), "setLevel:", level, res=None, types=(ctypes.c_long,))


def _window_level(qwindow, level: int) -> None:
    """Move one of Anki's other windows between normal and floating. Menus, popups and alerts sit higher
    already and are left alone."""
    view = int(qwindow.winId()) if qwindow is not None else 0
    win = _send(view, "window") if view else None
    if not win:
        return
    now = _send(win, "level", res=ctypes.c_long)
    if (level == FLOATING_LEVEL and now < FLOATING_LEVEL) or (level == NORMAL_LEVEL and now == FLOATING_LEVEL):
        _send(win, "setLevel:", level, res=None, types=(ctypes.c_long,))


def _other_windows() -> list:
    out = []
    for w in mw.app.topLevelWidgets():
        try:
            if w is not mw and w.isVisible() and w.isWindow() and w.windowHandle() is not None:
                out.append(w.windowHandle())
        except Exception:
            pass
    return out


def _webs() -> list:
    return [w for w in (getattr(mw, "toolbarWeb", None), getattr(mw, "web", None), getattr(mw, "bottomWeb", None))
            if w is not None]


def _canvas_rgb() -> str:
    try:
        from aqt import colors
        from aqt.theme import theme_manager
        c = theme_manager.qcolor(colors.CANVAS)
        return f"{c.red()}, {c.green()}, {c.blue()}"
    except Exception:
        return "44, 44, 44"


def page_css(bg: int) -> str:
    """For Anki's own pages (toolbar, bottom bar, deck list): the page background at the Background setting."""
    a = max(0, min(100, int(bg))) / 100
    # :not(#_) adds an id's weight, so this beats themes (Onigiri) that paint these with !important too.
    return (f"html:not(#_):not(#_){{background:rgba({_canvas_rgb()},{a:.2f}) !important;background-image:none !important}}"
            "html:not(#_) body:not(#_),html:not(#_) #outer:not(#_)"
            "{background:transparent !important;background-image:none !important}")


def _style_js(css) -> str:
    if css is None:
        return f"(()=>{{const s=document.getElementById('{STYLE_ID}');if(s)s.remove();}})()"
    return ("(()=>{let s=document.getElementById('%s');if(!s){s=document.createElement('style');s.id='%s';"
            "(document.head||document.documentElement).appendChild(s);}s.textContent=%s;})()"
            % (STYLE_ID, STYLE_ID, _js_str(css)))


def _js_str(s: str) -> str:
    import json
    return json.dumps(s).replace("</", "<\\/")


def head_html(context) -> str:
    """Added to Anki's other pages as they are drawn, while Glass is on (empty otherwise)."""
    if not (_on and IS_MAC) or type(context).__name__ not in OTHER_PAGES:
        return ""
    return f"<style id='{STYLE_ID}'>{page_css(_bg)}</style>"


def active() -> bool:
    return _on


def available() -> bool:
    return not _broken


def _prepare() -> None:
    """Rebuild the main window once as a see-through one (it must be made that way)."""
    from aqt.qt import QColor, Qt  # noqa: F401 - imported here so plain-Python tests can load this file
    global _prepped
    if _prepped:
        return
    front = mw.app.activeWindow()  # e.g. the Settings window Glass was turned on from: it stays in front
    geo = mw.saveGeometry()
    st = mw.windowState()
    mw.hide()
    mw.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    handle = mw.windowHandle()
    if handle is not None:
        handle.destroy()
    mw.restoreGeometry(geo)
    mw.setWindowState(st & ~Qt.WindowState.WindowFullScreen)  # a full-screen space has nothing behind it
    mw.show()
    mw.raise_()
    mw.activateWindow()
    if front is not None and front is not mw and front.isVisible():
        front.raise_()
        front.activateWindow()
    _prepped = True


def _on_focus_window(win) -> None:
    """Anki floats above other apps. Its other windows (Settings, Browse, Add) float too as they come
    forward, so none of them ends up hidden behind the main window."""
    if not (_on and IS_MAC):
        return
    try:
        _set_level(FLOATING_LEVEL)
        if win is not None and win is not mw.windowHandle():
            _window_level(win, FLOATING_LEVEL)
    except Exception:
        pass


def keep_clear() -> None:
    """Draw Anki's pages clear again if something (a theme add-on, a screen change) painted them solid."""
    if not (_on and IS_MAC):
        return
    try:
        for w in _webs():
            page = w.page()
            if page.backgroundColor().alpha() != 0:
                from aqt.qt import QColor
                page.setBackgroundColor(QColor(0, 0, 0, 0))
        box = mw.web.parentWidget()
        if box is not None and box.autoFillBackground():
            box.setAutoFillBackground(False)
    except Exception:
        pass


def _start_keeper(on: bool) -> None:
    global _keeper
    if on and _keeper is None:
        from aqt.qt import QTimer
        _keeper = QTimer(mw)
        _keeper.timeout.connect(keep_clear)
        _keeper.start(1000)
    elif not on and _keeper is not None:
        _keeper.stop()
        _keeper = None


def _leave_full_screen() -> None:
    """macOS gives a full-screen window its own desktop, with nothing behind it to see through to.
    In Glass, Anki's full-screen switch fills the screen in place instead."""
    if not (_on and IS_MAC and mw.isFullScreen()):
        return
    from aqt.qt import Qt
    mw.setWindowState((mw.windowState() & ~Qt.WindowState.WindowFullScreen) | Qt.WindowState.WindowMaximized)
    mw.progress.single_shot(900, _float_again, False)  # leaving full screen can drop the window to normal level
    try:
        from aqt.utils import tooltip
        tooltip("Glass mode keeps Anki on the same desktop as your show, so it fills the screen instead of going full screen.", period=4000)
    except Exception:
        pass


def _float_again() -> None:
    if not (_on and IS_MAC):
        return
    try:
        _set_level(FLOATING_LEVEL)
    except Exception:
        pass


def _watch_focus() -> None:
    global _watching, _state_filter
    if _watching:
        return
    mw.app.focusWindowChanged.connect(_on_focus_window)
    from aqt.qt import QEvent, QObject

    class _StateFilter(QObject):
        def eventFilter(self, obj, event):  # noqa: N802 - Qt's name
            if event.type() == QEvent.Type.WindowStateChange and _on:
                mw.progress.single_shot(0, _leave_full_screen, False)
            return False

    _state_filter = _StateFilter(mw)
    mw.installEventFilter(_state_filter)
    _watching = True


def _mac_on(bg: int) -> None:
    from aqt.qt import QColor, Qt  # noqa: F401 - imported here so plain-Python tests can load this file
    global _container_fill
    _prepare()
    box = mw.web.parentWidget()
    if box is not None:
        if _container_fill is None:
            _container_fill = box.autoFillBackground()
        box.setAutoFillBackground(False)
        box.update()
    for w in _webs():
        w.page().setBackgroundColor(QColor(0, 0, 0, 0))
    css = page_css(bg)
    for w in (getattr(mw, "toolbarWeb", None), getattr(mw, "bottomWeb", None)):
        if w is not None:
            w.eval(_style_js(css))
    if mw.state == "deckBrowser":
        mw.web.eval(_style_js(css))
    win = _nswindow()
    _send(win, "setOpaque:", False, res=None, types=(ctypes.c_bool,))
    clear = _send(_objc_lib().objc_getClass(b"NSColor"), "clearColor")
    _send(win, "setBackgroundColor:", clear, res=None, types=(ctypes.c_void_p,))
    _watch_focus()
    _start_keeper(True)
    _set_level(FLOATING_LEVEL)
    _leave_full_screen()
    for w in _other_windows():
        _window_level(w, FLOATING_LEVEL)


def _mac_off() -> None:
    from aqt.qt import QColor, Qt  # noqa: F401 - imported here so plain-Python tests can load this file
    _start_keeper(False)
    try:
        from aqt import colors
        from aqt.theme import theme_manager
        canvas = theme_manager.qcolor(colors.CANVAS)
    except Exception:
        canvas = QColor(44, 44, 44)
    for w in _webs():
        w.page().setBackgroundColor(canvas)
        w.eval(_style_js(None))
    box = mw.web.parentWidget()
    if box is not None:
        box.setAutoFillBackground(True if _container_fill is None else _container_fill)
        box.update()
    if _prepped:
        win = _nswindow()
        _send(win, "setOpaque:", True, res=None, types=(ctypes.c_bool,))
        bg = _send(_objc_lib().objc_getClass(b"NSColor"), "windowBackgroundColor")
        _send(win, "setBackgroundColor:", bg, res=None, types=(ctypes.c_void_p,))
        _set_level(NORMAL_LEVEL)
        for w in _other_windows():
            _window_level(w, NORMAL_LEVEL)
    toolbar = getattr(mw, "toolbar", None)
    if toolbar is not None and hasattr(toolbar, "redraw"):
        mw.progress.single_shot(150, toolbar.redraw, False)  # its page can keep the clear background until redrawn


def _fade(on: bool, bg: int) -> None:
    """Not a Mac: the whole window fades (Background = how solid) and stays on top."""
    from aqt.qt import QColor, Qt  # noqa: F401 - imported here so plain-Python tests can load this file
    mw.setWindowOpacity(0.35 + 0.65 * max(0, min(100, bg)) / 100 if on else 1.0)
    if bool(mw.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) != on:
        mw.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        mw.show()


def apply(on: bool, bg: int) -> bool:
    """Turn Glass on/off or change its Background. Returns whether Glass is on afterwards."""
    global _on, _bg, _broken
    on = bool(on) and not _broken
    bg = max(0, min(100, int(bg)))
    if on == _on and bg == _bg:
        return _on
    was = _on
    _on, _bg = on, bg
    try:
        if IS_MAC:
            if on:
                _mac_on(bg)
            elif was:
                _mac_off()
        else:
            _fade(on, bg)
    except Exception as e:  # noqa: BLE001 - never leave Anki half see-through
        _broken = True
        _on = False
        print(f"Backdrop: Glass mode failed and is off until Anki restarts: {e!r}")
        try:
            if IS_MAC:
                _mac_off()
            else:
                _fade(False, 100)
        except Exception:
            pass
    return _on


def reapply() -> None:
    """After a theme change Anki repaints its pages' backgrounds: draw them clear again."""
    if not _on:
        return
    on, bg = _on, _bg
    globals()["_on"] = False
    apply(on, bg)
