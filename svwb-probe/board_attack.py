"""Read-only display of each side's current visible follower attack."""
import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache
import os
from pathlib import Path
import time

from PIL import Image, ImageDraw, ImageFont

import deck_reader
from subtitle_overlay import Overlay


def total_attack(field):
    if not isinstance(field, list):
        return None
    total = 0
    for unit in field:
        if not isinstance(unit, dict) or not unit.get("cardId"):
            return None
        kind = deck_reader.card_meta(unit["cardId"]).get("type")
        if kind in (2, 3):  # Amulets do not contribute attack.
            continue
        attack = unit.get("atk")
        if kind != 1 or type(attack) is not int or attack < 0:
            return None
        total += attack
    return total


@lru_cache(maxsize=6)
def badge_fonts(side):
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    return (ImageFont.truetype(str(fonts / "segoeuib.ttf"), round(side * .40)),
            ImageFont.truetype(str(fonts / "msyh.ttc"), round(side * .18)))


def badge_image(size, label, value, accent):
    scale = 3
    side = size * scale
    image = Image.new("RGBA", (side, side))
    draw = ImageDraw.Draw(image)
    number, caption = badge_fonts(side)
    width = max(scale, side // 40)
    draw.ellipse((width, width, side-width-1, side-width-1),
                 fill=(18, 22, 29, 238), outline=accent, width=width)
    draw.text((side / 2, side * .43), str(value) if value is not None else "—",
              font=number, fill="#f7f0e5", anchor="mm")
    draw.text((side / 2, side * .75), label, font=caption, fill=accent, anchor="mm")
    return image.resize((size, size), Image.Resampling.LANCZOS)


class ForegroundGame:
    def __init__(self):
        self.api = C.WinDLL("user32")
        self.api.GetForegroundWindow.restype = W.HWND
        self.api.GetWindowThreadProcessId.argtypes = (W.HWND, C.POINTER(W.DWORD))
        self.api.GetClientRect.argtypes = (W.HWND, C.POINTER(W.RECT))
        self.api.ClientToScreen.argtypes = (W.HWND, C.POINTER(W.POINT))
        self.api.IsIconic.argtypes = (W.HWND,)
        self.last_window, self.game = None, False

    def rectangle(self):
        hwnd = self.api.GetForegroundWindow()
        if not hwnd or self.api.IsIconic(hwnd):
            return None
        if hwnd != self.last_window:
            from shadow_warchess_reader import _is_game_image, pid_image
            pid = W.DWORD()
            self.api.GetWindowThreadProcessId(hwnd, C.byref(pid))
            self.last_window = hwnd
            self.game = bool(pid.value and _is_game_image(pid_image(pid.value) or ""))
        if not self.game:
            return None
        rect, origin = W.RECT(), W.POINT()
        if not self.api.GetClientRect(hwnd, C.byref(rect)) or not self.api.ClientToScreen(hwnd, C.byref(origin)):
            return None
        if rect.right < 420 or rect.bottom < 300:
            return None
        return origin.x, origin.y, rect.right, rect.bottom


class CursorInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD), ("cursor", W.HANDLE), ("point", W.POINT)]


class OverlayPointer:
    """Draw a local pointer when a game hides the Windows cursor and draws its own."""

    def __init__(self, root, game, badges, panels):
        self.root, self.game, self.badges, self.panels = root, game, badges, panels
        self.window = self.image = self.position = None
        self.api = game.api
        self.api.GetCursorInfo.argtypes = (C.POINTER(CursorInfo),)
        self.api.GetWindowRect.argtypes = (W.HWND, C.POINTER(W.RECT))
        self.job = root.after(25, self.tick)

    def covered(self, x, y):
        for (left, top, width, height), _ in self.badges.values():
            radius = width / 2
            if (x - left - radius) ** 2 + (y - top - height / 2) ** 2 <= radius ** 2:
                return True
        for panel in self.panels():
            if panel is not None and panel.winfo_viewable():
                rect = W.RECT()
                if (self.api.GetWindowRect(W.HWND(int(panel.frame(), 0)), C.byref(rect)) and
                        rect.left <= x < rect.right and rect.top <= y < rect.bottom):
                    return True
        return False

    def tick(self):
        self.job = None
        try:
            info = CursorInfo(size=C.sizeof(CursorInfo))
            if (not self.api.GetCursorInfo(C.byref(info)) or info.flags & 2 or
                    (info.flags & 1 and info.cursor) or
                    self.game.rectangle() is None or not self.covered(info.point.x, info.point.y)):
                if self.window is not None and self.window.visible:
                    self.window.hide()
                self.position = None
                return
            position = (info.point.x, info.point.y)
            if self.window is None:
                self.image = Image.new("RGBA", (19, 25))
                ImageDraw.Draw(self.image).polygon(
                    [(0, 0), (0, 19), (5, 14), (10, 23), (14, 21),
                     (9, 13), (17, 13)], fill="white", outline="#141922", width=2)
                self.window = Overlay(lambda: None, lambda *_: None, name="SvwbTrackerPointer",
                                      title="影之诗 · 鼠标指针", taskbar=False)
            if not self.window.visible:
                self.window.show(self.image, *position, locked=True)
            elif self.position != position:
                self.window.move(*position)
            self.position = position
        except (OSError, RuntimeError, ValueError, MemoryError) as exc:
            self.close()
            print("悬浮窗鼠标显示失败：%s" % exc, flush=True)
            return
        finally:
            if self.root is not None:
                self.job = self.root.after(25, self.tick)

    def close(self):
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None
        if self.window is not None:
            self.window.close()
            self.window = None
        self.root = None


class BoardAttack:
    SIDES = (("Opponent", "敌方", "#eea19a", .34), ("Player", "我方", "#e5c882", .66))

    def __init__(self, root):
        self.root = root
        self.game = ForegroundGame()
        self.enabled = False
        self.totals = None
        self.visible_totals = None
        self.job = None
        self.badges = {}
        self.layers = {}
        self.position_key = None
        self.error = None
        root.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event):
        if event.widget is self.root:
            self.close()

    def update(self, snap):
        if snap.get("in_battle"):
            source = snap.get("boardAttack")
            now = time.monotonic()
            if (isinstance(source, (list, tuple)) and len(source) == 2 and
                    all(type(value) is int and value >= 0 for value in source)):
                counts = tuple(source)
                self.visible_totals = counts, now
            elif self.visible_totals and now - self.visible_totals[1] < .22:
                counts = self.visible_totals[0]
            else:
                enemy = snap.get("enemy") or {}
                counts = total_attack(enemy.get("field")), total_attack(snap.get("field"))
            previous = self.totals
            self.totals = (counts, float(snap.get("sample_at") or 0) / 1000)
            if self.enabled and (previous is None or previous[0] != counts):
                self._paint_safely()
        else:
            self.totals = None
            self.visible_totals = None
            self.hide()

    def configure(self, enabled):
        if self.enabled == enabled:
            return
        self.enabled = enabled
        if enabled:
            self.job = self.root.after_idle(self._tick)
        else:
            if self.job is not None:
                self.root.after_cancel(self.job)
                self.job = None
            self.hide()

    def _paint_safely(self):
        try:
            self.paint()
        except (OSError, RuntimeError, ValueError, MemoryError) as exc:
            self.hide()
            if str(exc) != self.error:
                print("场攻显示失败：%s" % exc, flush=True)
                self.error = str(exc)

    def _tick(self):
        self.job = None
        if self.enabled:
            self._paint_safely()
            self.job = self.root.after(150, self._tick)

    def paint(self):
        if not self.totals or time.time() - self.totals[1] >= deck_reader.SNAPSHOT_STALE_SEC:
            self.hide()
            return
        rect = self.game.rectangle()
        counts = self.totals[0]
        if rect is None or counts == (None, None):
            self.hide()
            return
        if self.position_key == (rect, counts):
            return
        x, y, width, height = rect
        size = max(40, min(94, round(height * .078)))
        for index, ((key, label, accent, row), value) in enumerate(zip(self.SIDES, counts)):
            if self.position_key and (rect, value) == (self.position_key[0], self.position_key[1][index]):
                continue
            if key not in self.badges:
                self.badges[key] = Overlay(lambda: None, lambda *_: None,
                                           name="SvwbBoardAttack" + key,
                                           title="影之诗 · " + label + "场攻", taskbar=False)
            badge = self.badges[key]
            bounds = (x + round(width * .79) - size // 2,
                      y + round(height * row) - size // 2, size, size)
            image = badge_image(size, label, value, accent)
            badge.show(image, *bounds[:2], locked=True)
            self.layers[key] = (bounds, image)
        self.position_key = rect, counts

    def hide(self):
        for badge in self.badges.values():
            if badge.visible:
                badge.hide()
        self.layers.clear()
        self.position_key = None

    def close(self):
        self.configure(False)
        for badge in self.badges.values():
            badge.close()
        self.badges.clear()
