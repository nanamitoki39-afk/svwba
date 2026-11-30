"""Optional Windows registered shortcuts; messages are delivered on the Tk thread."""
import ctypes
from ctypes import wintypes as W
from queue import SimpleQueue
from threading import Event, Thread

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012


class Hotkeys:
    def __init__(self, bindings):
        self.events = SimpleQueue()
        self.ready = Event()
        self.bindings = dict(bindings)
        self.unavailable = []
        self.thread_id = None
        self.stopping = Event()
        self.thread = Thread(target=self._listen, daemon=True)
        self.thread.start()

    def _listen(self):
        u = ctypes.windll.user32
        msg = W.MSG()
        registered = {}
        try:
            u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
            for id_, (chord, action) in enumerate(self.bindings.items(), 1):
                modifier, key = chord.rsplit("+", 1)
                vk = ord(key) if len(key) == 1 else 0x6F + int(key[1:])
                flags = {"Alt": 1, "Ctrl": 2, "Ctrl+Alt": 3}[modifier]
                if u.RegisterHotKey(None, id_, flags | 0x4000, vk):
                    registered[id_] = action
                else:
                    self.unavailable.append(chord)
            self.ready.set()
            while not self.stopping.is_set() and u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam in registered:
                    self.events.put(registered[msg.wParam])
        finally:
            for id_ in registered:
                u.UnregisterHotKey(None, id_)
            self.ready.set()

    def close(self):
        self.stopping.set()
        if self.thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
        self.thread.join(timeout=1)

