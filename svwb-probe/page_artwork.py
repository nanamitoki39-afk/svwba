"""A reversible console wallpaper preview. Every page samples one local background."""
import ctypes
from contextlib import contextmanager
from ctypes import wintypes as W
from pathlib import Path
import tkinter as tk
from ui_theme import SettingsScale, divider_lines
from console_surface import ConsoleSurface
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageTk
from tkinter import font as tkfont
from functools import lru_cache, wraps
from itertools import groupby
import os
import shutil
import subprocess
import threading
import time

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_EX_EDGES = 0x00020301
_WALLPAPER_SHARPEN = ImageFilter.UnsharpMask(radius=1, percent=40, threshold=4)
u = ctypes.windll.user32
u.GetWindowLongW.argtypes = (W.HWND, ctypes.c_int)
u.SetWindowLongW.argtypes = (W.HWND, ctypes.c_int, W.LONG)
u.SetWindowPos.argtypes = (W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT)
u.PostMessageW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)

@lru_cache(maxsize=48)
def label_font(family, bold, size):
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    files = (("seguisym.ttf",) if "Symbol" in family else
             ("msyhbd.ttc", "msyh.ttc") if bold else ("msyh.ttc", "segoeui.ttf"))
    for file in files:
        if (fonts / file).is_file():
            return ImageFont.truetype(str(fonts / file), size)
    return ImageFont.load_default(size=size)


def label_ink(widget, background, text, ink=None):
    image = background.copy()
    if not text:
        return image
    spec = tkfont.Font(root=widget, font=widget.cget("font"))
    fmt = spec.actual()
    size = int(fmt["size"])
    size = -size if size < 0 else round(size * widget.winfo_fpixels("1i") / 72)
    font = label_font(fmt["family"],fmt["weight"]=="bold",max(1,size))
    draw = ImageDraw.Draw(image)
    wrap = widget.winfo_pixels(widget.cget("wraplength"))
    lines = []
    for para in text.split("\n"):
        line = ""
        for char in para:
            if wrap and line and draw.textlength(line + char,font=font)>wrap:
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    line_height = spec.metrics("linespace")
    anchor = str(widget.cget("anchor"))
    block = line_height * len(lines)
    y = 0 if anchor.startswith("n") else image.height-block if anchor.startswith("s") else (image.height-block)/2
    ascent, descent = font.getmetrics()
    for line in lines:
        runs = [(label_font("Segoe UI Symbol",False,max(1,size)) if symbol else font, "".join(chars))
                for symbol,chars in groupby(line, lambda ch: ch in "⚙♫♪🔓🔒✕")]
        width = sum(draw.textlength(run,font=face) for face,run in runs)
        x = 2 if "w" in anchor else image.width-width-2 if anchor in ("e","ne","se") else (image.width-width)/2
        baseline = y+(line_height-ascent-descent)/2+ascent
        for face,run in runs:
            draw.text((x,baseline),run,font=face,anchor="ls",
                      fill=tuple(v//257 for v in widget.winfo_rgb(ink or widget.cget("fg"))))
            x += draw.textlength(run,font=face)
        y+=line_height
    return image


def native_caption(page):
    """Solid pages use the same surface up to the native window controls."""
    if page.overrideredirect():
        return
    try:
        hwnd = int(page.frame(),16)
        if not hwnd:
            return
        background = page.cget("bg")
        colors = getattr(page,"_art_theme_colors",{})
        foreground = colors.get("#efe9dc","#efe9dc")
        key = (hwnd, str(background), foreground)
        if getattr(page,"_native_caption_colors",None) == key:
            return
        if getattr(page, "_art_settings", False):
            flags = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if flags & WS_EX_EDGES:
                u.SetWindowLongW(hwnd, GWL_EXSTYLE, flags & ~WS_EX_EDGES)
                u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)
        def colorref(color):
            return sum((component // 257) << (8*i)
                       for i,component in enumerate(page.winfo_rgb(color)))
        dark = sum(page.winfo_rgb(background)) < 98304
        for attr, value in ((20,int(dark)), (34,0xfffffffe),
                            (35,colorref(background)), (36,colorref(foreground))):
            data = W.DWORD(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(W.HWND(hwnd),attr,ctypes.byref(data),ctypes.sizeof(data))
        page._native_caption_colors = key
    except (AttributeError, OSError, ValueError, tk.TclError):
        pass


def eligible(page,root):
    if page is root:
        return bool(getattr(root,"_art_console",False) or getattr(root,"_art_settings",False))
    if page.overrideredirect():
        return False
    w=page
    while w is not root and w is not None:
        if isinstance(w,tk.Toplevel):
            title=w.title()
            if getattr(w,"_art_settings",False) or any(part in title for part in
                    ("设置","设定","字幕样式","快捷键","控制台背景","加载画面","陪玩聊天")):
                return True
        w=w.master
    return False


def settings_page(page):
    if getattr(page, "_art_settings", False):
        return
    page._art_settings = True
    page.withdraw()
    from ui_theme import register_dialog, theme_window, watch_console_theme
    register_dialog(page)
    theme_window(page)
    watch_console_theme(page)
    page.after_idle(lambda: show_dialog(page))
    root=page._root()
    if getattr(root,"_art_console",False):
        return
    # Secondary processes follow the setting only for their own settings dialogs.
    import splash_gallery
    observe(root)
    timer = None
    def follow():
        nonlocal timer
        if not page.winfo_exists():return
        cfg=splash_gallery.settings()
        key=cfg.get("console")
        state=(key, cfg.get("console_motion", True), splash_gallery.frame_limit(cfg, "console"))
        if state!=getattr(root,"_external_art_setting",None):
            root._external_art_setting=state
            try:
                apply_background(root, splash_gallery.path_for(key) if key else None, *state[1:])
            except (OSError,ValueError,TypeError):pass
        if getattr(root,"_art_preview",None) and page not in root._art_preview.sizes:
            root._art_preview.schedule(page)
        timer = page.after(1500,follow)
    def stop(event):
        if event.widget is page and timer is not None:
            page.after_cancel(timer)
    page.bind("<Destroy>",stop,add="+")
    follow()


def observe(root):
    if getattr(root, "_art_observed", False):
        return
    root._art_observed = True
    def changed(event):
        w = event.widget
        if not isinstance(w, (tk.Tk, tk.Toplevel)) or w.overrideredirect() and w is not root:
            return
        if event.type == tk.EventType.Configure:
            size = event.width, event.height
            if getattr(w, "_art_window_size", None) == size:
                return
            w._art_window_size = size
        if event.type == tk.EventType.Map and eligible(w,root):
            native_caption(w)
        preview = getattr(root, "_art_preview", None)
        if preview:
            preview.schedule(w)
    root.bind_all("<Map>", changed, add="+")
    root.bind_all("<Configure>", changed, add="+")


def allocation_failed(error):
    if isinstance(error, MemoryError):
        return True
    message = str(error).lower()
    return any(hint in message for hint in ("out of memory", "not enough memory", "not enough free memory",
                                             "cannot allocate memory", "can't allocate", "unable to allocate"))


def protect_art(method):
    @wraps(method)
    def guarded(host, *args, **kwargs):
        preview = host.preview if isinstance(host, DeckViewport) else host
        if preview.suspended:
            return
        try:
            return method(host, *args, **kwargs)
        except (MemoryError, tk.TclError, OSError, RuntimeError) as error:
            if not allocation_failed(error):
                raise
            preview.suspend()
    return guarded


def apply_background(root, path, dynamic=True, fps=20):
    current=getattr(root,"_art_preview",None)
    if current:
        if path is None:
            current.close()
            return False
        current.set_source(path, dynamic, fps)
        return True
    if path is not None:
        return switch(root, path, dynamic, fps)
    return False


def switch(root, path, dynamic=True, fps=20):
    try:
        preview = Preview(root, path, dynamic, fps)
    except (MemoryError, tk.TclError, OSError, RuntimeError) as error:
        if not allocation_failed(error):
            raise
        print("背景暂停：可用内存不足，已使用主题底色", flush=True)
        return False
    root._art_preview = preview
    observe(root)
    preview.schedule(root)
    for w in root.winfo_children():
        if isinstance(w, tk.Toplevel) and w.winfo_viewable():
            preview.schedule(w)
    return True


def dialog_header(window):
    """Install a single client title bar before the first map."""
    if window.overrideredirect() or window.grid_slaves():
        return
    hwnd = int(window.frame(), 16)
    style = u.GetWindowLongW(hwnd, GWL_STYLE)
    if style & WS_CAPTION != WS_CAPTION:
        return
    children = window.pack_slaves()
    bar = tk.Frame(window, bg="#12161d")
    options = {"before": children[0]} if children else {}
    bar.pack(fill="x", **options)
    label = tk.Label(bar, text=window.title(), bg="#12161d", fg="#c9a86a",
                     font=("Microsoft YaHei UI", 10, "bold"), anchor="w", cursor="fleur")
    label.pack(side="left", fill="x", expand=True, padx=12, pady=5)

    def button(text, action):
        tk.Button(bar, text=text, command=action, bg="#12161d", fg="#b6a075",
                  relief="flat", bd=0, padx=8, font=("Microsoft YaHei UI", 10),
                  cursor="hand2").pack(side="right")

    button("×", lambda: u.PostMessageW(hwnd, 0x0010, 0, 0))
    if style & 0x10000:
        button("□", lambda: u.PostMessageW(hwnd, 0x0112,
                0xF120 if window.state() == "zoomed" else 0xF030, 0))
    if style & 0x20000:
        button("−", lambda: u.PostMessageW(hwnd, 0x0112, 0xF020, 0))

    def drag(event):
        u.ReleaseCapture()
        position = (event.y_root & 65535) << 16 | (event.x_root & 65535)
        u.PostMessageW(hwnd, 0x00A1, 2, position)
    for widget in (bar, label):
        widget.bind("<ButtonPress-1>", drag)
    bar._dialog_header = True
    from ui_theme import divider, paint_console, polish
    divider(window).pack(fill="x", padx=14, **options)
    u.SetWindowLongW(hwnd, GWL_STYLE, style & ~WS_CAPTION)
    extended = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
    u.SetWindowLongW(hwnd, GWL_EXSTYLE, extended & ~WS_EX_EDGES)
    u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)
    polish(bar)
    paint_console(bar, getattr(window, "_art_theme_colors", {}))


def flush_dialog_frame(window):
    """Complete the first native paint before the layered window becomes opaque."""
    if not window.winfo_viewable():
        return
    try:
        hwnd = int(window.frame(), 16)
        redraw = u.RedrawWindow
        redraw.argtypes = (W.HWND, ctypes.POINTER(W.RECT), W.HRGN, W.UINT)
        redraw.restype = W.BOOL
        # Invalidate and synchronously paint the entire window and its children.
        redraw(hwnd, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0100 | 0x0400)
        ctypes.windll.dwmapi.DwmFlush()
    except (AttributeError, OSError, ValueError, tk.TclError):
        pass


def show_dialog(window, prepare=None):
    if (not window.winfo_exists() or getattr(window, "_dialog_showing", False)
            or getattr(window, "_dialog_presented", False)):
        return
    window._dialog_showing = True
    window._dialog_layout_pending = True
    alpha = window.attributes("-alpha")
    window.attributes("-alpha", 0)

    def reveal():
        if window.winfo_exists():
            try:
                native_caption(window)
                dialog_header(window)
                if prepare is not None:
                    prepare()
                from ui_theme import paint_console, polish
                if not getattr(window, "_svwb_polished", False):
                    polish(window)
                    window._svwb_polished = True
                colors = getattr(window, "_art_theme_colors",
                                 getattr(window._root(), "_art_theme_colors", {}))
                paint_console(window, colors)
                window.update_idletasks()
                window._dialog_layout_pending = False
                preview = getattr(window._root(), "_art_preview", None)
                if preview is not None and eligible(window, preview.root):
                    preview.paint_now(window)
                    window.update_idletasks()
                flush_dialog_frame(window)
            finally:
                window._dialog_layout_pending = False
                if window.winfo_exists():
                    window.attributes("-alpha", alpha)
                    window._dialog_presented = True
                    window.lift()
                window._dialog_showing = False

    if window.winfo_ismapped():
        window.after_idle(reveal)
    else:
        def mapped(event):
            if event.widget is window:
                window.unbind("<Map>", token)
                window.after_idle(reveal)
        token = window.bind("<Map>", mapped, add="+")
        window.deiconify()


def show_console(root):
    preview = getattr(root, "_art_preview", None)
    if preview is None:
        root.deiconify()
        return
    alpha = root.attributes("-alpha")
    root.attributes("-alpha", 0)
    try:
        root.deiconify()
        root.update_idletasks()
        preview.paint_now(root)
        root.update_idletasks()
    finally:
        if root.winfo_exists():
            root.attributes("-alpha", alpha)


def scroll_background(canvas, scrollbar):
    """Pin the art before the canvas draws the new scroll position."""
    def pin():
        preview = getattr(canvas._root(), "_art_preview", None)
        if preview is not None:
            preview.scrolled(canvas)

    def scroll(*args):
        canvas.yview(*args)
        pin()

    def report(first, last):
        scrollbar.set(first, last)
        pin()

    scrollbar.configure(command=scroll)
    canvas.configure(yscrollcommand=report)
    return scroll


@contextmanager
def settings_layout(window, viewport, previous=None):
    """Replace a settings section without drawing either layout mid-transition."""
    preview = getattr(window._root(), "_art_preview", None)
    window._art_switching_section = True
    try:
        if preview is not None and previous is not None:
            preview.release_settings_section(previous)
        yield
        if window.winfo_viewable():
            window.update_idletasks()
        viewport.yview_moveto(0)
        if window.winfo_viewable():
            window.update_idletasks()
    finally:
        window._art_switching_section = False
        if window.winfo_exists() and preview is not None and not preview.suspended:
            preview.paint_now(window)
            if window.winfo_viewable():
                window.update_idletasks()


def fit_backdrop(image, size, solid, tint, resample):
    backdrop = ImageOps.fit(image, size, method=resample, centering=(.55, .4))
    return Image.composite(solid, backdrop, tint)


def surface_shade(ink, base):
    light = sum(base) > 390
    left, right = (.84, .65) if light else (.77, .62)
    ramp = Image.linear_gradient("L").rotate(90).resize(ink.size)
    tint = ramp.point(lambda value: round(255 * left + (right - left) * value))
    color = Image.new("RGBA", ink.size, base)
    color.putalpha(tint)
    shade = Image.alpha_composite(color, ink)
    return shade.convert("RGB"), shade.getchannel("A")


class VideoFrames:
    """Decode on a worker and keep only the newest frame for Tk."""

    def __init__(self, executable, path, fps, width):
        self.executable = executable
        self.path = path
        self.fps = fps
        self.size = (width, width * 9 // 16)
        self.process = None
        self.stop_event = None
        self.latest = None
        self.console = None
        self.failed = False
        self.memory_pressure = False

    def start(self):
        if self.process is not None or self.failed:
            return
        width, height = self.size
        args = [
            self.executable, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-stream_loop", "-1", "-threads", "2", "-i", str(self.path), "-an",
            "-filter_threads", "1",
            "-vf", f"fps={self.fps},scale={width}:{height}:flags=bicubic",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
        ]
        try:
            process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self.failed = True
            return
        stop_event = threading.Event()
        self.process, self.stop_event = process, stop_event
        threading.Thread(target=self.read, args=(process, stop_event), daemon=True).start()

    def read(self, process, stop_event):
        width, height = self.size
        length = width * height * 3
        interval = 1 / self.fps
        deadline = time.monotonic()
        number = 0
        try:
            with process.stdout as stream:
                while not stop_event.is_set():
                    frame = stream.read(length)
                    if len(frame) != length:
                        break
                    image = Image.frombytes("RGB", self.size, frame)
                    console = self.console
                    backdrop = None
                    if console is not None:
                        key, solid, tint, notify = console
                        size, _ = key
                        large_surface = size[0] * size[1] > 540 * 540
                        quality = (Image.Resampling.BILINEAR if self.fps > 30 and large_surface
                                   else Image.Resampling.BICUBIC)
                        backdrop = fit_backdrop(image, size, solid, tint, quality)
                        backdrop = backdrop.tobytes("raw", "BGRX")
                    now = time.monotonic()
                    if stop_event.wait(max(0, deadline - now)):
                        break
                    number += 1
                    self.latest = (stop_event, number, image, console, backdrop)
                    if backdrop is not None:
                        notify()
                    deadline = max(deadline + interval, now)
        except MemoryError:
            self.memory_pressure = True
        except OSError as error:
            self.memory_pressure = allocation_failed(error)
        finally:
            if not stop_event.is_set():
                self.failed = True
            process.wait()

    def take(self):
        latest = self.latest
        if latest is not None and latest[0] is self.stop_event:
            return latest
        return None

    def stop(self):
        process = self.process
        if process is not None:
            self.stop_event.set()
            self.process = self.stop_event = None
            self.latest = None
            try:
                process.terminate()
            except OSError:
                pass


def video_for(path, fps, width):
    path = Path(path)
    for extension in (".hd.mp4", ".mp4"):
        video = path.with_suffix(extension)
        if video.is_file():
            executable = shutil.which("ffmpeg")
            if executable:
                return VideoFrames(executable, video, fps, width)
            break
    return None


class DeckViewport:
    """The deck list paints only the visible part of its scrolling canvas."""

    def __init__(self, preview, page, viewport):
        self.preview, self.page, self.viewport = preview, page, viewport
        self.frame = tk.Frame(viewport, bg=page.cget("bg"), bd=0, highlightthickness=0)
        self.frame._art_layer = True
        try:
            self.surface = ConsoleSurface(self.frame, self.present)
        except OSError:
            self.frame.destroy()
            raise
        self.items = set()
        self.cached = None
        self.chrome = None
        self.job = None
        self.destroy_hook = page.bind("<Destroy>", self.destroyed, add="+")

    def destroyed(self, event=None):
        if event is not None and event.widget is not self.page:
            return
        if self.job is not None:
            self.preview.root.after_cancel(self.job)
            self.job = None

    def present(self):
        self.preview.present_video_frame(self.surface)

    def close(self):
        self.destroyed()
        if self.page.winfo_exists():
            self.page.unbind("<Destroy>", self.destroy_hook)
        if self.frame.winfo_exists():
            self.frame.destroy()

    def schedule(self):
        if self.job is None:
            self.job = self.preview.root.after(1, self.paint)

    @protect_art
    def paint(self):
        self.job = None
        if not self.viewport.winfo_viewable():
            return
        size = self.viewport.winfo_width(), self.viewport.winfo_height()
        if min(size) < 3:
            return
        preview = self.preview
        px, py = self.viewport.winfo_rootx(), self.viewport.winfo_rooty()
        ink = Image.new("RGBA", size)
        previous, self.items = self.items, set()

        def visit(container):
            for widget in container.winfo_children():
                if getattr(widget, "_art_layer", False) or not widget.winfo_ismapped():
                    continue
                x, y = widget.winfo_rootx() - px, widget.winfo_rooty() - py
                width, height = widget.winfo_width(), widget.winfo_height()
                if x >= size[0] or y >= size[1] or x + width <= 0 or y + height <= 0:
                    continue
                if isinstance(widget, (tk.Label, tk.Button)):
                    self.items.add(widget)
                    state = preview.control_state(widget)
                    preview.labels[widget] = None, state
                    art = preview.control_ink(widget, (width, height), state)
                    art = art.crop((max(-x, 0), max(-y, 0),
                                    min(width, size[0]-x), min(height, size[1]-y)))
                    ink.alpha_composite(art, (max(x, 0), max(y, 0)))
                visit(widget)

        visit(self.viewport)
        for widget in previous - self.items:
            preview.labels.pop(widget, None)
        background = self.page.cget("bg")
        base = tuple(c // 257 for c in self.page.winfo_rgb(background))
        solid, tint = surface_shade(ink, base)
        key = size, background
        if self.cached is None or self.surface.size != size or preview.video is None:
            poster = fit_backdrop(preview.image, size, solid, tint, Image.Resampling.BICUBIC)
            self.surface.present(size, poster.tobytes("raw", "BGRX"))
        self.cached = key, solid, tint, self.surface.notify
        if not self.frame.winfo_manager():
            self.frame.place(x=0, y=0, relwidth=1, relheight=1)
            tk.Misc.lift(self.frame)
        if preview.video is not None:
            preview.video.console = self.cached


class Preview:
    def __init__(self, root, path, dynamic=True, fps=20):
        self.root = root
        self.suspended = False
        self.closed = False
        self.frame_interval = 1 / fps
        self.source_path = Path(path)
        width = 1280 if root.winfo_height() > 540 else 960
        self.video = video_for(path, fps, width) if dynamic else None
        poster = self.source_path.with_suffix(".hd.jpg") if self.video else self.source_path
        self.animation = None
        self.load_image(poster if poster.is_file() else self.source_path, dynamic and not self.video)
        self.last_video_frame = None
        self.prepared_console = None
        self.shared_surface = bool(getattr(root, "_art_console", False))
        self.console_items = {}
        self.console_dividers = []
        self.console_canvas = None
        self.console_surface = None
        self.presented_console_frame = None
        self.console_ink = None
        self.console_ink_job = None
        self.deck_art = None
        self.console_over = self.console_pressed = None
        self.console_events = {}
        if self.shared_surface:
            canvas = tk.Frame(root, bd=0, highlightthickness=0, takefocus=False)
            canvas._art_layer = True
            try:
                self.console_surface = ConsoleSurface(canvas, self.present_video_frame)
            except OSError:
                canvas.destroy()
                self.shared_surface = False
            else:
                self.console_canvas = canvas
                for sequence in ("<Enter>", "<Leave>", "<ButtonPress-1>", "<ButtonRelease-1>",
                                 "<FocusIn>", "<FocusOut>"):
                    self.console_events[sequence] = root.bind_all(
                        sequence, self.console_control_event, add="+")
        self.frame_id=0
        self.animation_job=None
        self.next_frame=time.monotonic()+.12
        self.ink_cache={}
        self.pending = {}
        self.rects = {}
        self.layers = {}
        self.page_layers = {}
        self.frame_borders = {}
        self.dividers = set()
        self.sliders = set()
        self.chat_canvases = set()
        self.scroll_positions = {}
        self.scroll_jobs = {}
        self.labels = {}
        self.label_job = root.after(350, self.update_labels)
        self.photos = {}
        self.sizes = {}
        self.destroy_hook=root.bind_all("<Destroy>",self.forgotten,add="+")
        self.hook = root.bind_all("<Map>", self.mapped, add="+")
        self.unmap_hook = root.bind_all("<Unmap>", self.mapped, add="+")
        self.geometry_hook = root.bind_all("<Configure>", self.mapped, add="+")

        if self.animation or self.video:
            self.animation_job=root.after(150,self.animate)

    def load_image(self, path, dynamic):
        source = Image.open(path)
        try:
            self.image = source.convert("RGB")
            if dynamic and getattr(source, "n_frames", 1) > 1:
                self.animation = source
        finally:
            if source is not self.animation:
                source.close()

    @protect_art
    def set_source(self, path, dynamic, fps):
        source_path = Path(path)
        width = 1280 if self.root.winfo_height() > 540 else 960
        video = video_for(source_path, fps, width) if dynamic else None
        poster = source_path.with_suffix(".hd.jpg") if video is not None else source_path
        source = Image.open(poster if poster.is_file() else source_path)
        try:
            image = source.convert("RGB")
            animate = dynamic and video is None and getattr(source, "n_frames", 1) > 1
        except BaseException:
            source.close()
            raise
        if not animate:
            source.close()
        self.stop_animation()
        self.source_path, self.image, self.video = source_path, image, video
        self.animation = source if animate else None
        self.frame_interval = 1 / fps
        self.next_frame = time.monotonic()
        self.prepared_console = None
        self.frame_id += 1
        if self.deck_art is not None:
            self.deck_art.cached = None
        for page in tuple(self.sizes):
            self.schedule(page)
        if self.animation is not None or self.video is not None:
            self.animation_job = self.root.after(100, self.animate)

    @protect_art
    def animate(self):
        self.animation_job=None
        visible = [page for page in self.sizes if page.winfo_exists() and page.winfo_viewable()]
        if self.video is not None and self.shared_surface and not visible:
            self.video.console = None
        if visible:
            now=time.monotonic()
            if self.next_frame > now:
                self.animation_job=self.root.after(max(1, round((self.next_frame-now)*1000)),self.animate)
                return
            if self.video is not None and self.video.memory_pressure:
                self.suspend()
                return
            if self.video is not None and self.video.failed:
                self.video.stop()
                self.video = None
                self.last_video_frame = None
                self.prepared_console = None
                self.next_frame = now
                try:
                    self.load_image(self.source_path, True)
                except (OSError, ValueError):
                    return
            if self.video is not None:
                self.video.start()
                frame = self.video.take()
                if frame is None or frame[:2] == self.last_video_frame:
                    self.animation_job = self.root.after(2, self.animate)
                    return
                self.image = frame[2]
                self.prepared_console = frame[3], frame[4]
                self.last_video_frame = frame[:2]
            elif self.animation is not None:
                decoder = self.animation
                try:
                    for _ in range(3):
                        if self.next_frame > now:
                            break
                        decoder.seek((decoder.tell() + 1) % decoder.n_frames)
                        decoder.load()
                        self.next_frame += max(.001, (decoder.info.get("duration") or 67) / 1000)
                    self.image = decoder.convert("RGB")
                except (OSError, EOFError, ValueError):
                    decoder.close()
                    self.animation = None
                    return
            else:
                return
            self.frame_id += 1
            try:
                focus=self.root.focus_displayof()
                front=focus.winfo_toplevel() if focus is not None else None
            except (tk.TclError, KeyError):
                front=None
            for page in visible:
                if self.video is not None and self.deck_art is not None and page is self.deck_art.page:
                    continue
                # Other visible dialogs share the decoder and repaint less often.
                if page is not self.root and self.frame_interval < 1 / 30 and self.frame_id % 3:
                    continue
                if front in visible and page is not front and self.frame_id % 3:
                    continue
                if page not in self.pending and not (page is self.root and self.shared_surface and self.video):
                    self.paint(page, animated=True)
            if self.next_frame<now-.3:self.next_frame=now
        else:
            if self.video is not None:
                self.video.stop()
                self.last_video_frame = None
            self.next_frame=time.monotonic()
        if visible:
            finished=time.monotonic()
            work=finished-now
            # At 60 fps, let inexpensive frames use the full frame interval.
            # When painting is costly, reserve time for the other Tk callbacks.
            rest = work / 3 if self.frame_interval < 1 / 30 else work
            if self.video is not None:
                # The worker is already paced. Never synchronously decode catch-up frames.
                delay = max(self.frame_interval - work, .001)
            else:
                delay = max(self.frame_interval-work, rest, self.next_frame-finished, .001)
        else:
            delay=.5
        self.animation_job=self.root.after(max(1,round(delay*1000)),self.animate)

    def forgotten(self,event):
        w=event.widget
        if w is self.root:
            self.stop_animation()
        self.ink_cache.pop(w,None)
        self.page_layers.pop(w, None)
        if self.console_items.pop(w, None) is not None:
            self.schedule_console_ink()
        if self.deck_art is not None:
            if w is self.deck_art.page:
                self.deck_art = None
                if self.video is not None:
                    self.video.console = None
                if self.root.winfo_exists():
                    self.schedule(self.root)
            elif w in self.deck_art.items:
                self.deck_art.items.discard(w)
        overlay=self.layers.pop(w,None)
        if overlay is not None and overlay.master is not w and overlay.winfo_exists():
            overlay.destroy()
        for store in (self.rects,self.photos,self.sizes,self.labels,self.frame_borders):
            store.pop(w,None)
        self.dividers.discard(w)
        self.sliders.discard(w)
        self.chat_canvases.discard(w)
        self.scroll_positions.pop(w, None)
        for jobs in (self.pending, self.scroll_jobs):
            job = jobs.pop(w, None)
            if job is not None:
                self.root.after_cancel(job)

    def release_settings_section(self, section):
        page = section.winfo_toplevel()
        tracked = self.page_layers.get(page)
        remaining = [section]
        while remaining:
            widget = remaining.pop()
            if getattr(widget, "_art_layer", False):
                continue
            remaining.extend(child for child in widget.winfo_children() if not isinstance(child, tk.Toplevel))
            if tracked is not None:
                tracked.discard(widget)
            layer = self.layers.pop(widget, None)
            self.photos.pop(widget, None)
            self.labels.pop(widget, None)
            self.ink_cache.pop(widget, None)
            if layer is not None and layer.winfo_exists():
                layer.destroy()
            if widget in self.sliders:
                self.sliders.discard(widget)
                widget.set_backdrop(None)
            if widget in self.dividers:
                self.dividers.discard(widget)
                widget._divider_backdrop = None
            if widget in self.chat_canvases:
                self.chat_canvases.discard(widget)
                self.scroll_positions.pop(widget, None)
                widget.delete("page_art")

    @protect_art
    def update_labels(self):
        for w,(background,last) in list(self.labels.items()):
            if w.winfo_exists() and self.control_state(w)!=last:
                self.draw_control(w,background)
        self.label_job=self.root.after(350,self.update_labels)

    def control_state(self,w):
        if w in self.console_items or self.deck_art is not None and w in self.deck_art.items:
            hover, pressed = w is self.console_over, w is self.console_pressed
        else:
            layer = self.layers[w]
            hover, pressed = getattr(layer, "_hover", False), getattr(layer, "_pressed", False)
        checked = None
        if isinstance(w,(tk.Checkbutton,tk.Radiobutton)):
            option = "onvalue" if isinstance(w,tk.Checkbutton) else "value"
            try:
                checked = str(w.getvar(w.cget("variable"))) == str(w.cget(option))
            except tk.TclError:
                checked = False
        return (str(w.cget("text")),str(w.cget("fg")),str(w.cget("state")),
                bool(hover),bool(pressed),
                str(w.cget("bg")),str(w)==str(w.tk.call("focus")),checked)

    def show_image(self, owner, label, image):
        photo=self.photos.get(owner)
        if photo is not None and (photo.width(), photo.height())==image.size:
            photo.paste(image)
        else:
            photo=ImageTk.PhotoImage(image,master=label)
            label.configure(image=photo)
            self.photos[owner]=photo

    @protect_art
    def draw_control(self,w,back):
        on_console = w in self.console_items
        state=self.control_state(w)
        if self.deck_art is not None and w in self.deck_art.items:
            self.deck_art.schedule()
            self.labels[w] = back, state
            return
        size = w.winfo_width(), w.winfo_height()
        previous = self.ink_cache.get(w)
        overlay = self.control_ink(w, size, state)
        if on_console:
            if previous is not self.ink_cache[w]:
                self.schedule_console_ink()
        else:
            layer = self.layers[w]
            x, y, width, height = layer._art_placement
            if (x, y, width, height) != (0, 0, *size):
                overlay = overlay.crop((x, y, x + width, y + height))
            im=back.copy()
            im.paste(overlay,mask=overlay.getchannel("A"))
            self.show_image(w,layer,im)
        self.labels[w]=back,state

    def control_ink(self, w, size, state):
        text,ink,enabled,hover,pressed,color,focus,checked=state
        key=(state,size,str(w.cget("font")),str(w.winfo_toplevel().cget("bg")))
        cached=self.ink_cache.get(w)
        if cached and cached[0]==key:
            overlay=cached[1]
        else:
            im=Image.new("RGBA",size)
            if isinstance(w,tk.Button):
                page=w.winfo_toplevel()
                light=sum(page.winfo_rgb(page.cget("bg")))>100000
                colors=getattr(page,"_art_theme_colors",getattr(self.root,"_art_theme_colors",{}))
                accent=colors.get("#c9a86a","#896941" if light else "#e7ce94")
                if (light and sum(w.winfo_rgb(ink))>125000) or (not light and sum(w.winfo_rgb(ink))<55000):
                    ink=accent
                tint=Image.new("RGBA",im.size)
                draw=ImageDraw.Draw(tint)
                rgb=tuple(v//257 for v in w.winfo_rgb(accent))
                strength=64 if pressed else 46 if hover else 22
                if enabled=="disabled": strength=10
                if min(im.size)>3:
                    draw.rounded_rectangle((1,1,im.width-2,im.height-2),radius=min(7,im.height//3),
                        fill=(*rgb,strength),outline=(*rgb,170 if hover or focus else 85),width=1)
                im=tint
            if checked is None:
                im=label_ink(w,im,text,ink)
            else:
                size=min(im.height-4,max(8,round(w.winfo_fpixels("1i")*.09)))
                offset=min(im.width, size+7)
                if offset<im.width:
                    caption=label_ink(w,im.crop((offset,0,im.width,im.height)),text,ink)
                    im.paste(caption,(offset,0))
                if size>3 and im.width>size+2:
                    draw=ImageDraw.Draw(im)
                    colors=getattr(w.winfo_toplevel(),"_art_theme_colors",{})
                    edge=colors.get("#c9a86a","#d9bf85")
                    top=(im.height-size)//2
                    bounds=(2,top,2+size,top+size)
                    if isinstance(w,tk.Radiobutton):
                        draw.ellipse(bounds,outline=edge,width=1)
                        if checked: draw.ellipse((5,top+3,size-1,top+size-3),fill=edge)
                    else:
                        draw.rounded_rectangle(bounds,radius=2,outline=edge,width=1)
                        if checked:
                            draw.line([(4,top+size//2),(2+size//2,top+size-2),(size,top+2)],
                                      fill=edge,width=max(1,size//6))
                    if focus:draw.line((offset,im.height-2,im.width-2,im.height-2),fill=edge)
            overlay=im
            self.ink_cache[w]=key,overlay
        return overlay

    def schedule_console_ink(self):
        if self.console_ink_job is None and self.console_canvas.winfo_exists():
            self.console_ink_job = self.root.after_idle(self.paint_console_ink)

    @protect_art
    def paint_console_ink(self):
        self.console_ink_job = None
        if not self.console_canvas.winfo_exists() or self.console_surface.size is None:
            return
        size = self.console_surface.size
        ink = Image.new("RGBA", size)
        draw = ImageDraw.Draw(ink)
        for widget, x, y, width in self.console_dividers:
            colors = getattr(widget, "_divider_colors", {})
            lines, diamond = divider_lines(width, x, y)
            if diamond:
                draw.polygon(diamond, fill=colors.get("#55422b", "#55422b"),
                             outline=colors.get("#c5a56b", "#c5a56b"))
                for coords, shade in lines:
                    draw.line(coords, fill=colors.get(shade, shade))
        for widget, (x, y) in self.console_items.items():
            cached = self.ink_cache.get(widget)
            if cached is not None:
                layer = cached[1]
                if x < 0 or y < 0:
                    layer = layer.crop((max(-x, 0), max(-y, 0), layer.width, layer.height))
                ink.alpha_composite(layer, (max(x, 0), max(y, 0)))
        self.console_ink = ink
        # Opacity and text are fixed until layout/hover changes. Blend them
        # together once so each video frame needs only one RGB composite.
        solid, tint = self.console_tint(self.root._art_base, self.root._art_tint)
        if self.video is not None and not self.deck_owns_video():
            self.video.console = self.root._art_tint_key, solid, tint, self.console_surface.notify
        if self.video is None or self.presented_console_frame is None or self.deck_owns_video():
            self.sizes.pop(self.root, None)
            self.paint(self.root, animated=True)

    def console_tint(self, solid, tint):
        if self.console_ink is None or self.console_ink.size != solid.size:
            return solid, tint
        colored = solid.convert("RGBA")
        colored.putalpha(tint)
        shade = Image.alpha_composite(colored, self.console_ink)
        return shade.convert("RGB"), shade.getchannel("A")

    def deck_owns_video(self):
        return self.deck_art is not None and self.deck_art.surface.visible()

    @protect_art
    def present_video_frame(self, surface=None):
        video = self.video
        surface = surface or self.console_surface
        if video is None or not surface.visible():
            return
        frame = video.take()
        if frame is None:
            return
        epoch, index, _, shade, pixels = frame
        stamp = epoch, index
        if (pixels is not None and shade is video.console and shade[3] == surface.notify
                and stamp != self.presented_console_frame):
            self.presented_console_frame = stamp
            key, _, _, _ = shade
            size, _ = key
            surface.present(size, pixels, immediate=False)

    def console_control_event(self, event):
        widget = event.widget
        if event.type == tk.EventType.ButtonRelease:
            pressed, self.console_pressed = self.console_pressed, None
            if pressed is not widget and (pressed in self.console_items or
                    self.deck_art is not None and pressed in self.deck_art.items):
                self.draw_control(pressed, None)
        if widget not in self.console_items and (self.deck_art is None or widget not in self.deck_art.items):
            return
        if event.type == tk.EventType.Enter:
            self.console_over = widget
        elif event.type == tk.EventType.Leave and self.console_over is widget:
            self.console_over = None
        elif event.type == tk.EventType.ButtonPress:
            self.console_pressed = widget
        self.draw_control(widget, None)

    def cover_control(self,w,image,placement):
        c=self.layers.get(w)
        if c is None:
            # Sibling covering the complete outer bounds, including the native
            # Windows button inset. The original widget keeps its natural size.
            common = dict(bd=0, highlightthickness=0, cursor=w.cget("cursor"), takefocus=False)
            c = tk.Label(w.master, padx=0, pady=0, anchor="nw", bg=w.cget("bg"), **common)
            c._art_layer=True
            self.layers[w]=c
            def forward(e,seq):
                placement = getattr(c, "_art_placement", None)
                if not w.winfo_exists() or placement is None:
                    return
                if seq in ("<Enter>","<Leave>"):
                    c._hover=seq=="<Enter>"
                if seq in ("<ButtonPress-1>","<ButtonRelease-1>"):
                    c._pressed=seq=="<ButtonPress-1>"
                x, y, _, _ = placement
                w.event_generate(seq,x=e.x+x,y=e.y+y,**({"delta":e.delta} if seq=="<MouseWheel>" else {}))
                if w.winfo_exists() and w in self.labels:
                    self.draw_control(w,self.labels[w][0])
                return "break"
            for seq in ("<Enter>","<Leave>","<ButtonPress-1>","<B1-Motion>","<ButtonRelease-1>","<Button-3>","<MouseWheel>"):
                c.bind(seq,lambda e,s=seq:forward(e,s))
        changed = getattr(c, "_art_placement", None) != placement
        c._art_placement = placement
        self.draw_control(w,image)
        if changed:
            x, y, width, height = placement
            c.place(in_=w, x=x, y=y, width=width, height=height, bordermode="outside")
            tk.Misc.lift(c, w)

    def paint_console(self, size, pixels, animated):
        canvas = self.console_canvas
        previous_size = self.console_surface.size
        self.console_surface.present(size, pixels)
        if animated and previous_size == size:
            return
        if not canvas.winfo_manager():
            canvas.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.lift(canvas)
        self.console_dividers.clear()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        visible = set()

        def visit(parent):
            for widget in parent.winfo_children():
                if (isinstance(widget, tk.Toplevel) or getattr(widget, "_art_layer", False)
                        or not widget.winfo_ismapped()):
                    continue
                x, y = widget.winfo_rootx() - px, widget.winfo_rooty() - py
                width, height = widget.winfo_width(), widget.winfo_height()
                if x >= size[0] or y >= size[1] or x + width <= 0 or y + height <= 0:
                    continue
                if getattr(widget, "_console_divider", False):
                    self.console_dividers.append((widget, x, y, width))
                elif isinstance(widget, (tk.Label, tk.Button, tk.Checkbutton, tk.Radiobutton)):
                    visible.add(widget)
                    self.console_items[widget] = (x, y)
                    self.draw_control(widget, None)
                visit(widget)

        visit(self.root)
        for widget in self.console_items.keys() - visible:
            self.console_items.pop(widget)
            self.labels.pop(widget, None)
        self.schedule_console_ink()

    def mapped(self, event):
        w = event.widget
        if not isinstance(w,tk.Widget) or getattr(w,"_art_layer",False) or not w.winfo_exists():
            return
        page = w.winfo_toplevel()
        if event.type == tk.EventType.Unmap and getattr(page, "_art_settings", False) and not w.winfo_viewable():
            self.release_settings_section(w)
        if event.type==tk.EventType.Configure:
            rect=(w.winfo_x(),w.winfo_y(),w.winfo_width(),w.winfo_height())
            if self.rects.get(w)==rect:
                return
            self.rects[w]=rect
        self.schedule(page)

    def schedule(self, page):
        if (self.suspended or page in self.pending or getattr(page, "_art_switching_section", False)
                or getattr(page, "_dialog_layout_pending", False)
                or not eligible(page,self.root)):
            return
        fast = self.shared_surface and (page is self.root or getattr(page, "_art_deck_viewport", None))
        callback = lambda: self.paint_scheduled(page)
        if getattr(page, "_art_settings", False):
            self.pending[page] = self.root.after_idle(callback)
        else:
            self.pending[page] = self.root.after(16 if fast else 65, callback)

    def paint_scheduled(self, page):
        self.pending.pop(page, None)
        self.paint(page)

    def paint_now(self, page):
        job = self.pending.pop(page, None)
        if job is not None:
            self.root.after_cancel(job)
        self.paint(page)

    def scrolled(self, canvas):
        item = canvas.find_withtag("page_art")
        if not item or not canvas.winfo_viewable():
            return
        x, y = canvas.canvasx(0), canvas.canvasy(0)
        position = (x, y)
        if self.scroll_positions.get(canvas) == position:
            return
        self.scroll_positions[canvas] = position
        dx, dy = getattr(canvas, "_art_viewport_offset", (0, 0))
        canvas.coords(item[0], x + dx, y + dy)
        page = canvas.winfo_toplevel()
        if page not in self.scroll_jobs:
            def redraw_scrolled_page():
                self.scroll_jobs.pop(page, None)
                self.paint_now(page)
            self.scroll_jobs[page] = self.root.after_idle(redraw_scrolled_page)

    @protect_art
    def paint(self, page, animated=False):
        if (not page.winfo_exists() or not page.winfo_viewable()
                or getattr(page, "_art_switching_section", False)
                or getattr(page, "_dialog_layout_pending", False)):
            return
        size=(page.winfo_width(),page.winfo_height())
        if min(size)<3: return
        deck_viewport = getattr(page, "_art_deck_viewport", None)
        if self.shared_surface and deck_viewport is not None:
            if self.deck_art is None:
                try:
                    self.deck_art = DeckViewport(self, page, deck_viewport)
                except OSError:
                    page._art_deck_viewport = deck_viewport = None
                else:
                    self.deck_art.paint()
            if self.deck_art is not None and page is self.deck_art.page:
                self.deck_art.schedule()
                chrome = size, page.cget("bg"), self.source_path
                if self.deck_art.chrome == chrome:
                    return
                self.deck_art.chrome = chrome
        shared = self.shared_surface and page is self.root
        surface = size, str(page.cget("bg")), self.frame_id
        if self.sizes.get(page) != surface:
            image = self.image
            upscaled = max(size[0] / image.width, size[1] / image.height) > 1
            moving = self.video is not None or self.animation is not None
            resample = Image.Resampling.BICUBIC if moving else Image.Resampling.LANCZOS
            if upscaled and not moving:
                image = image.filter(_WALLPAPER_SHARPEN)
            raw=page.winfo_rgb(page.cget("bg"))
            base=tuple(c//257 for c in raw)
            # Dim enough to read small type while retaining the character's silhouette.
            light = sum(base)>390
            left,right=(.84,.65) if light else (.77,.62)
            tint_key=(size,base)
            if getattr(page,"_art_tint_key",None)!=tint_key:
                ramp=Image.linear_gradient("L").rotate(90).resize(size)
                page._art_tint=ramp.point(lambda v:round(255*left + (right-left)*v))
                page._art_base=Image.new("RGB",size,base)
                page._art_tint_key=tint_key
            prepared = None
            solid, tint = page._art_base, page._art_tint
            if shared:
                if self.video is None or self.deck_owns_video():
                    solid, tint = self.console_tint(solid, tint)
                else:
                    spec = self.video.console
                    if spec is None or spec[0] != tint_key or spec[3] != self.console_surface.notify:
                        solid, tint = self.console_tint(solid, tint)
                        spec = self.video.console = tint_key, solid, tint, self.console_surface.notify
                    _, solid, tint, _ = spec
                    last = self.prepared_console
                    if last is not None and last[0] is spec:
                        prepared = last[1]
            backdrop = prepared
            if backdrop is None:
                backdrop = fit_backdrop(image, size, solid, tint, resample)
                if shared:
                    backdrop = backdrop.tobytes("raw", "BGRX")
            self.sizes[page]=surface
            page._page_art_image=backdrop
        backdrop=page._page_art_image
        if shared:
            self.paint_console(size, backdrop, animated)
            return
        px, py = page.winfo_rootx(), page.winfo_rooty()
        visible_layers = set()

        def crop(rect, visible):
            x, y, right, bottom = rect
            fragment = backdrop.crop(visible)
            if rect == visible:
                return fragment
            # Keep partially clipped controls opaque without sampling beyond the image.
            piece = Image.new("RGB", (right-x, bottom-y), page._art_tint_key[1])
            piece.paste(fragment, (visible[0]-x, visible[1]-y))
            return piece

        def layer(w, rect, visible):
            visible_layers.add(w)
            child = self.layers.get(w)
            if child is None:
                child = tk.Label(w, bd=0, highlightthickness=0, padx=0, pady=0,
                                 anchor="nw", bg=w.cget("bg"))
                child._art_layer = True
                self.layers[w] = child
                for seq in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>", "<MouseWheel>"):
                    child.bind(seq, lambda event, seq=seq: w.event_generate(
                        seq, x=event.x, y=event.y,
                        **({"delta": event.delta} if seq == "<MouseWheel>" else {})))
            x, y = rect[:2]
            x0, y0, x1, y1 = visible
            placement = x0-x, y0-y, x1-x0, y1-y0
            self.show_image(w, child, backdrop.crop(visible))
            if getattr(child, "_art_placement", None) != placement:
                dx, dy, width, height = placement
                child.place(x=dx, y=dy, width=width, height=height, bordermode="outside")
                tk.Misc.lower(child)
                child._art_placement = placement

        def visit(w, clip):
            if (not w.winfo_ismapped() or getattr(w, "_art_layer", False) or
                    getattr(w, "_theme_sample", False) or getattr(w, "_dialog_header", False)):
                return
            if w is deck_viewport and self.deck_art is not None:
                return
            if w is not page and isinstance(w, tk.Toplevel):
                if w not in self.sizes:
                    self.schedule(w)
                return
            x, y = w.winfo_rootx()-px, w.winfo_rooty()-py
            rect = x, y, x+w.winfo_width(), y+w.winfo_height()
            visible = max(clip[0], rect[0]), max(clip[1], rect[1]), min(clip[2], rect[2]), min(clip[3], rect[3])
            x0, y0, x1, y1 = visible
            if x1 <= x0 or y1 <= y0:
                return
            if getattr(w, "_art_chat_canvas", False) or getattr(w, "_art_surface_canvas", False):
                self.chat_canvases.add(w)
                image = backdrop.crop(visible)
                cached = self.photos.get(w)
                if cached is not None and (cached.width(), cached.height()) == image.size:
                    cached.paste(image)
                    photo = cached
                else:
                    photo = ImageTk.PhotoImage(image, master=w)
                scroll_x, scroll_y = w.canvasx(0), w.canvasy(0)
                w._art_viewport_offset = x0-x, y0-y
                self.scroll_positions[w] = scroll_x, scroll_y
                coords = scroll_x+x0-x, scroll_y+y0-y
                if not w.find_withtag("page_art"):
                    w.create_image(*coords, anchor="nw", tags="page_art")
                w.coords("page_art", *coords)
                w.itemconfigure("page_art", image=photo)
                w.tag_lower("page_art")
                self.photos[w] = photo
                clip = visible
            elif isinstance(w, (tk.Tk, tk.Toplevel, tk.Frame)) and min(w.winfo_height(), w.winfo_width()) > 3:
                if isinstance(w, tk.Frame) and w not in self.frame_borders:
                    self.frame_borders[w] = {key: w.cget(key) for key in ("bd", "highlightthickness")}
                    if w.winfo_pixels(w.cget("bd")) or w.winfo_pixels(w.cget("highlightthickness")):
                        w.configure(bd=0, highlightthickness=0)
                layer(w, rect, visible)
            elif isinstance(w, SettingsScale):
                self.sliders.add(w)
                w.set_backdrop(crop(rect, visible))
            elif getattr(w, "_console_divider", False):
                self.dividers.add(w)
                image = crop(rect, visible)
                photo = getattr(w, "_divider_backdrop", None)
                if photo is None or (photo.width(), photo.height()) != image.size:
                    w._divider_backdrop = ImageTk.PhotoImage(image, master=w)
                    w.event_generate("<Configure>", width=w.winfo_width())
                else:
                    photo.paste(image)
            elif isinstance(w, (tk.Label, tk.Button, tk.Checkbutton, tk.Radiobutton)) and not w.cget("image"):
                visible_layers.add(w)
                self.cover_control(w, backdrop.crop(visible), (x0-x, y0-y, x1-x0, y1-y0))
            for child in w.winfo_children():
                visit(child, clip)

        visit(page, (0, 0, *size))
        for widget in self.page_layers.get(page, set()) - visible_layers:
            old = self.layers.get(widget)
            if old is not None and old.winfo_exists():
                old.place_forget()
                old._art_placement = None
                self.labels.pop(widget, None)
                self.photos.pop(widget, None)
        self.page_layers[page] = visible_layers

    def stop_animation(self):
        if self.animation_job is not None:
            self.root.after_cancel(self.animation_job)
            self.animation_job = None
        if self.video is not None:
            self.video.stop()
            self.video = None
            self.last_video_frame = None
        if self.animation is not None:
            self.animation.close()
            self.animation = None

    def suspend(self):
        if not self.suspended and not self.closed:
            self.suspended = True
            self.stop_animation()
            print("背景暂停：可用内存不足，已使用主题底色", flush=True)
            self.root.after_idle(self.close)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.suspended = True
        self.root._art_preview=None
        self.stop_animation()
        self.root._unbind(("bind","all","<Configure>"),self.geometry_hook)
        self.root._unbind(("bind","all","<Map>"),self.hook)
        self.root._unbind(("bind","all","<Unmap>"),self.unmap_hook)
        self.root._unbind(("bind","all","<Destroy>"),self.destroy_hook)
        for sequence, token in self.console_events.items():
            self.root._unbind(("bind", "all", sequence), token)
        if self.console_ink_job is not None:
            self.root.after_cancel(self.console_ink_job)
            self.console_ink_job = None
        if self.console_canvas is not None and self.console_canvas.winfo_exists():
            self.console_canvas.destroy()
        if self.deck_art is not None:
            self.deck_art.close()
        self.root.after_cancel(self.label_job)
        for w,opts in self.frame_borders.items():
            if w.winfo_exists():w.configure(**opts)
        for w in self.chat_canvases:
            if w.winfo_exists():w.delete("page_art")
        for w in self.sliders:
            if w.winfo_exists():w.set_backdrop(None)
        for w in self.dividers:
            if w.winfo_exists():
                w._divider_backdrop=None
                w.event_generate("<Configure>",width=w.winfo_width())
        for jobs in (self.pending, self.scroll_jobs):
            for job in jobs.values():
                self.root.after_cancel(job)
        for layer in self.layers.values():
            if layer.winfo_exists():layer.destroy()
        for page in self.sizes:
            if page.winfo_exists():
                page._page_art_image=None
                page._art_base=page._art_tint=page._art_tint_key=None
        self.photos.clear()
        self.labels.clear()
        self.page_layers.clear()
        self.ink_cache.clear()
        self.prepared_console = self.console_ink = self.image = None
        self.deck_art = self.console_surface = None

