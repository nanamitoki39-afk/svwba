#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
影之诗 · 记牌器窗口（2026-10-21）

Firestone 式：列出你的卡组，标出还没抽到的牌。
数据来自 `deck_reader.snapshot()`；未校准/未对战时显示「未在对战中」。
只读；不读对手手牌/牌库。
"""
import os
import sys
import time

import ctypes
import ui_dpi
ui_dpi.enable()
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tkinter as tk

BG = "#12161d"
BG2 = "#171c25"
FG = "#efe9dc"
GOLD = "#c9a86a"
GOLD2 = "#b6a075"
DIM = "#9aa7a0"
RULE = "#414b59"
RED = "#c07b6b"
GREEN = "#6fbf73"

POLL_ACTIVE_MS = 15
POLL_IDLE_MS = 100
_OPEN = [None]

CARD_DISPLAY_FIELDS = (
    "in_battle", "deck_source", "deck_name", "rows", "deckCount", "remaining",
    "handReady", "mulliganDone", "handStale", "hand", "playedFromHand", "returned",
    "opponentPublicHandReady", "opponentPublicHand", "opponentPublicHandUncertain",
    "opponentPublicHandUncertainLimit", "overdraw_cards",
)


WINDOW_SETTINGS = os.path.join(HERE, "logs", "tracker-window.json")


def window_settings():
    import json
    import io
    defaults = dict(width=400, height=460, font=9, auto=True, locked=False,
                    show_public=True, show_played=True, show_lore=False, show_board_attack=True)
    try:
        with io.open(WINDOW_SETTINGS, encoding="utf-8") as fh:
            data = json.load(fh)
        for key, low, high in (("width", 260, 900), ("height", 200, 1080), ("font", 7, 20)):
            defaults[key] = max(low, min(high, int(data.get(key, defaults[key]))))
        defaults["show_lore"] = data.get("show_lore", False) is True
        defaults["locked"] = data.get("locked") is True
        defaults["auto"] = data.get("auto", True) is True
        for key in ("show_public", "show_played", "show_board_attack"):
            defaults[key] = data.get(key, True) is True
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return defaults


def _font(size, bold=False):
    import tkinter.font as tkfont
    return tkfont.Font(family="Microsoft YaHei UI", size=size,
                       weight="bold" if bold else "normal")


def _set_label_text(label, text):
    if label.cget("text") != text:
        label.configure(text=text)


def _card_name(cid):
    """卡名查询：先查影之诗卡表（8 位 id），再退回幻境卡库，最后 #id。"""
    try:
        import deck_reader
        v = deck_reader.card_name(cid)
        if v:
            return v
    except Exception:
        pass
    try:
        import meta_stats
        names = meta_stats.load_cards_db()
        return names.get(int(cid)) or ("#%d" % cid)
    except Exception:
        return "#%d" % cid


def _monitor_workarea(window):
    from ctypes import wintypes as w

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("whole", w.RECT), ("area", w.RECT), ("flags", w.DWORD)]

    api = ctypes.windll.user32
    api.MonitorFromWindow.argtypes = (w.HWND, w.DWORD)
    api.MonitorFromWindow.restype = w.HANDLE
    api.GetMonitorInfoW.argtypes = (w.HANDLE, ctypes.POINTER(MonitorInfo))
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    monitor = api.MonitorFromWindow(int(window.frame(), 0), 2)
    if api.GetMonitorInfoW(monitor, ctypes.byref(info)):
        area = info.area
        return area.left, area.top, area.right, area.bottom
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()


def _place_at(window, x, y):
    from ctypes import wintypes

    ctypes.windll.user32.SetWindowPos(
        wintypes.HWND(int(window.frame(), 0)), None, x, y, 0, 0,
        0x0001 | 0x0004 | 0x0010)  # NOSIZE | NOZORDER | NOACTIVATE


class DeckTracker:
    def __init__(self, master=None):
        self.root = tk.Toplevel(master) if master is not None else tk.Tk()
        if master is None:
            ui_dpi.configure_tk(self.root)
        self.root.title("影之诗 · 记牌器")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.configure(bg=BG, highlightthickness=1, cursor="arrow",
                            highlightbackground="#7e7156", highlightcolor=GOLD)
        self.options = window_settings()
        from board_attack import BoardAttack, OverlayPointer
        self.board_attack = BoardAttack(self.root)
        self.board_attack.configure(self.options["show_board_attack"])
        self.pointer = OverlayPointer(self.root, self.board_attack.game, self.board_attack.layers,
                                      lambda: (self.root, getattr(self, "_public_win", None)))
        self.root.bind("<Destroy>", self._close_pointer, add="+")
        from card_art import ArtManager
        self.card_art = ArtManager(self)
        self.root.geometry("{width}x{height}".format(**self.options))
        self.root.overrideredirect(True)
        self.root.resizable(False, False)
        self._drag = None
        self.f_t = _font(self.options["font"] + 1, True)
        self.f_s = _font(self.options["font"])
        self._after = None
        self._last = None
        self._pending_snapshot = None
        self._snapshot_busy = False
        self._snapshot_lock = threading.Lock()
        self._snapshot_wakeup = threading.Event()
        self._snapshot_thread = None

        pad = tk.Frame(self.root, bg=BG)
        self.pad = pad
        pad.pack(fill="both", expand=True, padx=10, pady=8)

        head = tk.Frame(pad, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="记牌器", bg=BG, fg=GOLD, font=self.f_t,
                 anchor="w").pack(side="left")
        tk.Button(head, text="✕", command=self.close, bg=BG, fg=DIM,
                  relief="flat", bd=0, padx=6, font=self.f_s,
                  activebackground=BG, cursor="hand2").pack(side="right")
        self.lock_button = tk.Button(head, text="🔓", command=self._toggle_lock,
                                    bg=BG, fg=GOLD, activebackground=BG2,
                                    relief="flat", bd=0, padx=6, font=self.f_s,
                                    cursor="hand2")
        self.lock_button.pack(side="right", padx=4)
        # 自定义标题区也可拖动
        for _w in head.winfo_children():
            if isinstance(_w,tk.Label):
                _w.bind("<Button-1>", self._drag_start)
                _w.bind("<B1-Motion>", self._drag_move)
        head.bind("<Button-1>", self._drag_start)
        head.bind("<B1-Motion>", self._drag_move)
        from ui_theme import divider
        divider(pad).pack(fill="x", pady=(3, 2))

        # 胜率行：标题下一栏、卡组数量上方（胜绿、负红；可刷新）
        self.wr = tk.Frame(pad, bg=BG)
        self.wr.pack(fill="x", pady=(2, 0))
        tk.Label(self.wr, text="胜率", bg=BG, fg=DIM,
                 font=self.f_s).pack(side="left")
        self.rate_label = tk.Label(self.wr, text="", bg=BG, fg=DIM,
                                   font=self.f_s, anchor="w")
        self.rate_label.pack(side="left", padx=(4, 8))
        self.win_label = tk.Label(self.wr, text="", bg=BG, fg=GREEN,
                                  font=self.f_s)
        self.win_label.pack(side="left")
        self.loss_label = tk.Label(self.wr, text="", bg=BG, fg=RED,
                                   font=self.f_s)
        self.loss_label.pack(side="left", padx=(6, 0))
        self.reset_btn = tk.Button(self.wr, text="重置",
                                   command=self._reset_winrate,
                                   bg=BG, fg=GOLD2, relief="flat", bd=0,
                                   padx=6, pady=1, font=self.f_s,
                                   cursor="hand2")
        self.reset_btn.pack(side="right")
        self._refresh_winrate()
        # 对局结束检测：记录胜负用
        self._was_in_battle = False
        self._last_life = None

        self.status = tk.Frame(pad, bg=BG)
        self.status.pack(fill="x", pady=(2, 0))
        self.status_mark = tk.Label(self.status, text="", bg=BG, fg=RED,
                                    font=self.f_s, anchor="w")
        self.status_mark.pack(side="left")
        self.status_text = tk.Label(self.status, text="未在对战中", bg=BG,
                                    fg=DIM, font=self.f_s, anchor="w")
        self.status_text.pack(side="left")

        # 视图切换按钮（炉石风格后不再使用，保留对象避免旧引用报错）
        self.view = "remaining"
        self.view_btns = {}
        viewbar = tk.Frame(pad, bg=BG)
        for _k, _label in (("remaining", "还在卡组"),
                           ("gone", "已经没有"),
                           ("all", "完整卡组")):
            _b = tk.Button(viewbar, text=_label,
                           command=lambda k=_k: self.set_view(k),
                           bg=BG, fg=DIM, relief="flat", bd=0, padx=6,
                           pady=2, font=self.f_s, cursor="hand2")
            _b.pack(side="left", padx=(0, 4))
            self.view_btns[_k] = _b
        self._paint_view()

        # 筛选（炉石风格后不再使用，保留变量避免旧引用报错）
        filt = tk.Frame(pad, bg=BG)
        tk.Label(filt, text="稀有度", bg=BG, fg=GOLD2,
                 font=self.f_s).pack(side="left")
        self.rarity_var = tk.StringVar(value="全部")
        rm = tk.OptionMenu(filt, self.rarity_var, "全部", "铜", "银", "金", "传说",
                           command=lambda *_: self._refresh_filter())
        rm.config(bg=BG, fg=FG, activebackground=BG2, relief="flat", bd=0,
                  font=self.f_s, highlightthickness=0)
        rm["menu"].config(bg=BG, fg=FG, activebackground=BG2,
                          activeforeground=GOLD, font=self.f_s)
        rm.pack(side="left", padx=(2, 8))
        tk.Label(filt, text="费用", bg=BG, fg=GOLD2,
                 font=self.f_s).pack(side="left")
        self.cost_var = tk.StringVar(value="全部")
        cm = tk.OptionMenu(filt, self.cost_var, "全部",
                           *[str(i) for i in range(0, 11)],
                           command=lambda *_: self._refresh_filter())
        cm.config(bg=BG, fg=FG, activebackground=BG2, relief="flat", bd=0,
                  font=self.f_s, highlightthickness=0)
        cm["menu"].config(bg=BG, fg=FG, activebackground=BG2,
                          activeforeground=GOLD, font=self.f_s)
        cm.pack(side="left", padx=(2, 0))

        tk.Frame(pad, bg=RULE, height=1).pack(fill="x", pady=6)

        # 卡牌列表：Canvas + 内嵌 Frame，滚轮滚动（无滚动条，保持原视觉风格）
        self.listbox = tk.Frame(pad, bg=BG)
        self.listbox.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.listbox, bg=BG, bd=0,
                                highlightthickness=0, yscrollincrement=24)
        self._scroll_gutter = tk.Frame(self.listbox, bg=BG)
        self._scroll_gutter.pack_propagate(False)
        self.scrollbar = tk.Scrollbar(self._scroll_gutter, orient="vertical",
                                      command=self._scroll_main,
                                      troughcolor=BG, bg=BG2,
                                      activebackground=GOLD2, width=10)
        self._scroll_gutter.configure(width=self.scrollbar.winfo_reqwidth())
        self._scroll_gutter.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self._card_rows = {}
        self._win = self.canvas.create_window((0, 0), window=self.inner,
                                              anchor="nw")
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.root.bind("<Configure>", self._position_scroll_gutter, add="+")
        for _w in (self.canvas, self.inner):
            self._wheel_bind(_w)

        self.chat = tk.Label(pad, text="", bg=BG2, fg=GOLD, font=self.f_s,
                             anchor="w", justify="left", wraplength=270,
                             padx=8, pady=5)
        self.chat.pack(fill="x", pady=(6, 0))
        self.chat.pack_forget()
        # 陪玩只在宠物窗口（run_companion）里跑；记牌器不再创建第二个实例，
        # 否则同一句话会被两个 Companion 各说一遍。
        self.companion = None

        try:
            self.root.attributes("-topmost", True)
        except Exception:
            pass
        if sys.platform == "win32":
            self.root.bind("<Map>", self._hide_system_frame, add="+")
            self.root.update_idletasks()
            self._hide_system_frame()
        import stream_settings
        stream_settings.watch(self.root, self._stream_mode)
        from ui_theme import watch_console_theme
        watch_console_theme(self.root)
        self._create_public_window()
        self.poll()

    def _create_public_window(self):
        self._side_rows = {}
        self._side_visible = False
        win = self._public_win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=BG, highlightthickness=1, highlightbackground="#7e7156")
        win.title("影之诗 · 对局记录")
        pad = tk.Frame(win, bg=BG)
        pad.pack(fill="both", expand=True, padx=8, pady=7)
        tk.Label(pad, text="对局记录", bg=BG, fg=GOLD, font=self.f_t,
                 anchor="w").pack(fill="x", pady=(0, 4))
        canvas = self._side_canvas = tk.Canvas(pad, bg=BG, bd=0, highlightthickness=0,
                                                yscrollincrement=24)
        scroll = tk.Scrollbar(pad, orient="vertical", command=canvas.yview, width=9)
        scroll.pack(side="right", fill="y")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        inner = self._side_inner = tk.Frame(canvas, bg=BG)
        item = canvas.create_window(0, 0, window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
        def update_extent(_event):
            canvas.configure(scrollregion=canvas.bbox(item))
            self._sync_public_window()
        inner.bind("<Configure>", update_extent)
        self._side_wheel_bind(canvas)
        self._side_wheel_bind(inner)
        for event in ("<Configure>", "<Map>", "<Unmap>"):
            self.root.bind(event, self._sync_public_window, add="+")

    def _side_wheel_bind(self, widget):
        def wheel(event):
            steps = int(event.delta / 120) or (1 if event.delta > 0 else -1)
            if event.delta:
                self._side_canvas.yview_scroll(-steps, "units")
            return "break"
        widget.bind("<MouseWheel>", wheel)

    def _sync_public_window(self, event=None):
        if getattr(self, "_closing", False) or (event is not None and event.widget is not self.root):
            return
        win = self._public_win
        if not self._side_visible or not self.root.winfo_ismapped():
            if win.winfo_ismapped():
                win.withdraw()
            return
        left, top, right, bottom = _monitor_workarea(self.root)
        width = max(220, min(290, self.root.winfo_width() - 36))
        needed = self._side_inner.winfo_reqheight() + self.f_t.metrics("linespace") + 25
        height = min(max(120, needed), self.root.winfo_height(), bottom - top)
        root_x, root_y = self.root.winfo_rootx(), self.root.winfo_rooty()
        after = root_x + self.root.winfo_width() + 5
        before = root_x - width - 5
        x = after if after + width <= right or before < left else before
        x = max(left, min(x, right - width))
        y = max(top, min(root_y, bottom - height))
        geometry = (x, y, width, height)
        was_mapped = win.winfo_ismapped()
        previous = getattr(self, "_side_geometry", None)
        self._side_geometry = geometry
        if not was_mapped or previous is None or geometry[2:] != previous[2:]:
            win.geometry(f"{width}x{height}")
        if not was_mapped:
            win.deiconify()
            if getattr(self, "_streaming", False):
                import stream_settings
                stream_settings.capture_style(win)
            self._apply_window_lock(win)
        if not was_mapped or previous is None or geometry[:2] != previous[:2]:
            _place_at(win, x, y)

    def _sync_rows(self, parent, widgets, items, make_row, bind_wheel):
        """Update matching rows in place and only pack rows whose order changed."""
        removed = widgets.keys() - items.keys()
        resized = bool(removed or items.keys() - widgets.keys())
        for key in removed:
            widgets.pop(key).destroy()
        order = parent.pack_slaves()
        for index, (key, values) in enumerate(items.items()):
            widget = widgets.get(key)
            if key[0] == "label":
                label, color, gap = values
                if widget is None:
                    widget = tk.Label(parent, text=label, bg=BG, fg=color,
                                      font=self.f_s, anchor="w")
                    widget.pack(fill="x", pady=gap)
                else:
                    _set_label_text(widget, label)
            else:
                cid, qty, section, probability = values
                if widget is None:
                    widget = make_row(parent, cid, qty, section, probability)
                else:
                    widget.set_stats(qty, probability)
            if key not in widgets:
                widgets[key] = widget
                bind_wheel(widget)
                order.append(widget)
            if order[index] != widget:
                widget.pack_configure(before=order[index])
                order.remove(widget)
                order.insert(index, widget)
        return resized

    def _render_side(self, played, public, uncertain, uncertain_limit, ready, show_played,
                     show_public, make_row, name_of):
        self._side_visible = bool(show_played or show_public)
        items = {}

        def label(key, text, color=DIM, gap=(0, 2)):
            items[("label", key)] = (text, color, gap)

        if show_played:
            label("played", "已使用的牌", GOLD2, (3, 2))
            if not played:
                label("played_status", "暂无")
            for cid, qty in played:
                items[("played", name_of(cid))] = (cid, qty, "played", None)
        if show_public:
            label("public", "对手公开牌", GOLD2, (8, 2))
            if not ready:
                label("public_status", "公开牌状态确认中")
            elif not public and not uncertain:
                label("public_status", "暂无公开入手的牌")
            for cid, qty in public:
                items[("public", name_of(cid))] = (cid, qty, "opponent_public", None)
            if uncertain:
                label("uncertain", f"最多 {uncertain_limit} 张存疑 · 下列为候选", GOLD2, (4, 2))
                for cid, qty in uncertain:
                    items[("uncertain", name_of(cid))] = (cid, qty, "opponent_public", None)
        self._sync_rows(self._side_inner, self._side_rows, items, make_row, self._side_wheel_bind)
        self._sync_public_window()

    def _hide_public(self):
        self._side_visible = False
        self._sync_public_window()
        for row in self._side_rows.values():
            row.destroy()
        self._side_rows.clear()

    def _stream_mode(self, enabled):
        import stream_settings
        self._streaming = enabled
        self.root.attributes("-alpha", 1.0)
        if enabled:
            stream_settings.capture_style(self.root)
            w = getattr(self, "_public_win", None)
            if w is not None and w.winfo_exists():
                try:
                    w.attributes("-topmost", True)
                    stream_settings.capture_style(w)
                except Exception:
                    pass
        self._apply_lock()
        # 悬停卡图 / 效果提示窗跟随直播模式（可录屏 / 透明）
        try:
            self.card_art.set_streaming(enabled)
        except Exception:
            pass

    def _toggle_lock(self):
        import json
        options = dict(self.options, locked=not self.options.get("locked", False))
        try:
            from pathlib import Path
            path=Path(WINDOW_SETTINGS);path.parent.mkdir(parents=True,exist_ok=True)
            temp=path.with_suffix(".tmp")
            temp.write_text(json.dumps(options,ensure_ascii=False),encoding="utf8")
            temp.replace(path)
        except OSError as exc:
            from tkinter import messagebox
            messagebox.showerror("设置未保存",str(exc),parent=self.root)
            return
        self.apply_window_settings(options)

    def apply_window_settings(self, options):
        font_changed = self.options["font"] != options["font"]
        self.options = options
        self.board_attack.configure(options.get("show_board_attack", True))
        if self.board_attack.enabled and self._last:
            self.board_attack.update(self._last)
        self._stream_mode(getattr(self, "_streaming", False))
        self.f_s.configure(size=options["font"])
        self.f_t.configure(size=options["font"] + 1)
        self.card_art.hide()
        if font_changed:
            for rows in (self._card_rows, self._side_rows):
                for key, row in rows.items():
                    if key[0] != "label":
                        row.refresh_font()
        if self._last:
            self.render(self._last)
        self._fit_height()

    def _apply_lock(self):
        self.lock_button.configure(text="🔒" if self.options.get("locked", False) else "🔓")
        self._apply_window_lock(self.root)
        side = getattr(self, "_public_win", None)
        if side is not None and side.winfo_ismapped():
            self._apply_window_lock(side)

    def _apply_window_lock(self, window):
        from ctypes import wintypes
        hwnd = wintypes.HWND(int(window.frame(), 0))
        api = ctypes.windll.user32
        flags = api.GetWindowLongW(hwnd, -20)
        locked = self.options.get("locked", False)
        # Windows 的分层窗口设置 TRANSPARENT 后，鼠标可穿透到其他进程。
        if locked:
            api.SetWindowLongW(hwnd, -20, flags | 0x80000 | 0x20)
            opacity = 255 if getattr(self, "_streaming", False) else 245
            api.SetLayeredWindowAttributes(hwnd, 0, opacity, 2)
        elif flags & 0x20:
            api.SetWindowLongW(hwnd, -20, flags & ~0x20)

    def _hide_system_frame(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        hwnd = wintypes.HWND(int(self.root.frame(), 0))
        if getattr(self, "_streaming", False):
            import stream_settings
            stream_settings.capture_style(self.root)
        self._apply_lock()
        style = user32.GetWindowLongW(hwnd, -16)
        frame_bits = 0x00C00000 | 0x00040000  # WS_CAPTION | WS_THICKFRAME
        if style & frame_bits:
            user32.SetWindowLongW(hwnd, -16, style & ~frame_bits)
            # Recalculate the frame without moving, activating or changing z-order.
            user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0037)

    # ---------------- 拖动 ----------------
    def _drag_start(self, ev):
        self._drag = (ev.x_root - self.root.winfo_x(),
                      ev.y_root - self.root.winfo_y())

    def _drag_move(self, ev):
        if not self._drag:
            return
        self.root.geometry("+%d+%d" % (ev.x_root - self._drag[0],
                                       ev.y_root - self._drag[1]))

    # ---------------- 视图切换 ----------------
    def _paint_view(self):
        for k, b in self.view_btns.items():
            b.config(fg=GOLD if k == self.view else DIM,
                     bg=BG2 if k == self.view else BG)

    def set_view(self, key):
        if key not in ("remaining", "gone", "all"):
            return
        self.view = key
        self._paint_view()
        try:
            self.render(self._last or {})
        except Exception:
            pass

    def _refresh_filter(self):
        try:
            self.render(self._last or {})
        except Exception:
            pass

    # ---------------- 轮询 ----------------
    def poll(self):
        self._after = None
        if getattr(self, "_closing", False):
            return
        import deck_reader
        try:
            stamp = os.stat(deck_reader.LIVE_PATH).st_mtime_ns
        except OSError:
            stamp = None
        with self._snapshot_lock:
            ready = self._pending_snapshot
            self._pending_snapshot = None
            now = time.monotonic()
            changed = stamp != getattr(self, "_read_stamp", None)
            start = not self._snapshot_busy and (changed or now >= getattr(self, "_next_read", 0))
            if start:
                self._read_stamp = stamp
                # 文件变化下一次 Tk 回调即处理；兜底读取用于过期和配置更新。
                self._next_read = now + 1.0
                self._snapshot_busy = True
        # 后台线程只写入结果，所有 Tk 调用都由主线程完成。
        current = ready if ready is not None else self._last
        active = start or self._snapshot_busy or bool(current and current.get("in_battle"))
        self._after = self.root.after(POLL_ACTIVE_MS if active else POLL_IDLE_MS, self.poll)
        if start:
            try:
                if self._snapshot_thread is None or not self._snapshot_thread.is_alive():
                    self._snapshot_thread = threading.Thread(target=self._snapshot_loop, daemon=True)
                    self._snapshot_thread.start()
                self._snapshot_wakeup.set()
            except RuntimeError as exc:
                with self._snapshot_lock:
                    self._snapshot_busy = False
                self._next_read = time.monotonic() + .5
                print("记牌器快照线程暂不可用，将重试：", exc)
        if ready is not None:
            self._apply_snapshot(ready)

    def _apply_snapshot(self, snap):
        self._last = snap
        if self.board_attack.enabled:
            self.board_attack.update(snap)
        # 读取器在结算发生时落盘；窗口关闭、快照过期都不参与判胜负。
        import battle_stats
        try:
            stamp = os.stat(battle_stats.PATH).st_mtime_ns
        except OSError:
            stamp = None
        if stamp != getattr(self, "_stats_stamp", -1):
            self._refresh_winrate()
            self._stats_stamp = stamp
        if snap.get("in_battle"):
            public_status = (bool(snap.get("opponentPublicHandReady")),
                             snap.get("opponentPublicHandReason"))
            if public_status != getattr(self, "_public_read_status", None):
                self._public_read_status = public_status
                if not public_status[0] and public_status[1]:
                    print("对手公开牌暂不可读：", public_status[1], flush=True)
        if snap.get("in_battle"):
            key = tuple(snap.get(field) for field in CARD_DISPLAY_FIELDS)
        else:
            import deck_reader
            key = (snap.get("game_selection"), snap.get("reason"), deck_reader._deck_file_key())
        if key != getattr(self, "_rendered_snapshot", None):
            try:
                self.render(snap)
                self._rendered_snapshot = key
                if snap.get("in_battle"):
                    status = {"game": "实时对局 · 已使用游戏卡组", "opening": "开局 · 已读取游戏卡组",
                              "previous": "实时对局 · 沿用上次确认的卡组",
                              "selected": "实时对局 · 使用已选卡组"}.get(
                                  snap.get("deck_source"), "实时对局 · 等待确认游戏卡组")
                else:
                    status = str(snap.get("reason") or "")
                if status != getattr(self, "_last_snapshot_status", None):
                    print("记牌器显示：%s" % status, flush=True)
                    self._last_snapshot_status = status
            except Exception as exc:
                detail = repr(exc)
                if detail != getattr(self, "_render_error", None):
                    self._render_error = detail
                    print("记牌器显示刷新失败：", detail, flush=True)
        if self.companion is not None:
            try:
                self.companion.tick()
            except Exception:
                pass
    def _snapshot_loop(self):
        while True:
            self._snapshot_wakeup.wait()
            self._snapshot_wakeup.clear()
            if getattr(self, "_closing", False):
                return
            self._read_snapshot_worker()

    def _read_snapshot_worker(self):
        try:
            snap = self._snapshot()
        except Exception as e:
            snap = {"in_battle": False, "reason": str(e)[:80]}
        with self._snapshot_lock:
            self._pending_snapshot = snap
            self._snapshot_busy = False

    def _refresh_winrate(self, st=None):
        """刷新顶栏胜率：胜/负数字分色，胜率百分比。"""
        try:
            if st is None:
                import battle_stats
                st = battle_stats.stats()
            wins = int(st.get("wins") or 0)
            losses = int(st.get("losses") or 0)
            if wins + losses:
                self.rate_label.config(text="%.0f%%" % st.get("rate", 0))
                self.win_label.config(text="%d胜" % wins)
                self.loss_label.config(text="%d负" % losses)
            else:
                # 刷新后显示 0%（用户 2026-10-31）
                self.rate_label.config(text="0%")
                self.win_label.config(text="0胜")
                self.loss_label.config(text="0负")
        except Exception:
            pass

    def _reset_winrate(self):
        """清空记牌器的胜率统计。"""
        try:
            from tkinter import messagebox
            if not messagebox.askyesno("重置胜率",
                                       "将记牌器上的胜场、负场和胜率重置为零？", parent=self.root):
                return
            import battle_stats
            self._refresh_winrate(battle_stats.reset())
        except OSError as exc:
            messagebox.showerror("重置失败", str(exc), parent=self.root)

    def _snapshot(self):
        import deck_reader
        return deck_reader.snapshot()

    # ---------------- 陪玩 ----------------
    def _on_ai_text(self, text):
        def _u():
            try:
                self.chat.config(text=str(text))
                self.chat.pack(fill="x", pady=(6, 0))
            except Exception:
                pass
        try:
            self.root.after(0, _u)
        except Exception:
            pass

    def _on_ai_state(self, text):
        self._on_ai_text(text)

    def _open_ai(self):
        from ai_settings import open_settings
        open_settings(self.root._root())

    def render(self, snap):
        self._last = snap
        if not snap.get("in_battle"):
            # 用户 2026-10-29：选好卡组后、还没进对局时也要显示卡组
            item = snap.get("game_selection")
            self._pre_source = "游戏选中" if item else "当前卡组"
            version = None
            if item is None:
                try:
                    import deck_reader
                    import constructed_decks
                    decks = deck_reader._decks_from_file()
                    item = deck_reader._chosen_deck(decks) or next(iter(decks), None)
                    if item is not None:
                        same_name = [deck for deck in decks if deck['name'] == item['name']]
                        version = constructed_decks.same_name_details(same_name, {}).get(constructed_decks.key(item))
                except Exception:
                    item = None
            if not item:
                self._deck_layout = None
                _set_label_text(self.status_mark, "")
                _set_label_text(self.status_text, "未在对战中 · " + str(snap.get("reason") or "")[:40])
                self._hide_public()
                if self._card_rows:
                    self._clear()
                return
            from collections import Counter
            rows = [(cid, n, n, 0)
                    for cid, n in Counter(item["cards"]).items()]
            snap = {"in_battle": True, "deckCount": len(item["cards"]),
                    "hand": [], "played": [], "destroyed": [],
                    "rows": rows, "total": len(item["cards"]),
                    "overdraw": 0, "returned": False}
            self._pre_name = item["name"]
            if version:
                display_name = self._pre_name if len(self._pre_name) <= 15 else self._pre_name[:14] + '…'
                self._pre_name = f"{display_name} · {version[0]}"
            self._pre_battle = True
        else:
            self._pre_battle = False
            self._pre_name = None
        try:
            import deck_reader
            meta = deck_reader.load_meta()
        except Exception:
            meta = {}

        def info(cid):
            try:
                direct = meta.get(str(cid))
                if direct and direct.get("name"):
                    return direct
                return deck_reader.card_meta(cid)
            except Exception:
                return meta.get(str(cid)) or {}

        def name_of(cid):
            return info(cid).get("name") or ("#%d" % cid)

        CLS_ORDER = {1: 0, 2: 1, 3: 2, 6: 3, 4: 4, 5: 5, 7: 6, 0: 7}
        CLS_COLOR = {1: "#2e8b57", 2: "#e8c547", 3: "#3b6fd4", 6: "#e8e8e8",
                     4: "#e8843c", 5: "#8b2f4a", 7: "#3fb5a8", 0: "#808080"}
        RAR_COLOR = {1: "#b87333", 2: "#c0c0c0", 3: "#e8c547", 4: "#c86bd8"}
        # 卡表 type：1=随从、2/3=护符、4=法术（2 原被错标成法术，见 2026-10-29）
        TYPE_TXT = {1: "随从", 2: "护符", 3: "护符", 4: "法术"}

        def sort_key(cid):
            m = info(cid)
            # 最后加 cid 作为 tie-breaker，保证排序稳定（否则同名卡顺序会抖、整窗闪烁）
            return (m.get("cost") or 0,
                    CLS_ORDER.get(m.get("class"), 9),
                    m.get("rarity") or 0, name_of(cid), cid)

        rows = snap.get("rows") or []
        hand_ready = snap.get("handReady", snap.get("mulliganDone", False))
        hand = list(snap.get("hand") or []) if hand_ready else []
        # 卡组段：还在牌库的卡，显示**牌库剩余数量**（抽上手就减数字，不直接删行）
        from draw_probability import remaining_groups, probability_text
        deck_items = remaining_groups(rows, name_of, stable_art=True)
        deck_items.sort(key=lambda x: sort_key(x[0]))
        # 手牌：相同卡名合并成一行 + 数量（用户 2026-10-29）
        hand_by_name = {}
        for c in hand:
            nm = name_of(c)
            if nm not in hand_by_name:
                hand_by_name[nm] = [c, 0]
            hand_by_name[nm][1] += 1
        hand_items = [(cid, cnt) for cid, cnt in hand_by_name.values()]
        hand_items.sort(key=lambda x: sort_key(x[0]))

        deck_heading = "牌库中"
        if getattr(self, "_pre_battle", False):
            _set_label_text(self.status_mark, "")
            _set_label_text(self.status_text, f"{self._pre_source}：{self._pre_name}")
        else:
            source = snap.get("deck_source")
            if source == "pending":
                deck_heading = "牌库中 · 等待确认游戏卡组"
            elif snap.get("deck_name"):
                name = snap["deck_name"]
                deck_heading = "牌库中 · " + (name if len(name) <= 18 else name[:17] + "…")
            remaining = snap.get("deckCount", snap.get("remaining"))
            _set_label_text(self.status_mark, "【洗回】" if snap.get("returned") else "")
            # 顶栏不再显示爆牌数量（用户 2026-10-30：爆牌区显示卡名）
            hand_status = "手牌 %d" % len(hand) if hand_ready else "等待换牌确认"
            if snap.get("handStale"):
                hand_status = "手牌读取中" if not hand else "手牌 %d · 待刷新" % len(hand)
            _set_label_text(self.status_text, hand_status if remaining is None else
                            "牌库剩余 %d · %s" % (remaining, hand_status))

        from card_art import CardRow

        def make_row(parent, cid, qty, section, probability):
            m = info(cid)
            row = CardRow(self.card_art, parent, cid, qty,
                          dict(m, name=name_of(cid)), section, self.f_s, self.f_t,
                          CLS_COLOR.get(m.get("class"), "#808080"),
                          RAR_COLOR.get(m.get("rarity"), BG2),
                          probability=probability)
            return row

        show_played = bool(self.options.get("show_played", True) and not self._pre_battle)
        played_by_name = {}
        for raw_id, count in (snap.get("playedFromHand") or {}).items():
            cid = int(raw_id)
            label = name_of(cid)
            if label not in played_by_name:
                played_by_name[label] = [cid, 0]
            played_by_name[label][1] += count
        played_items = sorted(played_by_name.values(), key=lambda item: sort_key(item[0]))
        import opponent_public
        show_public = bool(self.options.get("show_public", True) and not self._pre_battle)
        public_ready = bool(show_public and snap.get("opponentPublicHandReady"))
        def grouped_items(counts):
            groups = {}
            for cid, count in counts.items():
                label = name_of(cid)
                if label not in groups:
                    groups[label] = [cid, 0]
                groups[label][1] += count
            return sorted(groups.values(), key=lambda item: sort_key(item[0]))

        deck_remaining = snap.get("deckCount")
        if deck_remaining is None:
            deck_remaining = snap.get("remaining")
        probabilities = {cid: probability_text(qty, deck_remaining) for cid, qty in deck_items}
        public_items = grouped_items(opponent_public.public_counts(snap)) if public_ready else []
        uncertain_items = grouped_items(opponent_public.uncertain_counts(snap)) if show_public else []
        uncertain_limit = snap.get("opponentPublicHandUncertainLimit", 0)
        self._render_side(played_items, public_items, uncertain_items, uncertain_limit, public_ready,
                          show_played, show_public, make_row, name_of)
        from collections import Counter
        over_by = Counter(c for c in (snap.get("overdraw_cards") or []) if c)
        over_items = sorted(over_by.items(), key=lambda item: sort_key(item[0]))
        items = {}
        for section, title, cards in (("deck", deck_heading, deck_items),
                                       ("hand", "手牌中", hand_items[:40]),
                                       ("overdraw", "爆牌中", over_items)):
            if cards or section == "deck":
                items[("label", section)] = (title, GOLD2, (4, 1))
            for cid, qty in cards:
                key = cid if section == "overdraw" else name_of(cid)
                probability = probabilities[cid] if section == "deck" else None
                items[(section, key)] = (cid, qty, section, probability)
        rows_changed = self._sync_rows(self.inner, self._card_rows, items, make_row, self._wheel_bind)
        layout = (self._pre_battle, self.options["width"], self.options["height"], self.options["auto"],
                  tuple(sorted((cid, total) for cid, total, *_ in rows if total > 0)))
        # During a match the list scrolls. Resizing the native window on every
        # draw can repaint the whole overlay and move the rows above the change.
        if layout != getattr(self, "_deck_layout", None) or (self._pre_battle and rows_changed):
            self._fit_height()
        self._deck_layout = layout

    def _tracker_limits(self):
        left, top, right, bottom = _monitor_workarea(self.root)
        width = min(self.options["width"], right - left)
        height = int((bottom - top) * .94)
        if not self.options["auto"]:
            height = min(self.options["height"], bottom - top)
        return width, max(200, height)

    def _fit_height(self, n=None):
        """窗口高度 = 内容实际高度 + 固定区实际高度（不留多余空白）。"""
        try:
            self.root.update_idletasks()
            need = max(1, self.inner.winfo_reqheight())
            fixed = max(120, self.root.winfo_height() - self.canvas.winfo_height())
            w, max_height = self._tracker_limits()
            h = max(200, min(need + fixed + 4, max_height))
            if abs(self.root.winfo_height() - h) > 2 or self.root.winfo_width() != w:
                self.root.geometry("%dx%d" % (w, h))
            self.root.update_idletasks()
            left, top, right, bottom = _monitor_workarea(self.root)
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            position = (max(left, min(x, right - w)), max(top, min(y, bottom - h)))
            if position != (x, y):
                _place_at(self.root, *position)
        except Exception:
            pass

    def _clear(self):
        for row in self._card_rows.values():
            row.destroy()
        self._card_rows.clear()
        self.canvas.yview_moveto(0.0)

    # ---------------- 滚轮滚动 ----------------
    def _position_scroll_gutter(self, event):
        if event.widget is not self.root:
            return
        left, _, right, _ = _monitor_workarea(self.root)
        side = "right" if self.root.winfo_rootx() < (left + right) / 2 else "left"
        if self._scroll_gutter.pack_info()["side"] != side:
            self._scroll_gutter.pack_configure(side=side)

    def _on_canvas_configure(self, event):
        try:
            self.canvas.itemconfigure(self._win, width=event.width)
        except Exception:
            pass
        self._update_scrollregion()

    def _on_inner_configure(self, _event=None):
        self._update_scrollregion()

    def _update_scrollregion(self, hold_position=True):
        try:
            box = self.canvas.bbox(self._win)
            if box is not None:
                height = self.canvas.winfo_height()
                offset = self.canvas.canvasy(0)
                if hold_position and 0 < offset < box[3]:
                    # Deleting a row at the bottom would otherwise clamp the scroll position.
                    box = (*box[:3], max(box[3], int(offset + height)))
                self.canvas.configure(scrollregion=box)
                if box[3] - box[1] > height + 2:
                    if not self.scrollbar.winfo_manager():
                        self.scrollbar.pack(fill="both", expand=True)
                elif self.scrollbar.winfo_manager():
                    self.scrollbar.pack_forget()
        except Exception:
            pass

    def _scroll_main(self, *args):
        self._update_scrollregion(hold_position=False)
        self.canvas.yview(*args)

    def _wheel_bind(self, w):
        try:
            w.bind("<MouseWheel>", self._on_mousewheel)
            w.bind("<Button-4>", lambda _e: self._scroll_main("scroll", -3, "units"))
            w.bind("<Button-5>", lambda _e: self._scroll_main("scroll", 3, "units"))
        except Exception:
            pass

    def _wheel_enter(self, _event=None):
        try:
            self.root.bind_all("<MouseWheel>", self._on_mousewheel)
        except Exception:
            pass

    def _wheel_leave(self, _event=None):
        # 在列表内部从子控件移到另一个子控件也会触发 <Leave>，
        # 指针还在列表区域就别解绑，避免滚轮中途失效。
        if self._pointer_in_list():
            return
        try:
            self.root.unbind_all("<MouseWheel>")
        except Exception:
            pass

    def _pointer_in_list(self):
        try:
            w = self.root.winfo_containing(self.root.winfo_pointerx(),
                                           self.root.winfo_pointery())
        except Exception:
            return False
        while w is not None:
            if w is self.listbox:
                return True
            w = getattr(w, "master", None)
        return False

    def _on_mousewheel(self, event):
        try:
            delta = int(event.delta)
        except Exception:
            return
        if not delta:
            return
        # Windows：delta 为 120 的倍数；个别设备会给出更小的值，兜底滚一格
        step = delta // 120
        if step == 0:
            step = 1 if delta > 0 else -1
        try:
            self._scroll_main("scroll", -step, "units")
        except Exception:
            pass

    # ---------------- 关闭 ----------------
    def _close_pointer(self, event):
        if event.widget is self.root:
            self.pointer.close()

    def close(self):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self.pointer.close()
        self._snapshot_wakeup.set()
        if getattr(self, "board_attack", None) is not None:
            self.board_attack.close()
        try:
            self.card_art.close()
        except Exception as exc:
            print("卡图关闭异常：", exc)
        _OPEN[0] = None
        try:
            if getattr(self, "_public_win", None) is not None:
                self._public_win.destroy()
        except Exception:
            pass
        try:
            self.root.unbind_all("<MouseWheel>")
            self.root.unbind_all("<Button-4>")
            self.root.unbind_all("<Button-5>")
        except Exception:
            pass

        try:
            if self._after is not None:
                self.root.after_cancel(self._after)
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        import singleton
        singleton.release("SvwbDeckTracker")


def open(master=None):
    if _OPEN[0] is not None:
        try:
            _OPEN[0].root.lift()
            return _OPEN[0]
        except Exception:
            _OPEN[0] = None
    # 跨进程单实例：记牌器同时只能有一个
    try:
        import singleton
        if not singleton.acquire("SvwbDeckTracker"):
            print("记牌器已经在运行")
            return None
    except Exception:
        pass
    w = DeckTracker.__new__(DeckTracker)
    try:
        w.__init__(master)
    except Exception:
        if getattr(w, "card_art", None) is not None:
            try:
                w.card_art.close()
            except Exception:
                pass
        if getattr(w, "root", None) is not None:
            try:
                w.root.destroy()
            except Exception:
                pass
        import singleton
        singleton.release("SvwbDeckTracker")
        raise
    _OPEN[0] = w
    return w
