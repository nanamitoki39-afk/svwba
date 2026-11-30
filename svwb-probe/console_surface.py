"""Paint the animated console in one Windows bitmap while keeping Tk input."""
import ctypes as C
from ctypes import wintypes as W
from weakref import WeakValueDictionary

from subtitle_bitmap import BitmapInfo


class Paint(C.Structure):
    _fields_ = [("dc", W.HDC), ("erase", W.BOOL), ("rect", W.RECT),
                ("restore", W.BOOL), ("update", W.BOOL), ("reserved", W.BYTE * 32)]


_windows = WeakValueDictionary()
_user = C.windll.user32
_gdi = C.windll.gdi32
_controls = C.windll.comctl32
_Subclass = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM,
                         C.c_size_t, C.c_size_t)
_controls.DefSubclassProc.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_controls.DefSubclassProc.restype = C.c_ssize_t
_controls.SetWindowSubclass.argtypes = (W.HWND, _Subclass, C.c_size_t, C.c_size_t)
_controls.SetWindowSubclass.restype = W.BOOL
_controls.RemoveWindowSubclass.argtypes = (W.HWND, _Subclass, C.c_size_t)
_user.BeginPaint.argtypes = (W.HWND, C.POINTER(Paint))
_user.BeginPaint.restype = W.HDC
_user.EndPaint.argtypes = (W.HWND, C.POINTER(Paint))
_user.InvalidateRect.argtypes = (W.HWND, C.POINTER(W.RECT), W.BOOL)
_user.UpdateWindow.argtypes = (W.HWND,)
_user.IsWindowVisible.argtypes = (W.HWND,)
_user.IsWindowVisible.restype = W.BOOL
_user.PostMessageW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)
_FRAME_READY = 0x8000 + 42
_gdi.SetDIBitsToDevice.argtypes = (W.HDC, C.c_int, C.c_int, W.DWORD, W.DWORD,
                                  C.c_int, C.c_int, W.UINT, W.UINT, C.c_char_p,
                                  C.POINTER(BitmapInfo), W.UINT)


@_Subclass
def _window_proc(hwnd, message, wparam, lparam, _subclass, _data):
    if message == 0x0084:  # WM_NCHITTEST -> HTTRANSPARENT
        return -1
    if message == 0x0082:  # WM_NCDESTROY
        _windows.pop(hwnd, None)
        _controls.RemoveWindowSubclass(hwnd, _window_proc, 1)
    elif message == _FRAME_READY:
        surface = _windows.get(hwnd)
        if surface is not None:
            surface.notified = False
            surface.on_frame()
        return 0
    elif message in (0x000F, 0x0014):  # WM_PAINT, WM_ERASEBKGND
        surface = _windows.get(hwnd)
        if surface is not None and surface.pixels is not None:
            if message == 0x0014:
                return 1
            paint = Paint()
            dc = _user.BeginPaint(hwnd, C.byref(paint))
            try:
                if dc:
                    width, height = surface.size
                    _gdi.SetDIBitsToDevice(dc, 0, 0, width, height, 0, 0, 0, height,
                                          surface.pixels, C.byref(surface.info), 0)
            finally:
                _user.EndPaint(hwnd, C.byref(paint))
            return 0
    return _controls.DefSubclassProc(hwnd, message, wparam, lparam)


class ConsoleSurface:
    def __init__(self, widget, on_frame):
        self.hwnd = widget.winfo_id()
        self.on_frame = on_frame
        self.notified = False
        self.pixels = None
        self.size = None
        self.info = BitmapInfo()
        self.info.size, self.info.planes, self.info.bits = 40, 1, 32
        if not _controls.SetWindowSubclass(self.hwnd, _window_proc, 1, 0):
            raise OSError("Could not initialize the animated console surface")
        _windows[self.hwnd] = self

    def notify(self):
        if not self.notified:
            self.notified = True
            if not _user.PostMessageW(self.hwnd, _FRAME_READY, 0, 0):
                self.notified = False

    def visible(self):
        return bool(_user.IsWindowVisible(self.hwnd))

    def present(self, size, pixels, *, immediate=True):
        if self.size != size:
            self.size = size
            self.info.width, self.info.height = size[0], -size[1]
        self.pixels = pixels
        _user.InvalidateRect(self.hwnd, None, False)
        if immediate:
            _user.UpdateWindow(self.hwnd)
