"""Layout preview for capture windows in the console settings."""
import ctypes
import sys
import tkinter as tk


def _widget_rect(widget):
    if widget is None or not widget.winfo_exists() or not widget.winfo_viewable():
        return None
    return (widget.winfo_rootx(), widget.winfo_rooty(),
            widget.winfo_width(), widget.winfo_height())


def _positions():
    tracker_module = sys.modules.get('deck_tracker')
    subtitle_module = sys.modules.get('subtitle_source')
    tracker = tracker_module._OPEN[0] if tracker_module else None
    subtitle = subtitle_module._find_subtitle_window() if subtitle_module else None
    tracker_rect = _widget_rect(tracker.root) if tracker else None
    side = _widget_rect(getattr(tracker, "_public_win", None)) if tracker else None
    if tracker_rect and side:
        x, y, w, h = tracker_rect
        a, b, c, d = side
        left, top = min(x, a), min(y, b)
        tracker_rect = (left, top, max(x+w, a+c)-left, max(y+h, b+d)-top)
    return (
        tracker_rect,
        subtitle.overlay.rectangle() if subtitle and subtitle.overlay.visible else None,
        _widget_rect(tracker.card_art.tip) if tracker else None,
    )


class StreamPreview(tk.Frame):
    def __init__(self, parent, font):
        super().__init__(parent, bg='#171c25', highlightthickness=1,
                         highlightbackground='#5b4c35', padx=10, pady=7)
        tk.Label(self, text='直播画面预览', bg='#171c25', fg='#dfc48e',
                 font=font, anchor='w').pack(fill='x')
        self.canvas = tk.Canvas(self, width=320, height=185, bg='#10151e',
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill='x', pady=(6, 4))
        tk.Label(self, text='实线为当前窗口位置，虚线为示例位置。',
                 bg='#171c25', fg='#b3bbc5', font=font, anchor='w').pack(fill='x')
        self._job = None
        self._last = None
        self.bind('<Destroy>', self._destroyed, add='+')

    def set_enabled(self, enabled):
        self._cancel()
        if enabled:
            self._last = None
            self._refresh()

    def _cancel(self):
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None

    def _destroyed(self, event):
        if event.widget is self:
            self._cancel()

    def _refresh(self):
        self._job = self.after(500, self._refresh)
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 2 or height < 2:
            return
        metrics = ctypes.windll.user32.GetSystemMetrics
        desktop = tuple(metrics(i) for i in (76, 77, 78, 79))
        if min(desktop[2:]) <= 0:
            desktop = (0, 0, self.winfo_screenwidth(), self.winfo_screenheight())
        positions = _positions()
        state = (width, height, desktop, positions)
        if state == self._last:
            return
        self._last = state
        self._draw(width, height, desktop, positions)

    def _draw(self, width, height, desktop, positions):
        canvas = self.canvas
        canvas.delete('all')
        sx, sy, sw, sh = desktop
        scale = min((width - 16) / sw, (height - 16) / sh)
        if scale <= 0:
            return
        dw, dh = sw * scale, sh * scale
        left, top = (width - dw) / 2, (height - dh) / 2
        canvas.create_rectangle(left, top, left+dw, top+dh, fill='#202938', outline='#465367')
        canvas.create_text(left+dw/2, top+dh*.43, text='直播布局', fill='#8190a3',
                           font=('Microsoft YaHei UI', 9))
        layers = (
            ('记牌器', (.04, .10, .22, .55), '#3b3529', '#d6b372'),
            ('字幕', (.28, .74, .44, .12), '#252c39', '#dce4ef'),
            ('卡牌详情', (.73, .20, .23, .49), '#293542', '#a1c1bf'),
        )
        for (name, sample, fill, edge), rect in zip(layers, positions):
            if rect is None:
                x, y, w, h = sample
                x, y, w, h = x*sw+sx, y*sh+sy, w*sw, h*sh
            else:
                x, y, w, h = rect
            x1, y1 = max(0, x-sx), max(0, y-sy)
            x2, y2 = min(sw, x+w-sx), min(sh, y+h-sy)
            if x2 <= x1 or y2 <= y1:
                continue
            a, b, c, d = left+x1*scale, top+y1*scale, left+x2*scale, top+y2*scale
            canvas.create_rectangle(a, b, c, d, fill=fill, outline=edge,
                                    dash=(3, 3) if rect is None else ())
            canvas.create_text((a+c)/2, (b+d)/2, text=name, fill=edge,
                               font=('Microsoft YaHei UI', 8, 'bold'))
