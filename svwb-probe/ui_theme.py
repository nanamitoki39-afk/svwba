"""Lightweight dark/gold detailing. No animation loop or bitmap UI scaling."""
import tkinter as tk
from tkinter import ttk

class SettingsScale(tk.Scale):
    """Horizontal settings slider. Tk handles value rounding, dragging and key bindings."""

    def __init__(self, master, **options):
        self._value = options.get("variable")
        if self._value is None:
            self._value = tk.DoubleVar(master, value=options.get("from_", 0))
            options["variable"] = self._value
        super().__init__(master, takefocus=True, **options)
        self._backdrop = None
        self._photo = None
        self._draw_job = None
        self._hover = False
        self._surface = tk.Label(self, bg=master.cget("bg"), bd=0, highlightthickness=0,
                                 padx=0, pady=0, takefocus=False, anchor="nw")
        self._surface._art_layer = True
        self._surface.place(x=0, y=0, relwidth=1, relheight=1, bordermode="outside")
        self._trace = self._value.trace_add("write", self.refresh_surface)
        for sequence in ("<Configure>", "<Map>", "<FocusIn>", "<FocusOut>"):
            self.bind(sequence, self.refresh_surface, add="+")
        self._surface.bind("<Enter>", self._hover_changed)
        self._surface.bind("<Leave>", self._hover_changed)
        for button in (1, 2):
            for sequence in (f"<ButtonPress-{button}>", f"<B{button}-Motion>", f"<ButtonRelease-{button}>"):
                self._surface.bind(sequence, lambda event, seq=sequence: self._forward(event, seq))
        self.bind("<Destroy>", self._dispose, add="+")

    def _forward(self, event, sequence):
        if event.type == tk.EventType.ButtonPress and str(self["state"]) != "disabled":
            self.focus_set()
        self.event_generate(sequence, x=event.x, y=event.y, state=event.state)
        return "break"

    def _hover_changed(self, event):
        self._hover = event.type == tk.EventType.Enter
        self.refresh_surface()

    def _dispose(self, event):
        if event.widget is self:
            self._value.trace_remove("write", self._trace)
            if self._draw_job is not None:
                self.after_cancel(self._draw_job)

    def set_backdrop(self, image):
        self._backdrop = image
        if image is None and self._photo is not None:
            self._surface.configure(image="")
            self._photo = None
        self.refresh_surface()

    def refresh_surface(self, *_):
        if self._draw_job is None:
            self._draw_job = self.after_idle(self._draw)

    def _draw(self):
        from PIL import Image, ImageDraw, ImageTk
        self._draw_job = None
        if not self.winfo_ismapped():
            return
        size = (self.winfo_width(), self.winfo_height())
        if min(size) < 3:
            return
        backdrop = self._backdrop
        if backdrop is None or backdrop.size != size:
            color = tuple(v // 257 for v in self.winfo_rgb(self.master.cget("bg")))
            backdrop = Image.new("RGB", size, color)
        image = backdrop.copy()
        draw = ImageDraw.Draw(image, "RGBA")
        colors = getattr(self.winfo_toplevel(), "_art_theme_colors", {})
        accent = tuple(v // 257 for v in self.winfo_rgb(colors.get("#c9a86a", "#d9bf85")))
        x, y = self.coords()
        left, _ = self.coords(float(self["from"]))
        right, _ = self.coords(float(self["to"]))
        radius = max(2, min((size[1]-2)//2, round(self.winfo_fpixels("0.043i"))))
        thickness = max(1, radius//3)
        enabled = str(self["state"]) != "disabled"
        draw.line((left,y,right,y), fill=(*accent,100 if enabled else 55), width=thickness)
        draw.line((left,y,x,y), fill=(*accent,205 if enabled else 85), width=thickness)
        bounds = (x-radius,y-radius,x+radius,y+radius)
        draw.ellipse(bounds, fill=(*accent,130 if self._hover and enabled else 80),
                     outline=(*accent,255 if enabled else 115), width=max(1,radius//3))
        if enabled and str(self.tk.call("focus")) == self._w:
            draw.ellipse((x-radius-2,y-radius-2,x+radius+2,y+radius+2),
                         outline=(*accent,165))
        if self._photo is None or (self._photo.width(), self._photo.height()) != size:
            self._photo = ImageTk.PhotoImage(image, master=self)
            self._surface.configure(image=self._photo)
        else:
            self._photo.paste(image)


def divider_lines(width, left=0, top=0):
    if width < 44:
        return (), ()
    center, y = left + width // 2, top + 4
    lines = []
    for start, end in ((left, center - 14), (center + 14, left + width)):
        lines.append(((start, y, end, y), '#605139'))
        lines.append(((start, y+1, end, y+1), '#211f1c'))
    for x in (center-10, center+10):
        lines.append(((x-1, y, x+2, y), '#9b8050'))
    lines.append(((center-1, y, center+2, y), '#efd5a0'))
    diamond = ((center, y-4), (center+5, y), (center, y+4), (center-5, y))
    return lines, diamond


def divider(parent):
    c=tk.Canvas(parent,height=9,bg=parent.cget('bg'),bd=0,highlightthickness=0)
    c._console_divider = True
    def draw(event):
        c.delete('all')
        if getattr(c,'_divider_backdrop',None):
            c.create_image(0, 0, anchor='nw', image=c._divider_backdrop)
        colors = getattr(c, '_divider_colors', {})
        color = lambda value: colors.get(value, value)
        lines, diamond = divider_lines(event.width)
        if not diamond:
            return
        c.create_polygon(diamond, fill=color('#55422b'), outline=color('#c5a56b'))
        for coords, shade in lines:
            c.create_line(*coords, fill=color(shade))
    c.bind('<Configure>',draw)
    return c

def polish(parent):
    for widget in parent.winfo_children():
        if isinstance(widget, tk.Toplevel):
            continue
        kind=widget.winfo_class()
        if kind=='Button':
            widget.configure(activebackground='#35342e',activeforeground='#fff0ca',
                             highlightcolor='#c9a86a',highlightbackground=parent.cget('bg')
                             if parent.winfo_class() in ('Frame','Toplevel') else widget.cget('bg'),
                             overrelief='flat')
        elif kind=='Frame':
            try:
                if widget.cget('bg')=='#171c25' and parent.cget('bg')=='#12161d':
                    widget.configure(highlightthickness=1,highlightbackground='#554a38',
                                     highlightcolor='#7e6947')
            except tk.TclError:pass
        polish(widget)


def focus_dialog(parent, title):
    root = parent._root() if parent is not None else tk._default_root
    if root is None:
        return None
    window = getattr(root, "_dialog_windows", {}).get(title)
    if window is not None and window.winfo_exists():
        if getattr(window, "_dialog_presented", False):
            window.deiconify()
            window.lift()
            window.focus_set()
        return window
    return None


def register_dialog(window):
    root = window._root()
    if not hasattr(root, "_dialog_windows"):
        root._dialog_windows = {}
    windows = root._dialog_windows
    title = window.title()
    windows[title] = window
    def remove(event):
        if event.widget is window and windows.get(title) is window:
            windows.pop(title, None)
    window.bind("<Destroy>", remove, add="+")


def theme_window(window):
    def mapped(event):
        if event.widget is window and not getattr(window,'_svwb_polished',False):
            window._svwb_polished=True
            window.after_idle(lambda:polish(window) if window.winfo_exists() else None)
    window.bind('<Map>',mapped,add='+')


# Source colors used by the console and its settings dialog.
_BASE_COLORS = ("#12161d", "#171c25", "#efe9dc", "#9aa7a0", "#c9a86a",
                "#b6a075", "#725837", "#554a38", "#2a3341", "#352c21",
                "#9e7d49", "#adb6c4", "#343e4e")
_PALETTES = {
    "obsidian": ("#14120f", "#211c16", "#f5ead6", "#baad97", "#efce8a", "#bfa477", "#87673b", "#4d402d", "#30271d", "#483520", "#a97e46", "#ded5c6", "#392e21"),
    "ocean": ("#101924", "#172536", "#e9f3ff", "#a5b9cd", "#a1dbfb", "#a0acc8", "#255c80", "#334b65", "#22374d", "#203f58", "#5597bc", "#afc2d5", "#25394d"),
    "ivory": ("#f4ecdf", "#fff9ee", "#302316", "#675946", "#704917", "#765934", "#7d5625", "#d0b78f", "#eddec6", "#ebd4ac", "#a9854f", "#645342", "#e9ddca"),
    "mist": ("#e8eff6", "#f8fbff", "#1d3048", "#4b6279", "#245577", "#345e79", "#245a83", "#b6cadc", "#e2edf8", "#d1e5f6", "#6c9cbe", "#486177", "#dde8f4"),
    "tea": ("#e8eee7", "#f8faf3", "#283d33", "#53675c", "#315942", "#40654f", "#39654e", "#bcceba", "#e1ecde", "#d6e7d5", "#819c7c", "#536858", "#e3eee2"),
    "pink": ("#f8e9ee", "#fff7f9", "#472b38", "#71505e", "#813f5d", "#805268", "#944e70", "#d6adc0", "#f3e0e8", "#f0d2df", "#b66e90", "#725361", "#eed8e1"),
}
DEFAULT_CONSOLE_THEME = "original"
CONSOLE_THEMES = {
    DEFAULT_CONSOLE_THEME: "原版",
    "obsidian": "曜石金", "ocean": "深海蓝", "ivory": "象牙金",
    "mist": "雾蓝白", "tea": "茶绿白", "pink": "嫩粉",
}


def console_theme_key(value):
    return value if isinstance(value, str) and value in CONSOLE_THEMES else DEFAULT_CONSOLE_THEME


def palette(key):
    if key not in _PALETTES:
        return {}
    colors = dict(zip(_BASE_COLORS, _PALETTES[key]))
    for original, role in {
        "#e6c88f": "#c9a86a", "#f5dfae": "#c9a86a", "#9b855e": "#9e7d49",
        "#3d3428": "#554a38", "#7e6947": "#9e7d49", "#414b59": "#554a38",
        "#39465e": "#2a3341", "#4d5d7d": "#352c21", "#5a6d8f": "#9e7d49",
        "#4a5f85": "#352c21", "#35342e": "#352c21", "#605139": "#9e7d49",
        "#211f1c": "#554a38", "#9b8050": "#9e7d49", "#55422b": "#352c21",
        "#c5a56b": "#9e7d49", "#efd5a0": "#c9a86a", "#38445a": "#352c21",
        "#3a3a44": "#554a38", "#8d7a52": "#b6a075", "#2a3038": "#554a38",
        "#3e382b": "#352c21", "#f1ddb1": "#c9a86a", "#5a4b32": "#554a38",
        "#423a2c": "#352c21", "#f1d9a7": "#c9a86a", "#5d4c32": "#554a38",
        "#555044": "#554a38", "#3e424a": "#554a38", "#645943": "#725837",
        "#0f1420": "#12161d", "#1d2433": "#171c25", "#e8edf7": "#efe9dc",
        "#f2c66d": "#c9a86a", "#9aa7bd": "#b6a075", "#8b95a8": "#9aa7a0",
        "#1f2632": "#2a3341", "#b8945a": "#b6a075", "#e0c082": "#c9a86a",
        "#2c3542": "#554a38", "#39424f": "#554a38", "#3a4456": "#352c21",
        "#2a3240": "#343e4e", "#555e6c": "#554a38",
        "#353027": "#352c21", "#222c36": "#2a3341", "#1b222c": "#171c25",
        "#766347": "#9e7d49", "#435b64": "#554a38",
        "#e6c995": "#c9a86a", "#9bc3c0": "#b6a075", "#e7afa0": "#efe9dc",
        "#1a2029": "#171c25", "#1b2130": "#12161d", "#242e42": "#171c25",
        "#aebbd0": "#9aa7a0", "#e3c98c": "#c9a86a", "#d9bd82": "#c9a86a",
        "#b08a6a": "#b6a075", "#d9bf85": "#c9a86a", "#a9b4bf": "#9aa7a0",
    }.items():
        colors[original] = colors[role]
    if key in ("ivory", "mist", "tea", "pink"):
        colors.update({"#8fbf8a": "#286244", "#c07b6b": "#9e4048",
                       "#fff0ca": colors["#efe9dc"], "#1a1209": "#ffffff",
                       "#241a0c": "#ffffff"})
    colors["#e7afa0"] = colors.get("#c07b6b", "#f1bdb1")
    colors["#a56f60"] = colors.get("#c07b6b", "#bc877a")
    return colors


def themed_config(widget, colors, **options):
    original = getattr(widget, "_console_original", {})
    original.update({key: value for key, value in options.items() if key != "text"})
    widget._console_original = original
    actual = {}
    for option, value in options.items():
        if option in ("bg", "fg", "activebackground", "activeforeground", "highlightbackground", "selectbackground", "selectforeground"):
            value = colors.get(str(value), value)
        actual[option] = value
    widget.configure(**actual)


def _paint_ttk(widget, colors):
    """Give each settings control a derived style, preserving its base row height and layout."""
    style = ttk.Style(widget)
    kind = widget.winfo_class()
    base = getattr(widget, "_console_base_style", None)
    if base is None:
        base = str(widget.cget("style")) or kind
        if kind == "TScrollbar" and base == kind:
            base = str(widget.cget("orient")).capitalize() + "." + kind
        widget._console_base_style = base
    color = lambda role: colors.get(role, role)
    panel, text = color("#171c25"), color("#efe9dc")
    accent, edge, selected = color("#c9a86a"), color("#554a38"), color("#352c21")
    if base.startswith("Companion."):
        panel = _mix(color("#12161d"), accent, .12)
        edge = _mix(panel, accent, .36)
    name = "Console" + panel[1:] + "." + base
    root = widget._root()
    if not hasattr(root, "_console_styles"):
        root._console_styles = set()
    key = (style.theme_use(), name)
    if key not in root._console_styles:
        config = dict(background=panel, foreground=text, fieldbackground=panel,
                      bordercolor=edge, lightcolor=edge, darkcolor=edge, arrowcolor=accent,
                      selectbackground=selected, selectforeground=text, troughcolor=panel,
                      insertcolor=text)
        style.configure(name, **config)
        if kind == "TEntry":
            alias = "ConsoleEntry.field"
            if alias not in style.element_names():
                style.element_create(alias, "from", "clam", "Entry.field")
            style.layout(name, [(alias, {"sticky": "nsew", "children": [
                ("Entry.padding", {"sticky": "nsew", "children": [
                    ("Entry.textarea", {"sticky": "nsew"})]})]})])
            style.map(name, fieldbackground=[("readonly", panel), ("disabled", panel)],
                      foreground=[("disabled", color("#9aa7a0"))],
                      bordercolor=[("focus", accent)])
        elif kind == "TCombobox":
            # Native Windows combo fields ignore fieldbackground in readonly mode.
            for element in ("downarrow", "field"):
                alias = "ConsoleCombo." + element
                if alias not in style.element_names():
                    style.element_create(alias, "from", "clam", "Combobox." + element)
            style.layout(name, [("ConsoleCombo.downarrow", {"side":"right","sticky":"ns"}),
                                ("ConsoleCombo.field", {"sticky":"nsew","children":[
                                  ("Combobox.padding", {"sticky":"nsew","children":[
                                    ("Combobox.textarea", {"sticky":"nsew"})]})]})])
            style.map(name, fieldbackground=[("readonly",panel),("disabled",panel)],
                      foreground=[("disabled",color("#9aa7a0")),("readonly",text)],
                      bordercolor=[("focus", accent)])
        elif kind == "Treeview":
            # Native heading and field borders keep Windows colors under the vista theme.
            for alias, element in (("ConsoleTree.field","Treeview.field"),
                                   ("ConsoleHeading.border","Treeheading.border")):
                if alias not in style.element_names():
                    style.element_create(alias, "from", "clam", element)
            field, = style.layout("Treeview")
            style.layout(name, [("ConsoleTree.field", field[1])])
            heading = [(part, options) for part,options in style.layout("Treeview.Heading")
                       if part.endswith(".border")]
            if heading:
                style.layout(name + ".Heading", [("ConsoleHeading.border", heading[0][1])])
            style.configure(name + ".Heading", background=selected, foreground=text,
                            bordercolor=edge, lightcolor=edge, darkcolor=edge)
            style.map(name, background=[("selected",selected)], foreground=[("selected",text)])
        elif kind == "TScrollbar":
            direction = str(widget.cget("orient")).capitalize()
            parts = [("uparrow","top"),("downarrow","bottom")] if direction == "Vertical" else [("leftarrow","left"),("rightarrow","right")]
            for part in ["trough","thumb",*(part for part,_ in parts)]:
                alias = "Console" + direction + "." + part
                if alias not in style.element_names():
                    style.element_create(alias, "from", "clam", direction + ".Scrollbar." + part)
            prefix = "Console" + direction + "."
            children = [(prefix + part, {"side":side}) for part,side in parts]
            children.append((prefix+"thumb", {"sticky":"nsew","unit":1}))
            style.layout(name, [(prefix+"trough", {"sticky":"nsew","children":children})])
            style.configure(name, background=color("#9e7d49"))
        root._console_styles.add(key)
    if str(widget.cget("style")) != name:
        widget.configure(style=name)
    if kind == "TCombobox":
        # The dropdown list is a native Tk listbox outside the Python widget tree.
        popdown = widget.tk.call("ttk::combobox::PopdownWindow", widget._w)
        widget.tk.call(str(popdown)+".f.l", "configure", "-background", panel,
                       "-foreground", text, "-selectbackground", selected, "-selectforeground", text)


def paint_console(widget, colors):
    if getattr(widget,"_art_layer",False) or getattr(widget,"_theme_sample",False):
        return
    if isinstance(widget, (tk.Tk,tk.Toplevel)):
        widget._art_theme_colors=colors
        owner=widget._root()
        preview=getattr(owner,"_art_preview",None)
        if preview:
            preview.schedule(widget)
    if hasattr(widget,"_apply_bubble_palette"):
        widget._apply_bubble_palette(colors)
    if isinstance(widget, (ttk.Entry, ttk.Treeview, ttk.Scrollbar)):
        _paint_ttk(widget, colors)
    source = getattr(widget, "_console_original", {})
    supported = widget.keys()
    for option in ("bg", "fg", "activebackground", "activeforeground",
                   "highlightbackground", "highlightcolor", "troughcolor", "selectcolor",
                   "selectbackground", "selectforeground", "insertbackground"):
        if option in supported and option not in source:
            source[option] = widget.cget(option)
    widget._console_original = source
    changes = {option: colors.get(str(value), value) for option, value in source.items()}
    changes = {option: value for option, value in changes.items()
               if str(widget.cget(option)) != str(value)}
    if changes:
        widget.configure(**changes)
    if isinstance(widget, (tk.Tk,tk.Toplevel)) and widget.winfo_ismapped() and widget.tk.call("tk","windowingsystem") == "win32":
        from page_artwork import native_caption
        native_caption(widget)
    if isinstance(widget, SettingsScale):
        widget.refresh_surface()
    if getattr(widget, "_console_divider", False):
        widget._divider_colors = colors
        widget.event_generate("<Configure>", width=widget.winfo_width())
    for child in widget.winfo_children():
        if not isinstance(child, tk.Toplevel):
            paint_console(child, colors)
    if getattr(widget, "_art_console", False):
        for page in tuple(getattr(widget, "_theme_pages", ())):
            if page.winfo_exists():
                paint_console(page, colors)


def watch_console_theme(window):
    """Follow the saved console palette without repainting on every poll."""
    import json
    from pathlib import Path

    if getattr(window, "_console_theme_watch", False):
        return window._console_theme_colors
    window._console_theme_watch = True
    path = Path(__file__).resolve().parent / "logs" / "console-settings.json"
    owner = window._root()
    attached = owner is not window and getattr(owner, "_art_console", False)
    if attached:
        if not hasattr(owner, "_theme_pages"):
            owner._theme_pages = set()
        owner._theme_pages.add(window)
    colors = {}
    window._console_theme_colors = colors
    cached_stamp = object()
    job = pending = None

    def repaint():
        nonlocal pending
        pending = None
        if window.winfo_exists():
            paint_console(window, getattr(owner, "_art_theme_colors", {}) if attached else colors)

    def changed(event):
        nonlocal pending
        if pending is None and isinstance(event.widget,tk.Misc) and not getattr(event.widget,"_art_layer",False) and event.widget.winfo_toplevel() is window:
            pending = window.after_idle(repaint)

    def sync():
        nonlocal cached_stamp, job
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            stamp = None
        if stamp != cached_stamp:
            try:
                data = json.loads(path.read_bytes()) if stamp is not None else {}
                key = console_theme_key(data.get("theme")) if isinstance(data, dict) else DEFAULT_CONSOLE_THEME
            except (OSError, ValueError):
                key = None
            if key is not None:
                colors.clear()
                colors.update(palette(key))
                cached_stamp = stamp
                repaint()
        job = window.after(1200, sync)

    def destroyed(event):
        if event.widget is window:
            if attached:
                owner._theme_pages.discard(window)
            for handle in (job, pending):
                if handle is not None:
                    window.after_cancel(handle)

    window.bind("<Map>", changed, add="+")
    window.bind("<Destroy>", destroyed, add="+")
    if attached:
        pending = window.after_idle(repaint)
    else:
        sync()
    return colors

def _mix(c1, c2, t):
    """两个 #rrggbb 之间插值（t=0 → c1）"""
    def _rgb(h):
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    a, b = _rgb(c1), _rgb(c2)
    return "#%02x%02x%02x" % tuple(int(round(a[i] + (b[i] - a[i]) * t))
                                   for i in range(3))

def draw_orb(c, r, hover=False, colors=None):
    colors = colors or {}
    cx = cy = r / 2.0
    center = colors.get("#2a3341", "#303c52")
    edge = colors.get("#171c25", "#0b0f16")
    accent = colors.get("#c9a86a", "#e6c377" if hover else "#cfae66")
    shine = colors.get("#b6a075", "#fff0c0" if hover else "#f4dfa4")
    pad = 2.0
    # ① 外发光（两圈很淡的光晕）
    for k, col in ((1.0, "#20283a"), (0.7, "#2a3448")):
        rad = (cx - pad) * k
        c.create_oval(cx - rad, cy - rad, cx + rad, cy + rad,
                      outline=col, width=1)
    # ② 径向渐变底（同心圆近似）
    rings = 18
    for i in range(rings, 0, -1):
        t = i / float(rings)
        col = _mix(center, edge, t)
        rad = (cx - pad - 1.0) * t
        c.create_oval(cx - rad, cy - rad, cx + rad, cy + rad,
                      outline="", fill=col)
    # ③ 左上柔光（很淡，别糊成一坨）
    g = 1.0 if hover else 0.6
    hl = cx * 0.52
    c.create_oval(cx - hl, cy - hl * 1.10, cx + hl * 0.30, cy + hl * 0.05,
                  outline="", fill=_mix(center, "#4f6288", 0.07 * g))
    # ④ 金色圆环：整圈 + 上方亮弧
    c.create_oval(pad, pad, r - pad, r - pad,
                  outline=accent, width=2)
    c.create_arc(pad + 0.5, pad + 0.5, r - pad - 0.5, r - pad - 0.5,
                 start=35, extent=110, style="arc",
                 outline=shine, width=1.6)
    # ⑤ 内圈暗线，让边缘更立体
    c.create_oval(pad + 2.6, pad + 2.6, r - pad - 2.6, r - pad - 2.6,
                  outline="#0a0d13", width=1)

