"""See-through review screen (Mac), for the browser player: Anki's review page is drawn clear where the
player's browser window shows, so the browser window placed right behind Anki can be seen. Anki stays an
ordinary window (never forced on top of other apps); only its page is clear, its bars stay solid.

A window can only be see-through if it was made that way, so the first time this turns on in a session the
main window is rebuilt once (hidden, made translucent, shown again: one short flicker). After that it
switches live, both ways.

Also here: reading the on-screen order of windows (so the player can be put back right behind Anki after
another app covered it), letting clicks pass through Anki while you peek, and bringing Anki forward.
Every Mac call is guarded by the caller: if one fails, the player closes and Anki goes back to normal.
"""
import ctypes
import ctypes.util
import sys

from aqt import mw

IS_MAC = sys.platform == "darwin"

_clear = False
_prepped = False  # the main window has been rebuilt as translucent (once per session)
_container_fill = None  # the central widget's own background setting, put back when this turns off
_objc = None
_cf = None
_cg = None
_keys = {}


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


def _is_cocoa() -> bool:
    if not IS_MAC:
        return False
    try:
        from aqt.qt import QGuiApplication
        return QGuiApplication.platformName() == "cocoa"
    except Exception:
        return False


def _nswindow():
    if not _is_cocoa():
        raise RuntimeError("not running on cocoa")
    view = int(mw.winId())
    win = _send(view, "window") if view else None
    if not win:
        raise RuntimeError("no native window")
    return win


def active() -> bool:
    return _clear


def _prepare() -> None:
    """Rebuild the main window once as a see-through one (it must be made that way)."""
    from aqt.qt import Qt
    global _prepped
    if _prepped:
        return
    front = mw.app.activeWindow()  # e.g. the Browse window the player was opened from: it stays in front
    geo = mw.saveGeometry()
    st = mw.windowState()
    mw.hide()
    mw.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    handle = mw.windowHandle()
    if handle is not None:
        handle.destroy()
    mw.restoreGeometry(geo)
    if st & Qt.WindowState.WindowFullScreen:  # a full-screen desktop has nothing behind it: fill the screen instead
        st = (st & ~Qt.WindowState.WindowFullScreen) | Qt.WindowState.WindowMaximized
    mw.setWindowState(st)
    mw.show()
    mw.raise_()
    mw.activateWindow()
    if front is not None and front is not mw and front.isVisible():
        front.raise_()
        front.activateWindow()
    _prepped = True


def full_screen() -> bool:
    """True while Anki's window is on macOS's full-screen desktop (or still sliding off it)."""
    if mw.isFullScreen():
        return True
    if not IS_MAC:
        return False
    try:
        return bool(_send(_nswindow(), "styleMask", res=ctypes.c_ulong) & (1 << 14))
    except Exception:
        return False


def reclear() -> None:
    """Draw the review page clear again (Anki and themes such as Onigiri paint its background on every
    screen change). Called after each page is drawn, never on a timer."""
    if not _clear:
        return
    from aqt.qt import QColor
    try:
        page = mw.web.page()
        if page.backgroundColor().alpha() != 0:
            page.setBackgroundColor(QColor(0, 0, 0, 0))
        box = mw.web.parentWidget()
        if box is not None and box.autoFillBackground():
            box.setAutoFillBackground(False)
    except Exception:
        pass


def set_clear(on: bool) -> None:
    """Turn the see-through review page on or off. Raises if the Mac calls fail (the caller turns it off)."""
    global _clear, _container_fill
    from aqt.qt import QColor
    if not IS_MAC or on == _clear:
        return
    if on:
        _prepare()
        _clear = True
        box = mw.web.parentWidget()
        if box is not None:
            if _container_fill is None:
                _container_fill = box.autoFillBackground()
            box.setAutoFillBackground(False)
            box.update()
        mw.web.page().setBackgroundColor(QColor(0, 0, 0, 0))
        win = _nswindow()
        _send(win, "setOpaque:", False, res=None, types=(ctypes.c_bool,))
        clear = _send(_objc_lib().objc_getClass(b"NSColor"), "clearColor")
        _send(win, "setBackgroundColor:", clear, res=None, types=(ctypes.c_void_p,))
        return
    _clear = False
    ignore_mouse(False)
    try:
        from aqt import colors
        from aqt.theme import theme_manager
        canvas = theme_manager.qcolor(colors.CANVAS)
    except Exception:
        canvas = QColor(44, 44, 44)
    mw.web.page().setBackgroundColor(canvas)
    box = mw.web.parentWidget()
    if box is not None:
        box.setAutoFillBackground(True if _container_fill is None else _container_fill)
        box.update()
    if _prepped:
        win = _nswindow()
        _send(win, "setOpaque:", True, res=None, types=(ctypes.c_bool,))
        bg = _send(_objc_lib().objc_getClass(b"NSColor"), "windowBackgroundColor")
        _send(win, "setBackgroundColor:", bg, res=None, types=(ctypes.c_void_p,))


def ignore_mouse(on: bool) -> None:
    """While you peek: clicks go through Anki's window to the show behind it."""
    if not (IS_MAC and _prepped):
        return
    try:
        _send(_nswindow(), "setIgnoresMouseEvents:", bool(on), res=None, types=(ctypes.c_bool,))
    except Exception:
        pass


def allow_on_fullscreen_space(widget) -> None:
    """Configure a Backdrop QDialog's underlying macOS QNSPanel as a non-activating floating auxiliary panel
    so showing/focusing it over a native Full-Screen Space never yanks macOS to Desktop 1.
    """
    if not _is_cocoa() or widget is None:
        return
    try:
        from aqt.qt import Qt
        widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        view = int(widget.winId())
        nswin = _send(view, "window") if view else None
        if not nswin:
            return
        cur = _send(nswin, "collectionBehavior", res=ctypes.c_ulong)
        # Clear MoveToActiveSpace (1<<1) and FullScreenPrimary (1<<7);
        # set CanJoinAllSpaces (1<<0) | FullScreenAuxiliary (1<<8).
        want = (cur & ~((1 << 1) | (1 << 7))) | (1 << 0) | (1 << 8)
        if want != cur:
            _send(nswin, "setCollectionBehavior:", want, res=None, types=(ctypes.c_ulong,))
        sel_fp = _objc_lib().sel_registerName(b"setFloatingPanel:")
        if _send(nswin, "respondsToSelector:", sel_fp, res=ctypes.c_bool, types=(ctypes.c_void_p,)):
            sm = _send(nswin, "styleMask", res=ctypes.c_ulong)
            if not (sm & (1 << 7)):  # NSWindowStyleMaskNonactivatingPanel
                _send(nswin, "setStyleMask:", sm | (1 << 7), res=None, types=(ctypes.c_ulong,))
            _send(nswin, "setFloatingPanel:", True, res=None, types=(ctypes.c_bool,))
            _send(nswin, "setHidesOnDeactivate:", True, res=None, types=(ctypes.c_bool,))
    except Exception:
        pass


def present_dialog(widget) -> None:
    """Show and focus a Backdrop dialog without triggering a macOS Space switch."""
    if widget is None:
        return
    if _is_cocoa():
        allow_on_fullscreen_space(widget)
        widget.show()
        try:
            view = int(widget.winId())
            nswin = _send(view, "window") if view else None
            if nswin:
                _send(nswin, "orderFront:", None, res=None, types=(ctypes.c_void_p,))
                _send(nswin, "makeKeyWindow", res=None)
                return
        except Exception:
            pass
    widget.show()
    widget.raise_()
    widget.activateWindow()


def bring_anki_forward() -> None:
    """Make Anki the active app with its main window in front."""
    try:
        if IS_MAC:
            app = _send(_objc_lib().objc_getClass(b"NSApplication"), "sharedApplication")
            _send(app, "activateIgnoringOtherApps:", True, res=None, types=(ctypes.c_bool,))
        mw.raise_()
        mw.activateWindow()
    except Exception:
        pass


# -- the on-screen order of windows (CoreGraphics; reading it needs no permission) ------------------------------
def _cg_libs():
    global _cf, _cg
    if _cg is None:
        cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
        cg = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics"))
        cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        for k in ("kCGWindowLayer", "kCGWindowOwnerPID", "kCGWindowNumber", "kCGWindowBounds", "X", "Y", "Width",
                  "Height"):
            _keys[k] = cf.CFStringCreateWithCString(None, k.encode(), 0x08000100)
        _cf, _cg = cf, cg
    return _cf, _cg


def _num(d, key: str, double: bool = False):
    cf, _ = _cg_libs()
    v = cf.CFDictionaryGetValue(d, _keys[key])
    if not v:
        return 0
    out = ctypes.c_double(0) if double else ctypes.c_int64(0)
    cf.CFNumberGetValue(v, 13 if double else 4, ctypes.byref(out))  # kCFNumberDoubleType / SInt64
    return out.value


def window_order() -> list:
    """On-screen normal windows, front to back: (owner pid, window number, (x, y, w, h))."""
    cf, cg = _cg_libs()
    arr = cg.CGWindowListCopyWindowInfo(1 | 16, 0)  # on screen only, no desktop
    out = []
    if not arr:
        return out  # the system gave no list (it can, briefly): reading it would crash Anki
    try:
        for i in range(cf.CFArrayGetCount(arr)):
            d = cf.CFArrayGetValueAtIndex(arr, i)
            if _num(d, "kCGWindowLayer") != 0:
                continue
            b = cf.CFDictionaryGetValue(d, _keys["kCGWindowBounds"])
            rect = tuple(_num(b, k, True) for k in ("X", "Y", "Width", "Height")) if b else (0, 0, 0, 0)
            out.append((_num(d, "kCGWindowOwnerPID"), _num(d, "kCGWindowNumber"), rect))
    finally:
        cf.CFRelease(arr)
    return out


def anki_window_number() -> int:
    return int(_send(_nswindow(), "windowNumber", res=ctypes.c_long))


def _overlap(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def covered_between(order: list, anki_win: int, player_pid: int) -> bool:
    """True if a window of another app sits between Anki's window and the player's window and overlaps the
    player (so Anki's clear area would show that app instead of the show)."""
    seen_anki = False
    player = None
    between = []
    for pid, num, rect in order:
        if num == anki_win:
            seen_anki = True
            continue
        if not seen_anki:
            continue
        if pid == player_pid:
            player = rect
            break
        between.append((pid, rect))
    if not seen_anki or player is None:
        return seen_anki  # the player isn't on screen behind Anki at all
    import os
    me = os.getpid()
    return any(pid != me and r[2] > 40 and r[3] > 40 and _overlap(r, player) for pid, r in between)
