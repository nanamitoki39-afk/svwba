"""Composite assistant-owned windows in desktop coordinates for one OBS source."""
import ctypes as C
from ctypes import wintypes as W
import os
from queue import Empty, SimpleQueue
import sys
import threading
import tkinter as tk

from PIL import Image, ImageChops, ImageTk

TITLE = '影之诗 · 直播合成'
KEY = '#ff00ff'


def _api():
    user = C.WinDLL('user32')
    args = {
        'FindWindowExW': ((W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR), W.HWND),
        'GetWindowThreadProcessId': ((W.HWND, C.POINTER(W.DWORD)), W.DWORD),
        'IsWindowVisible': ((W.HWND,), W.BOOL),
        'IsIconic': ((W.HWND,), W.BOOL),
        'GetClientRect': ((W.HWND, C.POINTER(W.RECT)), W.BOOL),
        'ClientToScreen': ((W.HWND, C.POINTER(W.POINT)), W.BOOL),
        'PrintWindow': ((W.HWND, W.HDC, W.UINT), W.BOOL),
    }
    for name, (parameters, result) in args.items():
        method = getattr(user, name)
        method.argtypes, method.restype = parameters, result
    return user


def _owns_window(user, hwnd, pid):
    owner = W.DWORD()
    return bool(hwnd and user.GetWindowThreadProcessId(hwnd, C.byref(owner)) and owner.value == pid)


def _rect(user, hwnd):
    point, rect = W.POINT(), W.RECT()
    if user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd):
        if user.GetClientRect(hwnd, C.byref(rect)) and user.ClientToScreen(hwnd, C.byref(point)):
            return point.x, point.y, rect.right, rect.bottom
    return None


def _read_window(user, hwnd, width, height):
    from subtitle_bitmap import BitmapInfo

    gdi = C.WinDLL('gdi32')
    gdi.CreateCompatibleDC.argtypes, gdi.CreateCompatibleDC.restype = (W.HDC,), W.HDC
    gdi.CreateDIBSection.argtypes = (W.HDC, C.POINTER(BitmapInfo), W.UINT,
                                   C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
    gdi.CreateDIBSection.restype = W.HBITMAP
    gdi.SelectObject.argtypes, gdi.SelectObject.restype = (W.HDC, W.HGDIOBJ), W.HGDIOBJ
    gdi.DeleteObject.argtypes = (W.HGDIOBJ,)
    gdi.DeleteDC.argtypes = (W.HDC,)
    if not (0 < width <= 4000 and 0 < height <= 2400):
        return None
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        return None
    bitmap = old = None
    try:
        info = BitmapInfo()
        info.size, info.width, info.height, info.planes, info.bits = 40, width, -height, 1, 32
        bits = C.c_void_p()
        bitmap = gdi.CreateDIBSection(dc, C.byref(info), 0, C.byref(bits), None, 0)
        if not bitmap or not bits:
            return None
        old = gdi.SelectObject(dc, bitmap)
        if old and user.PrintWindow(hwnd, dc, 3):  # Client area, including child content.
            data = C.string_at(bits, width * height * 4)
            return Image.frombytes('RGB', (width, height), data, 'raw', 'BGRX')
        return None
    finally:
        if old:
            gdi.SelectObject(dc, old)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def _pet_alpha(image):
    """Remove the exact key of the pet's existing capture mirror before resizing."""
    diff = ImageChops.difference(image, Image.new('RGB', image.size, (1, 2, 3)))
    r, g, b = diff.split()
    image.putalpha(ImageChops.lighter(ImageChops.lighter(r, g), b).point([0] + [255]*255))
    return image


def compose(size, desktop, layers):
    canvas = Image.new('RGB', size, KEY)
    sx, sy, sw, sh = desktop
    for (x, y, w, h), image in layers:
        x1, y1 = round((x-sx)*size[0]/sw), round((y-sy)*size[1]/sh)
        x2, y2 = round((x+w-sx)*size[0]/sw), round((y+h-sy)*size[1]/sh)
        if x2 <= x1 or y2 <= y1 or x2 <= 0 or y2 <= 0 or x1 >= size[0] or y1 >= size[1]:
            continue
        image = image.resize((x2-x1, y2-y1), Image.Resampling.BILINEAR)
        canvas.paste(image, (x1, y1), image if image.mode == 'RGBA' else None)
    return canvas


def _pet_layer(user, pid):
    def find_owned(title):
        hwnd = None
        while True:
            hwnd = user.FindWindowExW(None, hwnd, None, title)
            if not hwnd or _owns_window(user, hwnd, pid):
                return hwnd

    original = find_owned('影之诗 · 宠物')
    mirror = find_owned('影之诗 · 宠物和气泡')
    if not original or not mirror:
        return None
    pet_rect, mirror_rect = _rect(user, original), _rect(user, mirror)
    if pet_rect and mirror_rect:
        image = _read_window(user, mirror, *mirror_rect[2:])
        if image is not None:
            return pet_rect, _pet_alpha(image)
    return None


def _render(user, size, desktop, layers, pet_pid, caption, results):
    try:
        if pet_pid:
            pet = _pet_layer(user, pet_pid)
            if pet is not None:
                layers.append(pet)
        if caption is not None:
            layers.append(caption)
        results.put(compose(size, desktop, layers))
    except (OSError, ValueError) as exc:
        results.put(exc)


class StreamOutput:
    def __init__(self, root, pet_pid, chat_window=lambda: None):
        self.root, self.pet_pid = root, pet_pid
        self.chat_window = chat_window
        self.user = _api()
        desktop = tuple(self.user.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        if min(desktop[2:]) <= 0:
            desktop = (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
        self.desktop = desktop
        factor = min(1, 1280/desktop[2], 720/desktop[3],
                     (root.winfo_screenwidth()-40)/desktop[2], (root.winfo_screenheight()-90)/desktop[3])
        self.size = tuple(max(1, round(n*factor)) for n in desktop[2:])
        self.results = SimpleQueue()
        self.worker = None
        self.photo = None
        self.job = None
        self.window = tk.Toplevel(root)
        self.window.title(TITLE)
        self.window.resizable(False, False)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Destroy>', self._destroyed, add='+')
        self.canvas = tk.Canvas(self.window, width=self.size[0], height=self.size[1],
                                bg=KEY, bd=0, highlightthickness=0)
        self.canvas.pack()
        self.frame = self.canvas.create_image(0, 0, anchor='nw')
        self.job = root.after(0, self._tick)

    def _tick(self):
        self.job = self.root.after(100, self._tick)
        try:
            result = self.results.get_nowait()
        except Empty:
            pass
        else:
            if isinstance(result, Image.Image):
                self.photo = ImageTk.PhotoImage(result, master=self.window)
                self.canvas.itemconfigure(self.frame, image=self.photo)
            else:
                print('直播合成失败：%s' % result)
        if self.worker is not None and self.worker.is_alive():
            return
        tracker_module = sys.modules.get('deck_tracker')
        tracker = tracker_module._OPEN[0] if tracker_module else None
        layers = []
        widgets = [self.chat_window()]
        if tracker is not None:
            attack = getattr(tracker, "board_attack", None)
            if attack is not None:
                layers.extend(attack.layers.values())
            widgets.extend((tracker.root, getattr(tracker, "_public_win", None), tracker.card_art.tip))
        for widget in widgets:
            if widget is not None and widget.winfo_exists() and widget.winfo_viewable():
                hwnd = int(widget.frame(), 0)
                rect = _rect(self.user, hwnd)
                if rect:
                    # WM_PRINT for Tk windows must stay on their owning UI thread.
                    image = _read_window(self.user, hwnd, *rect[2:])
                    if image is not None:
                        layers.append((rect, image))
        pet_pid = self.pet_pid()
        if pet_pid == os.getpid():
            pet = _pet_layer(self.user, pet_pid)
            if pet is not None:
                layers.append(pet)
            pet_pid = None
        subtitle_module = sys.modules.get('subtitle_source')
        subtitle = subtitle_module._find_subtitle_window() if subtitle_module else None
        caption = None
        if subtitle is not None and subtitle.overlay.visible:
            image = getattr(subtitle.overlay, 'capture_image', None)
            rect = subtitle.overlay.rectangle()
            if rect and image is not None:
                caption = (rect, image)
        self.worker = threading.Thread(target=_render, daemon=True, name='stream-composite',
            args=(self.user, self.size, self.desktop, layers, pet_pid, caption, self.results))
        self.worker.start()

    def _destroyed(self, event):
        if event.widget is self.window and self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None
            self.photo = None

    def close(self):
        if self.window.winfo_exists():
            self.window.destroy()
