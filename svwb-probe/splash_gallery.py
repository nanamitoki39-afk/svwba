"""Choose the launcher artwork by name and thumbnail."""
from collections import deque
import json
import os
from queue import Empty, SimpleQueue
from pathlib import Path
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
STORE = HERE / "logs" / "splash-gallery.json"
DEFAULT = "startup.webp"
FPS_LIMITS = (20, 30, 60)
BUILTINS = {}
STATIC_ART = {}
ART_FOR_STATIC = {}


def refresh_art():
    BUILTINS.clear()
    BUILTINS[DEFAULT] = "曲千代"
    STATIC_ART.clear()
    STATIC_ART[DEFAULT] = "startup.png"
    try:
        home_names = json.loads((ASSETS / "home" / "names.json").read_bytes())
    except (OSError, ValueError):
        home_names = {}
    if not isinstance(home_names, dict):
        home_names = {}
    for art in sorted((ASSETS / "home").glob("hi_*.webp")):
        key = "home/" + art.name
        BUILTINS[key] = home_names.get(art.stem) or art.stem
        if art.with_suffix(".jpg").is_file():
            STATIC_ART[key] = "home/" + art.with_suffix(".jpg").name
    ART_FOR_STATIC.clear()
    ART_FOR_STATIC.update((static, art) for art, static in STATIC_ART.items())


refresh_art()


def settings():
    try:
        data = json.loads(STORE.read_bytes())
        if isinstance(data, dict):
            for target in ("console", "active"):
                if data.get(target) == "chiyo-scenery.webp":
                    data[target] = DEFAULT
            return data
    except (OSError, ValueError):
        pass
    return {}


def path_for(key, assets=ASSETS):
    if key in ART_FOR_STATIC:
        original = assets / key
        upgraded = original.with_suffix(".hd.jpg")
        return upgraded if upgraded.is_file() else original
    return assets / key if key in BUILTINS else Path(key)


def webp_animated(path):
    with path.open('rb') as stream:
        header = stream.read(21)
    return (len(header) == 21 and header[:4] == b'RIFF' and
            header[8:16] == b'WEBPVP8X' and bool(header[20] & 2))


def frame_limit(config, target):
    key = "console_fps" if target == "console" else "splash_fps"
    try:
        fps = int(config.get(key, FPS_LIMITS[0]))
    except (TypeError, ValueError, OverflowError):
        return FPS_LIMITS[0]
    return fps if fps in FPS_LIMITS else FPS_LIMITS[0]


def save(key, custom, target="active", dynamic=True, fps=None):
    data=settings()
    if fps is not None:
        data["console_fps" if target == "console" else "splash_fps"] = fps
    data[target]=key
    data["console_motion" if target=="console" else "splash_motion"]=bool(dynamic)
    data["custom"]=list(dict.fromkeys([*data.get("custom", []),*custom]))
    STORE.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=STORE.parent, delete=False, mode="w", encoding="utf8") as f:
        tmp = Path(f.name)
        json.dump(data, f, ensure_ascii=False)
    try:
        os.replace(tmp, STORE)
    finally:
        tmp.unlink(missing_ok=True)


def open_gallery(parent, target="active", on_apply=None):
    is_console = target=="console"
    refresh_art()
    import ui_theme
    title = "选择控制台背景" if is_console else "选择加载画面"
    existing = ui_theme.focus_dialog(parent, title)
    if existing is not None:
        return existing
    from PIL import Image, ImageOps, ImageTk
    win = tk.Toplevel(parent)
    win.withdraw()
    win.title(title)
    ui_theme.register_dialog(win)
    win.configure(bg="#12161d")
    win.attributes("-topmost", True)
    cfg = settings()
    custom = [x for x in cfg.get("custom", []) if isinstance(x, str)] if isinstance(cfg.get("custom", []), list) else []
    keys = list(BUILTINS) + [x for x in custom if x not in BUILTINS and x not in ART_FOR_STATIC]
    default="" if is_console else DEFAULT
    if is_console:
        keys.insert(0,"@plain")
    saved_key = cfg.get(target, default)
    if not isinstance(saved_key, str):
        saved_key = default
    saved_key = saved_key or "@plain"
    current = ART_FOR_STATIC.get(saved_key, saved_key)
    saved_dynamic = saved_key not in ART_FOR_STATIC and cfg.get(
        "console_motion" if is_console else "splash_motion", True)
    status = tk.StringVar(win)
    mode = tk.StringVar(win)
    fps = tk.IntVar(win, value=frame_limit(cfg, target))
    selected = None
    pending_modes = {}
    animation_support = {}
    left = tk.Frame(win, bg="#12161d")
    left.pack(fill="both", expand=True, padx=12, pady=10)
    tree = ttk.Treeview(left, show="tree", height=4, selectmode="browse")
    style = ttk.Style(win)
    style.configure("Splash.Treeview", rowheight=52)
    tree.configure(style="Splash.Treeview")
    tree.column("#0", width=310, stretch=True)
    sb = ttk.Scrollbar(left, command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    thumbs = {}
    previews = {}
    thumbnail_paths = {}
    def add_row(key):
        if key=="@plain":
            tree.insert("", "end", iid=key, text="   使用主题底色")
            return
        name = BUILTINS.get(key) or Path(key).stem
        tree.insert("", "end", iid=key, text="   " + name)
        thumbnail_paths[key] = path_for(key)

    def load_thumbnail(key):
        try:
            preview = ASSETS / STATIC_ART[key] if key in STATIC_ART else thumbnail_paths[key]
            # Pillow buffers the compressed WebP file before it can return a thumbnail.
            if preview.stat().st_size > 16 * 1024**2:
                return
            if preview not in previews:
                with Image.open(preview) as im:
                    im.thumbnail((160,90))
                    previews[preview] = ImageTk.PhotoImage(ImageOps.fit(im.convert("RGB"), (80,45)), master=win)
            thumbs[key] = previews[preview]
            tree.item(key, image=thumbs[key])
        except (OSError, ValueError):
            tree.item(key, text=tree.item(key,"text") + "（文件不可用）")

    for key in keys:
        add_row(key)
    pending = deque(thumbnail_paths)
    thumbnail_job = None

    def load_batch():
        nonlocal thumbnail_job
        thumbnail_job = None
        for _ in range(3):
            key = pending.popleft() if pending else None
            if key is None:
                return
            try:
                load_thumbnail(key)
            except (MemoryError, tk.TclError) as error:
                from page_artwork import allocation_failed
                if not allocation_failed(error):
                    raise
                pending.clear()
                print("背景缩略图暂停：可用内存不足", flush=True)
                return
        thumbnail_job = win.after(15, load_batch)

    def stop_thumbnails(event):
        if event.widget is win and thumbnail_job is not None:
            win.after_cancel(thumbnail_job)

    thumbnail_job = win.after(1, load_batch)
    win.bind("<Destroy>", stop_thumbnails, add="+")

    def supports_animation(key):
        if key not in animation_support:
            try:
                path = path_for(key)
                if path.suffix.lower() == '.webp':
                    animation_support[key] = webp_animated(path)
                else:
                    with Image.open(path) as image:
                        animation_support[key] = bool(getattr(image, "is_animated", False))
            except (OSError, ValueError, MemoryError):
                animation_support[key] = False
        return animation_support[key]

    def update_mode():
        pending_modes[selected] = mode.get()
        fps_picker.configure(state="readonly" if mode.get() == "dynamic" else "disabled")
        name = "使用主题底色" if selected == "@plain" else BUILTINS.get(selected) or Path(selected).stem
        current_mode = "dynamic" if saved_dynamic and selected != "@plain" and supports_animation(selected) else "static"
        status.set(name + ("　·　当前使用" if selected == current and mode.get() == current_mode else ""))

    def select(*_):
        nonlocal selected
        if not tree.selection():
            return
        selected = tree.selection()[0]
        animated = selected != "@plain" and supports_animation(selected)
        default_mode = "dynamic" if animated and (selected != current or saved_dynamic) else "static"
        mode.set(pending_modes.get(selected, default_mode) if animated else "static")
        static_button.configure(state="disabled" if selected == "@plain" else "normal")
        dynamic_button.configure(state="normal" if animated else "disabled")
        update_mode()
    def add():
        file = filedialog.askopenfilename(parent=win, title="添加加载图片",
            filetypes=[("图片", "*.png *.webp *.jpg *.jpeg *.gif")])
        if not file:
            return
        try:
            with Image.open(file) as im:
                im.load()
                animated = bool(getattr(im, "is_animated", False))
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法读取图片", str(exc), parent=win)
            return
        key = str(Path(file).resolve())
        animation_support[key] = animated
        if key not in keys:
            keys.append(key)
            custom.append(key)
            add_row(key)
            load_thumbnail(key)
        tree.selection_set(key)
        tree.see(key)
        select()
    def install_more():
        from background_pack import MANIFEST, install
        selected_file = filedialog.askopenfilename(parent=win, title="选择背景包 ZIP 或解压后的背景包.json",
            filetypes=[("影之诗助手背景包", f"*.zip {MANIFEST}"), ("ZIP 压缩包", "*.zip"),
                       ("已解压的背景包", MANIFEST)])
        if not selected_file:
            return
        install_button.configure(state="disabled")
        status.set("正在校验并安装背景…")
        result = SimpleQueue()

        def work():
            try:
                result.put((install(selected_file, ASSETS), None))
            except Exception as error:
                result.put((0, error))

        def poll():
            nonlocal thumbnail_job
            if not win.winfo_exists():
                return
            try:
                count, error = result.get_nowait()
            except Empty:
                parent.after(100, poll)
                return
            install_button.configure(state="normal")
            if error is not None:
                messagebox.showerror("背景包安装失败", str(error), parent=win)
                return
            refresh_art()
            animation_support.clear()
            for key in BUILTINS:
                if key not in keys:
                    keys.append(key)
                    add_row(key)
                    pending.append(key)
            if thumbnail_job is None:
                thumbnail_job = win.after(1, load_batch)
            status.set(f"已安装 {count} 套背景。请选择要使用的画面。")

        threading.Thread(target=work, daemon=True, name="background-install").start()
        parent.after(100, poll)

    def apply(reload_saved=False):
        if reload_saved:
            latest = settings()
            key = latest.get(target) or "@plain"
            dynamic = bool(latest.get("console_motion", True)) and key not in ART_FOR_STATIC
            limit = frame_limit(latest, target)
        else:
            select()
            dynamic = mode.get() == "dynamic"
            key = selected if dynamic else STATIC_ART.get(selected, selected)
            limit = fps.get()
        try:
            path = None if key == "@plain" else path_for(key)
            if path is not None and on_apply is None:
                poster = path.with_suffix(".hd.jpg") if dynamic else path
                with Image.open(poster if poster.is_file() else path) as im:
                    im.load()
            if on_apply is not None:
                on_apply(path, dynamic, limit)
            if not reload_saved:
                save("" if path is None else key, custom, target, dynamic, limit)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("背景加载失败" if reload_saved else "加载画面保存失败", str(exc), parent=win)
            return
        win.destroy()
    selection = tk.Frame(win, bg="#12161d")
    selection.pack(fill="x", padx=12)
    tk.Label(selection, textvariable=status, bg="#12161d", fg="#efe9dc",
             anchor="w").pack(fill="x")
    mode_buttons = tk.Frame(selection, bg="#12161d")
    mode_buttons.pack(anchor="w", pady=(4, 0))
    for caption, value in (("静态", "static"), ("动态", "dynamic")):
        button = tk.Radiobutton(
            mode_buttons, text=caption, value=value, variable=mode, command=update_mode,
            indicatoron=False, bg="#2a3341", fg="#efe9dc", selectcolor="#3f4e61",
            activebackground="#303847", activeforeground="#efe9dc", relief="flat", padx=12, pady=3,
        )
        button.pack(side="left", padx=(0, 4))
        if value == "static":
            static_button = button
        else:
            dynamic_button = button

    tk.Label(mode_buttons, text="帧率上限", bg="#12161d", fg="#efe9dc").pack(
        side="left", padx=(10, 4))
    fps_picker = ttk.Combobox(mode_buttons, textvariable=fps, values=FPS_LIMITS,
                              width=4, state="readonly")
    fps_picker.pack(side="left")
    tk.Label(selection, text="实际帧率取决于素材和窗口负载", bg="#12161d", fg="#9aa7a0",
             anchor="w").pack(fill="x", pady=(3, 0))

    tree.bind("<<TreeviewSelect>>", select)
    initial = current if current in keys else DEFAULT
    tree.selection_set(initial)
    tree.see(initial)
    select()
    bar = tk.Frame(win, bg="#12161d")
    bar.pack(fill="x", padx=12, pady=8)
    for title, action in (("添加本地图片…", add), ("设为控制台背景" if is_console else "设为加载画面", apply)):
        tk.Button(bar, text=title, command=action, bg="#2a3341", fg="#c9a86a", relief="flat",
                  padx=8).pack(side="left", padx=(0,6))
    install_button = tk.Button(bar, text="安装背景包…", command=install_more,
                               bg="#2a3341", fg="#c9a86a", relief="flat", padx=8)
    install_button.pack(side="left", padx=(0, 6))
    if is_console and on_apply is not None:
        tk.Button(bar, text="重新载入背景", command=lambda: apply(reload_saved=True),
                  bg="#2a3341", fg="#c9a86a", relief="flat", padx=8).pack(
                      side="left", padx=(0, 6))
    win._splash_thumbs = thumbs
    ui_theme.watch_console_theme(win)
    from page_artwork import show_dialog
    win.after_idle(lambda: show_dialog(win))
    return win

