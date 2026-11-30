"""各窗口共用控制台的直播模式。"""
import ctypes
import json
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "dsh-shadowverse-huanjing/shots/live/overlay-settings.json"
DISPLAY = "display"
COMPOSITE = "composite"


def capture_mode(settings):
    return COMPOSITE if settings.get("streamCapture") == COMPOSITE else DISPLAY


def watch(root, change, *, composite_only=False):
    previous = None
    timer = None
    closed = False
    def refresh():
        nonlocal previous, timer
        if closed:
            return
        try:
            settings = json.loads(FILE.read_text(encoding="utf-8-sig"))
            enabled = bool(settings.get("liveMode"))
            if composite_only:
                enabled = enabled and capture_mode(settings) == COMPOSITE
        except FileNotFoundError:
            enabled = False
        except (AttributeError, ValueError, OSError):
            enabled = previous
        try:
            if enabled is not None and enabled != previous:
                change(enabled)
                previous = enabled
        finally:
            if not closed:
                timer = root.after(600, refresh)
    def stop(event=None):
        nonlocal closed, timer
        if event is not None and event.widget is not root:
            return
        closed = True
        if timer is not None:
            try:
                root.after_cancel(timer)
            except Exception:
                pass
            timer = None
    root.bind("<Destroy>", stop, add="+")
    timer = root.after_idle(refresh)
    return stop


def capture_style(window):
    from ctypes import wintypes
    u = ctypes.windll.user32
    hwnd = wintypes.HWND(int(window.frame(), 0))
    flags = u.GetWindowLongW(hwnd, -20)
    desired = (flags & ~(0x80000 | 0x80)) | 0x40000
    if flags != desired:
        u.SetWindowLongW(hwnd, -20, desired)
        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)
