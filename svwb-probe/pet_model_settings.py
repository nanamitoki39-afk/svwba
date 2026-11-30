"""Model and shortcut editor shared by the AI settings and the pet menu."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import pet_models as models
import ui_theme


def open_editor(parent):
    existing = ui_theme.focus_dialog(parent, "陪玩模型与快捷键")
    if existing is not None:
        return existing
    from pet_view import load_cfg
    legacy = load_cfg()
    try:
        data = models.read_library(legacy)
    except (OSError, ValueError) as exc:
        messagebox.showerror("读取模型设置失败", str(exc), parent=parent)
        return
    win = tk.Toplevel(parent)
    win.title("陪玩模型与快捷键")
    from page_artwork import settings_page
    settings_page(win)
    win.attributes("-topmost", True)
    win.configure(bg="#12161d")
    panel = tk.Frame(win, bg="#12161d")
    panel.pack(fill="both", expand=True, padx=14, pady=12)

    def row():
        frame = tk.Frame(panel, bg="#12161d")
        frame.pack(fill="x", pady=3)
        return frame

    def button(frame, title, command):
        tk.Button(frame, text=title, command=command, bg="#2a3341", fg="#c9a86a",
                  relief="flat", padx=8).pack(side="left", padx=(0, 5))

    keys = list(data["profiles"])
    current = data["active"]
    drafts = {}
    actions = {}
    assigned = {}
    background = tk.BooleanVar(win)
    head = row()
    picker = ttk.Combobox(head, state="readonly", style="Companion.TCombobox", width=36)
    picker.pack(side="left", fill="x", expand=True, padx=(0, 5))
    def model_choices():
        picker.configure(values=["鲸鱼娘（内置）" if k == "builtin" else
                                 Path(k).name.removesuffix(".model3.json") + "  ·  " + str(Path(k).parent)
                                 for k in keys])
    model_choices()
    picker.current(keys.index(current))
    info = tk.StringVar(win)
    tk.Label(panel, textvariable=info, bg="#12161d", fg="#9aa7a0", anchor="w").pack(fill="x")
    box = tk.Frame(panel, bg="#12161d")
    box.pack(fill="both", expand=True, pady=6)
    tree = ttk.Treeview(box, columns=("kind", "name", "key"), show="headings",
                        height=11, selectmode="browse", style="Companion.Treeview")
    for col, label, width in (("kind", "类型", 62), ("name", "模型中的名称", 205), ("key", "快捷键", 142)):
        tree.heading(col, text=label)
        tree.column(col, width=width, stretch=col=="name")
    scroll = ttk.Scrollbar(box, command=tree.yview)
    scroll.pack(side="right", fill="y")
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(fill="both", expand=True)

    def display(aid):
        a = actions[aid]
        return ("表情" if a.kind == "expression" else "动作", a.label or a.name,
                " / ".join(k for k, v in assigned.items() if v == aid))

    def select(key, show_error=True):
        nonlocal current, actions, assigned
        try:
            found = models.catalog(models.BUILTIN if key == "builtin" else key)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            msg = f"无法加载模型：{exc}"
            info.set(msg)
            if show_error:
                messagebox.showerror("导入模型", msg, parent=win)
            return False
        if actions:
            drafts[current] = (assigned.copy(), background.get())
        current, actions = key, found
        profile = data["profiles"].get(key, {})
        assigned, bg = drafts.get(key, (models.bindings_for(key, profile, found, legacy),
                                        profile.get("background", False)))
        background.set(bg)
        tree.delete(*tree.get_children())
        for aid in actions:
            tree.insert("", "end", iid=aid, values=display(aid))
        if actions:
            tree.selection_set(next(iter(actions)))
        info.set(f"{sum(a.kind=='expression' for a in actions.values())} 个表情　"
                 f"{sum(a.kind=='motion' for a in actions.values())} 个动作")
        return True

    def import_model():
        path = filedialog.askopenfilename(parent=win, title="选择模型目录里的 .model3.json",
                                           filetypes=[("Live2D 模型", "*.model3.json")])
        if not path:
            return
        key = models.model_key(path)
        if select(key):
            if key not in keys:
                keys.append(key)
                model_choices()
        picker.current(keys.index(current))

    def pick(_event):
        if not select(keys[picker.current()]):
            picker.current(keys.index(current))

    button(head, "导入模型…", import_model)
    picker.bind("<<ComboboxSelected>>", pick)
    bar = row()
    mod = ttk.Combobox(bar, values=models.MODS, state="readonly",
                       style="Companion.TCombobox", width=10)
    mod.pack(side="left", padx=(0, 4))
    mod.current(0)
    keybox = ttk.Combobox(bar, values=[k.upper() for k in models.KEYS], state="readonly",
                          style="Companion.TCombobox", width=5)
    keybox.pack(side="left", padx=(0, 6))
    keybox.current(0)

    def selection_changed(_event):
        selected = tree.selection()
        if selected:
            chord = next((k for k, v in assigned.items() if v == selected[0]), "")
            if chord:
                modifiers, key = chord.rsplit("+", 1)
                mod.set(modifiers)
                keybox.set(key)
    tree.bind("<<TreeviewSelect>>", selection_changed)

    def bind_key(clear=False):
        selected = tree.selection()
        if not selected:
            return
        aid = selected[0]
        chord = mod.get() + "+" + keybox.get()
        if not clear and chord in assigned and assigned[chord] != aid:
            name = display(assigned[chord])[1]
            messagebox.showwarning("快捷键已使用", f"{chord} 已分配给「{name}」。请先解除该绑定。",
                                   parent=win)
            return
        for k in [k for k,v in assigned.items() if v == aid]:
            del assigned[k]
        if not clear:
            assigned[chord] = aid
        tree.item(aid, values=display(aid))

    button(bar, "绑定", bind_key)
    button(bar, "解除绑定", lambda: bind_key(True))
    tk.Checkbutton(panel, text="在游戏中也响应快捷键（系统级）", variable=background,
                   bg="#12161d", fg="#efe9dc", selectcolor="#171c25",
                   activebackground="#12161d").pack(anchor="w", pady=4)

    def apply():
        if not actions and not select(current):
            return
        try:
            models.save_profile(current, assigned, background.get(), legacy)
        except (OSError, ValueError) as exc:
            messagebox.showerror("保存失败", str(exc), parent=win)
            return
        win.destroy()

    footer = row()
    button(footer, "应用当前模型", apply)
    button(footer, "取消", win.destroy)
    select(current, False)
    ui_theme.watch_console_theme(win)
    return win

