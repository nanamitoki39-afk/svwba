"""Card artwork cache and nonblocking tracker hover previews."""
from collections import OrderedDict
import threading
from io import BytesIO
from pathlib import Path
import html
import json
import queue
import re
import time
import tkinter as tk
from functools import lru_cache
from PIL import ImageFont

from PIL import Image, ImageDraw, ImageOps, ImageTk

HERE = Path(__file__).resolve().parent
CACHE = HERE / "gamedata" / "card-art"
JOBS = queue.Queue()
def _worker():
    while True:
        job = JOBS.get()
        try:
            job()
        finally:
            JOBS.task_done()
for _ in range(2):
    threading.Thread(target=_worker, daemon=True, name="card-art").start()
KEY = "#010203"


def effect_text(value):
    value = re.sub(r"<hr\s*/?>", "\n────────\n", value or "", flags=re.I)
    value = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


CARD_ART = (".art.webp", ".webp")
BANNER_ART = (".log.webp", ".banner.webp")
ROW_BANNER_ART = (".banner.webp", ".log.webp")
BANNER_RATIO = 5
ROW_BANNER_ZOOM = 1.55


@lru_cache(maxsize=4096)
def artwork_ids(cid):
    """Use a variant's base art only when the card catalogue identifies both as the same card."""
    import deck_reader

    cid = int(cid)
    meta = deck_reader.load_meta()
    own = meta.get(str(cid)) or {}
    identity = own.get("name"), own.get("class"), own.get("type")
    options = [cid]
    if identity[0]:
        candidates = [cid - cid % 10]
        if 70000000 <= cid < 80000000:
            candidates.extend((cid - 60000000, cid - 60000000 - cid % 10))
        for candidate in candidates:
            entry = meta.get(str(candidate)) or {}
            if candidate not in options and (entry.get("name"), entry.get("class"), entry.get("type")) == identity:
                options.append(candidate)
    return tuple(options)


def base_banner_id(cid):
    return artwork_ids(cid)[-1]


@lru_cache(maxsize=4096)
def _readable_art(path, stamp, length):
    try:
        with Image.open(path) as image:
            image.load()
        return True
    except (OSError, ValueError, SyntaxError):
        return False


def artwork_path(cid, suffixes):
    for candidate in artwork_ids(cid):
        for suffix in suffixes:
            path = CACHE / (str(candidate) + suffix)
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size and _readable_art(path, stat.st_mtime_ns, stat.st_size):
                return path
    return None


def fetch_card(cid, full=None):
    """Download only public card artwork, with a base-art fallback for verified variants."""
    import requests

    cid = int(cid)
    if not 10000000 <= cid <= 99999999:
        raise ValueError("Invalid card ID")
    if full is False:
        cid = base_banner_id(cid)
    formats = (
        ("card", "card_image_hash", ".webp", CARD_ART, (650, 900)),
        ("list", "card_banner_image_hash", ".banner.webp", BANNER_ART, (640, 120)),
    )
    if full is not None:
        formats = formats[:1] if full else formats[1:]
    for candidate in artwork_ids(cid):
        missing = [entry for entry in formats if not artwork_path(cid, entry[3])]
        if not missing:
            return
        try:
            response = requests.get("https://shadowverse-wb.com/web/CardList/card",
                                    params={"card_id": candidate}, headers={"Lang": "chs"}, timeout=18)
            response.raise_for_status()
            details = response.json()["data"]["card_details"][str(candidate)]
            common = details["common"]
            if int(common["card_id"]) != candidate:
                continue
        except (requests.RequestException, KeyError, TypeError, ValueError):
            continue

        CACHE.mkdir(parents=True, exist_ok=True)
        for kind, field, suffix, _, size in missing:
            digest = common.get(field)
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{32}", digest):
                continue
            try:
                response = requests.get("https://shadowverse-wb.com/uploads/card_image/chs/" +
                                        kind + "/" + digest + ".png", timeout=20)
                response.raise_for_status()
                if len(response.content) > 8 * 1024 * 1024:
                    continue
                with Image.open(BytesIO(response.content)) as source:
                    if source.width * source.height > 16_000_000:
                        continue
                    image = source.convert("RGBA")
                    image.thumbnail(size, Image.Resampling.LANCZOS)
                target = CACHE / (str(cid) + suffix)
                temporary = target.with_suffix(suffix + ".tmp")
                image.save(temporary, "WEBP", lossless=True)
                temporary.replace(target)
            except (requests.RequestException, OSError, ValueError):
                continue
        if candidate == cid and full is not False:
            # Metadata belongs only to the exact card. Store the gallery data independently.
            target = CACHE / (str(cid) + ".json")
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(dict(common=common, evo=details.get("evo"),
                                                 art_version=2), ensure_ascii=False), encoding="utf8")
            temporary.replace(target)
    if any(not artwork_path(cid, entry[3]) for entry in formats):
        raise OSError("Requested card art unavailable")


class ArtManager:
    def __init__(self, tracker):
        self.tracker, self.root = tracker, tracker.root
        self.pending, self.failed = set(), {}
        self.events, self.rows = queue.Queue(), {}
        self.images = OrderedDict()
        self.tip, self.tip_image = None, None
        self.current, self.hover_row, self.timer = None, None, None
        self.tip_content = "effect"
        self.closed = False
        self.streaming = False
        self._outside_since = None
        self.lore_pending, self.lore_failed = set(), {}
        self.lore_events = queue.Queue()
        self.tick = self.root.after(100, self._pump)

    def ensure(self, cid, full=False):
        if not full:
            cid = base_banner_id(cid)
        if artwork_path(cid, CARD_ART if full else BANNER_ART):
            return
        key = (cid, full)
        if key in self.pending or time.monotonic() < self.failed.get(key, 0):
            return
        self.pending.add(key)
        def job():
            if self.closed:
                return
            try:
                fetch_card(cid, full=full)
                self.events.put((key, True))
            except Exception:
                self.events.put((key, False))
        JOBS.put(job)

    def ensure_lore(self,cid):
        import card_lore
        if card_lore.details(CACHE,cid) is not None:
            return
        if cid in self.lore_pending or time.monotonic()<self.lore_failed.get(cid,0):
            return
        self.lore_pending.add(cid)
        def job():
            if self.closed:return
            try:
                card_lore.fetch(CACHE,cid);self.lore_events.put((cid,True))
            except Exception:
                self.lore_events.put((cid,False))
        JOBS.put(job)

    def refresh_tip(self):
        if self.current is not None and self.tip and self.tip.winfo_exists():
            self._fill_tip(self.current)
            self._position_tip(self.hover_row)

    def _pump(self):
        if self.closed:
            return
        self.tick = self.root.after(100, self._pump)
        if self.current is not None:
            self._check_leave()
        while not self.events.empty():
            key, ok = self.events.get_nowait()
            cid, full = key
            self.pending.discard(key)
            if not ok:
                self.failed[key] = time.monotonic() + 120
            if not full:
                for row in self.rows.get(cid, ()):
                    if row.winfo_exists():
                        row.paint()
            current = self.current
            if current is None:
                continue
            if (full and current == cid) or (
                    not full and base_banner_id(current) == cid and (current, True) not in self.pending):
                self.refresh_tip()
        while not self.lore_events.empty():
            cid,ok=self.lore_events.get_nowait()
            self.lore_pending.discard(cid)
            if not ok:self.lore_failed[cid]=time.monotonic()+15
            if self.current==cid:self.refresh_tip()

    def banner(self, path, width, height, grey, *, right_edge=None):
        key = (path, width, height, grey, right_edge)
        if key in self.images:
            self.images.move_to_end(key)
            return self.images[key]
        try:
            with Image.open(path) as source:
                art = source.convert("RGBA")
                target_width = min(width, round(height * BANNER_RATIO * ROW_BANNER_ZOOM))
                target_height = round(target_width / BANNER_RATIO)
                if path.name.endswith(".log.webp") and art.size == (384, 96):
                    # This cache stores the 5:1 composition squeezed into a 4:1 texture.
                    art = art.resize((target_width, target_height), Image.Resampling.LANCZOS)
                else:
                    art = ImageOps.contain(art, (target_width, target_height),
                                           method=Image.Resampling.LANCZOS)
                if art.height > height:
                    top = (art.height - height) // 2
                    art = art.crop((0, top, art.width, top + height))
        except (OSError, ValueError):
            return None  # Keep the card name visible if its cached banner is damaged.
        image = Image.new("RGB", (width,height), "#9aa0a6" if grey else "#171c25")
        # The artwork ends exactly where the numbers box begins.
        art_right = right_edge
        if art_right is None:
            art_right = width - min(44, width // 8, width - art.width)
        image.paste(art, (art_right - art.width, (height - art.height) // 2), art)
        # Darker below the name, more visible artwork toward the right edge.
        shade = Image.new("RGB", image.size, "#9aa0a6" if grey else "#12161d")
        mask = Image.new("L", image.size)
        draw = ImageDraw.Draw(mask)
        for x in range(width):
            draw.line((x, 0, x, height), fill=int(180 - 90 * x / max(width, 1)))
        image = Image.composite(shade, image, mask)
        result = image
        self.images[key] = result
        while len(self.images) > 64:
            self.images.popitem(last=False)
        return result

    def enter(self, row):
        if self.tracker.options.get("locked"):
            return
        self.hover_row = row
        if self.timer:
            self.root.after_cancel(self.timer)
        self.timer = self.root.after(250, lambda: self.show(row))

    def leave(self, row):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
    def _check_leave(self):
        if self.closed or self.current is None:
            return
        x, y = self.root.winfo_pointerxy()
        def inside(w):
            return (w and w.winfo_exists() and w.winfo_ismapped() and w.winfo_rootx() <= x < w.winfo_rootx()+w.winfo_width()
                    and w.winfo_rooty() <= y < w.winfo_rooty()+w.winfo_height())
        if inside(self.hover_row) or inside(self.tip):
            self._outside_since = None
        elif self._outside_since is None:
            self._outside_since = time.monotonic()
        elif time.monotonic() - self._outside_since >= 0.35:
            self.hide()

    def show(self, row):
        self.timer = None
        if self.closed or not row.winfo_exists() or self.tracker.options.get("locked"):
            return
        if self.current != row.cid:
            self.tip_content = "effect"
        self.current, self.hover_row = row.cid, row
        self._outside_since = None
        if self.tip is None or not self.tip.winfo_exists():
            self.tip = tk.Toplevel(self.root,class_="SvwbCardDetails")
            self.tip.withdraw()
            self.tip.title("影之诗 · 卡牌详情")
            self.tip.overrideredirect(True)
            self.tip.attributes("-topmost", True)
            self.tip.configure(bg="#c9a86a",padx=1,pady=1)
            self.tip.protocol("WM_DELETE_WINDOW",self.hide)
        self.ensure(row.cid,full=True)
        self._fill_tip(row.cid)
        self._position_tip(row)
        self.tip.deiconify()
        self.tip.update_idletasks()
        if self.streaming:
            import stream_settings
            stream_settings.capture_style(self.tip)

    def _position_tip(self, row):
        if not self.tip or not row or not row.winfo_exists():
            return
        self.tip.update_idletasks()
        width, height = self.tip.winfo_reqwidth(), self.tip.winfo_reqheight()
        # Keep it on the same monitor as the tracker, including negative coordinates.
        import ctypes
        from ctypes import wintypes as W
        class MonitorInfo(ctypes.Structure):
            _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]
        api = ctypes.windll.user32
        api.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
        api.MonitorFromWindow.restype = W.HANDLE
        api.GetMonitorInfoW.argtypes = [W.HANDLE, ctypes.POINTER(MonitorInfo)]
        area = MonitorInfo(); area.size = ctypes.sizeof(area)
        monitor = api.MonitorFromWindow(W.HWND(self.root.winfo_id()), 2)
        if api.GetMonitorInfoW(monitor, ctypes.byref(area)):
            left, top, right, bottom = area.work.left, area.work.top, area.work.right, area.work.bottom
        else:
            left, top, right, bottom = 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = self.root.winfo_rootx()+self.root.winfo_width()+8, row.winfo_rooty()
        if x+width > right:
            x = self.root.winfo_rootx()-width-8
        x, y = max(left, min(x, right-width)), max(top, min(y, bottom-height))
        self.tip.geometry("%+d%+d" % (x, y))

    def _fill_tip(self, cid):
        for widget in self.tip.winfo_children():widget.destroy()
        import deck_reader,card_lore
        meta=dict(deck_reader.load_meta().get(str(cid),{}))
        official=card_lore.details(CACHE,cid)
        common=official.get("common",{}) if official else {}
        for key in ("name","cost","type","atk","life"):
            if key in common:meta[key]=common[key]
        skill=effect_text(common.get("skill_text") or meta.get("skill")) or "暂无效果文字"
        scale=max(.75,min(3.0,self.root.winfo_fpixels("1i")/96.0))
        scale=min(scale,max(.75,(self.root.winfo_screenheight()-90)/740))
        body=tk.Frame(self.tip,bg="#161b24",padx=round(14*scale),pady=round(12*scale))
        body.pack()
        width=round(360*scale)
        from ui_theme import divider
        loading = (cid, True) in self.pending
        path = artwork_path(cid, CARD_ART if loading else CARD_ART + BANNER_ART)
        native = path is not None and path.name.endswith(".art.webp")
        self.tip_image=None;art_height=round(150*scale)
        if path is not None:
            try:
                with Image.open(path) as source:image=source.convert("RGBA")
                image,_=hover_image(image,dict(meta,_native_art=native),scale=scale)
                art_height=image.height
                self.tip_image=ImageTk.PhotoImage(image,master=self.root)
                tk.Label(body,image=self.tip_image,bg="#161b24",bd=0,padx=0,pady=0).pack()
            except (OSError,ValueError):pass
        if self.tip_image is not None and native and meta.get("type")==1:
            tk.Label(body,text="%s / %s"%(meta.get("atk","?"),meta.get("life","?")),
                     bg="#161b24",fg="#d6c49c",font=("Microsoft YaHei UI",10,"bold")).pack(pady=(4,0))
        if self.tip_image is None:
            tk.Label(body,text="正在加载中…" if loading else "卡图暂不可用",
                     bg="#161b24",fg="#aeb9c4",width=28,height=5).pack()
        lore_enabled = self.tracker.options.get("show_lore", False)
        switch = None
        if lore_enabled:
            switch = tk.Button(body, bg="#2a3341", fg="#e8d6aa", relief="flat", bd=0,
                               activebackground="#35342e", activeforeground="#fff0ca",
                               padx=10, pady=4, font=("Microsoft YaHei UI", 9),
                               cursor="hand2")
            switch.pack(pady=(max(4, round(5*scale)), 0))
        divider(body).pack(fill="x",pady=(round(8*scale),round(5*scale)))
        rules=tk.Frame(body,bg="#161b24",width=width,height=round(100*scale))
        rules.pack(fill="x");rules.pack_propagate(False)
        text=tk.Text(rules,width=1,height=1,wrap="char",bg="#161b24",fg="#efe9dc",
                     font=("Microsoft YaHei UI",10),relief="flat",bd=0,cursor="arrow",
                     highlightthickness=0,padx=2,pady=4,spacing1=2,spacing3=4)
        scroll=tk.Canvas(rules,width=max(8,round(8*scale)),bg="#161b24",bd=0,highlightthickness=0)
        scroll.pack(side="right",fill="y")
        def thumb(first,last):
            scroll.delete("thumb")
            if float(last)-float(first)<.999:
                h=max(1,scroll.winfo_height())
                scroll.create_rectangle(2,h*float(first),max(3,scroll.winfo_width()-2),
                                        max(h*float(first)+8,h*float(last)),
                                        fill="#74664c",outline="",tags="thumb")
        text.configure(yscrollcommand=thumb)
        scroll.bind("<Configure>",lambda event:thumb(*text.yview()))
        def scroll_to(event):text.yview_moveto(max(0,min(1,event.y/max(1,scroll.winfo_height()))))
        scroll.bind("<Button-1>",scroll_to);scroll.bind("<B1-Motion>",scroll_to)
        text.pack(side="left",fill="both",expand=True)
        text.tag_configure("heading",foreground="#d9bf85",font=("Microsoft YaHei UI",9,"bold"),spacing3=5)
        text.tag_configure("lore",foreground="#bfc7d1",spacing1=3,spacing3=6)
        self.effect_widget = text
        source = None
        if lore_enabled:
            source = tk.Label(body, text="背景故事来源：影之诗官方网站", bg="#161b24",
                              fg="#8d9aa9", font=("Microsoft YaHei UI", 8))
        import tkinter.font as tkfont
        font = tkfont.Font(font=text.cget("font"))
        pixel_width = width - max(8, round(8*scale)) - 12
        available = max(90, self.root.winfo_screenheight() - art_height - round(220*scale))

        def render_text():
            lore = lore_enabled and self.tip_content == "lore"
            content = skill
            if switch is not None:
                switch.configure(text="查看卡牌效果" if lore else "查看背景故事")
            if lore:
                self.ensure_lore(cid)
                if official is not None:
                    content = effect_text(common.get("flavour_text")) or "这张卡暂无官方背景故事。"
                elif cid in self.lore_pending:
                    content = "正在读取官方背景故事…"
                else:
                    content = "背景故事暂时无法加载，稍后悬浮可重试。"
                source.pack(anchor="w", pady=(6, 0))
            elif source is not None:
                source.pack_forget()
            text.configure(state="normal")
            text.delete("1.0", "end")
            heading = "背景故事" if lore else "卡牌效果"
            text.insert("end", heading + "\n", "heading")
            text.insert("end", content, "lore" if lore else ())
            text.configure(state="disabled")
            text.yview_moveto(0)

            lines = 1
            for line in content.split("\n"):
                if not line:
                    lines += 1
                while line:
                    lo, hi = 1, len(line)
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        if font.measure(line[:mid]) <= pixel_width:
                            lo = mid
                        else:
                            hi = mid - 1
                    line = line[lo:]
                    lines += 1
            line_height = font.metrics("linespace") + 6
            rules.configure(height=min(available, max(round(80*scale), lines*line_height + 12)))

        if switch is not None:
            def toggle():
                self.tip_content = "effect" if self.tip_content == "lore" else "lore"
                render_text()
                self._position_tip(self.hover_row)
            switch.configure(command=toggle)
        render_text()

    def set_streaming(self, enabled):
        self.streaming=bool(enabled)
        if self.streaming and self.tip is not None and self.tip.winfo_exists():
            import stream_settings
            stream_settings.capture_style(self.tip)

    def hide(self):
        self.current=None
        self.tip_content = "effect"
        self._outside_since=None
        if self.tip and self.tip.winfo_exists():self.tip.withdraw()

    def clear_rows(self):
        self.hide()
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.hover_row = None
        # 保留 self.images（行背景图缓存）：整窗重建时直接复用，
        # 否则每行都要重新合成一次图，逐行出现就是用户看到的「闪烁」。

    def close(self):
        self.closed = True
        self.root.after_cancel(self.tick)
        self.clear_rows()
        if self.tip and self.tip.winfo_exists():self.tip.destroy()
        self.tip=self.tip_image=None


class CardRow(tk.Canvas):
    def __init__(self, manager, parent, cid, qty, meta, section, font, bold_font, color, rarity,
                 probability=None):
        self.manager, self.cid, self.qty, self.meta = manager, int(cid), qty, meta
        self.section, self.text_font, self.bold_font, self.color = section, font, bold_font, color
        self.probability = probability
        self._painted_size = None
        self._stats_layout = None
        row_height = max(30, font.metrics("linespace") + 10)
        super().__init__(parent, height=row_height, bg="#171c25", highlightthickness=2,
                         highlightbackground=rarity, bd=0, cursor="arrow")
        self.pack(fill="x", pady=1)
        self.photo = None
        self.stats_photo = None
        self._picture = self.create_image(0, 0, anchor="nw")
        self._stats = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", self._resize)
        self.bind("<Enter>", lambda e: manager.enter(self), add="+")
        self.bind("<Leave>", lambda e: manager.leave(self), add="+")
        manager.rows.setdefault(base_banner_id(self.cid), []).append(self)
        manager.ensure(self.cid)

    def config(self, cnf=None, **kwargs):
        qty = kwargs.pop("text", self.qty)
        probability = kwargs.pop("probability", self.probability)
        if cnf or kwargs:
            super().config(cnf, **kwargs)
        self.set_stats(qty, probability)

    def set_stats(self, qty, probability):
        if str(qty) == str(self.qty) and probability == self.probability:
            return
        self.qty, self.probability = qty, probability
        self._paint_stats()

    def refresh_font(self):
        height = max(30, self.text_font.metrics("linespace") + 10)
        self.configure(height=height)
        self.paint()

    def _resize(self, event):
        if (event.width, event.height) != self._painted_size:
            self.paint()

    def paint(self):
        if not self.winfo_exists():
            return
        inset = self.winfo_pixels(self.cget("highlightthickness"))
        width = self.winfo_width() - 2 * inset
        height = self.winfo_height() - 2 * inset
        if width < 80 or height < 12:
            return
        banner_path = artwork_path(base_banner_id(self.cid), ROW_BANNER_ART)
        played = self.section == "played"
        surface = "#a6adb5" if played else "#171c25"
        foreground = "#161c24" if played else "#f3f0e8"
        image = Image.new("RGB", (width, height), surface)
        draw = ImageDraw.Draw(image)
        size = self.text_font.actual("size")
        pixels = min(height - 8, max(11, round(abs(size) * (self.winfo_fpixels("1i") / 72 if size > 0 else 1))))
        font, bold = ui_font(pixels), ui_font(pixels, True)
        cost = str(self.meta.get("cost", 0))
        cost_width = max(24, round(draw.textlength("20", font=bold)) + 10)
        kind = {1: "随从", 2: "护符", 3: "护符", 4: "法术"}.get(self.meta.get("type"))
        info_size = max(10, pixels - 2)
        stat_right = width - 4
        padding = 4
        while True:
            info_font = ui_font(info_size, True)
            count_width = round(draw.textlength("×99", font=info_font))
            rate_width = round(draw.textlength("99.9%", font=info_font)) if self.section == "deck" else 0
            kind_width = round(draw.textlength("护符", font=info_font))
            gap = max(5, min(9, round(info_size / 2))) if rate_width else 0
            stat_left = stat_right - count_width - rate_width - gap - 2*padding
            if info_size <= 10 or stat_left - kind_width >= cost_width + 88:
                break
            info_size -= 1

        if banner_path is not None and stat_left > 0:
            background = self.manager.banner(banner_path, width, height, played, right_edge=stat_left)
            if background is not None:
                image.paste(background, (0, 0))
        draw.rectangle((3, 3, cost_width + 3, height - 4), fill=self.color)
        draw.text((3 + cost_width / 2, height / 2), cost, font=bold, fill="#111111", anchor="mm")

        stroke_fill = "#e1e5e9" if played else "#11161f"
        kind_right = stat_left - 8
        if kind:
            draw.text((kind_right, height / 2), kind, font=info_font,
                      fill=foreground, anchor="rm", stroke_width=1, stroke_fill=stroke_fill)

        x = cost_width + 9
        name_space = max(0, kind_right - kind_width - x - 7)
        name = self.meta.get("name") or f"#{self.cid}"
        if draw.textlength(name, font=font) > name_space:
            while name and draw.textlength(name + "…", font=font) > name_space:
                name = name[:-1]
            name = name + "…" if name else ""
        if name:
            draw.text((x, height / 2), name, font=font, fill=foreground, anchor="lm",
                      stroke_width=max(1, round(pixels / 11)),
                      stroke_fill=stroke_fill)
        photo = ImageTk.PhotoImage(image, master=self.manager.root)
        self.coords(self._picture, inset, inset)
        self.itemconfigure(self._picture, image=photo)
        self.photo = photo
        self._painted_size = self.winfo_width(), self.winfo_height()
        self._stats_layout = (inset, stat_left, stat_right, height, info_size,
                              count_width, rate_width, gap, padding)
        self._paint_stats()

    def _paint_stats(self):
        if self._stats_layout is None:
            return
        inset, left, right, height, size, count_width, rate_width, gap, padding = self._stats_layout
        quantity = str(self.qty).strip()
        count = f"×{quantity}" if quantity not in ("", "0", "1") else ""
        probability = str(self.probability) if self.section == "deck" and self.probability is not None else ""
        self.probability_box = None
        if left < 0 or not (count or probability):
            self.itemconfigure(self._stats, state="hidden")
            return
        width = right - left + 1
        image = Image.new("RGBA", (width, height))
        draw = ImageDraw.Draw(image)
        font = ui_font(size, True)
        center = height / 2
        rate_x = width - 1 - padding
        count_x = rate_x - rate_width - gap if probability else rate_x
        count_font = font
        if count:
            text_width = draw.textlength(count, font=font)
            if text_width > count_width:
                count_font = ui_font(max(7, int(size * count_width / text_width)), True)
        if probability:
            top, bottom = 0, height - 1
            self.probability_box = (left, top, right, bottom)
        else:
            bounds = draw.textbbox((count_x, center), count, font=count_font, anchor="rm")
            top, bottom = max(1, bounds[1] - 2), min(height - 2, bounds[3] + 2)
        draw.rectangle((0, top, width - 1, bottom), fill="#24384d", outline="#778599")
        if probability:
            draw.text((rate_x, center), probability, font=font, fill="#e0efff", anchor="rm")
        if count:
            if probability:
                divider = count_x + gap // 2
                draw.line((divider, 1, divider, height - 2), fill="#778599")
            draw.text((count_x, center), count, font=count_font, fill="#fff1d3", anchor="rm")
        photo = ImageTk.PhotoImage(image, master=self.manager.root)
        self.coords(self._stats, inset + left, inset)
        self.itemconfigure(self._stats, image=photo, state="normal")
        self.stats_photo = photo

    def destroy(self):
        if self.manager.hover_row is self:
            self.manager.clear_rows()
        key = base_banner_id(self.cid)
        rows = self.manager.rows.get(key, [])
        if self in rows:
            rows.remove(self)
            if not rows:
                self.manager.rows.pop(key, None)
        super().destroy()


@lru_cache(maxsize=32)
def ui_font(size, bold=False):
    return ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc" if bold
                              else "C:/Windows/Fonts/msyh.ttc", size)


def hover_image(image,meta,offset=0,scale=1.0):
    """Contain the source as-is; never squeeze axes or crop a card into a square."""
    image=image.convert("RGBA")
    if not meta.get("_native_art"):
        bounds=image.getchannel("A").getbbox()
        if bounds:image=image.crop(bounds)
    image=ImageOps.contain(image,(max(1,round(270*scale)),max(1,round(330*scale))),
                          method=Image.Resampling.LANCZOS)
    return image,0
