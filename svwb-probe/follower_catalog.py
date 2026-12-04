"""Offline catalogue for the follower data shipped with Shadowverse Warchess."""
import json
import re
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import unicodedata


CARDS_PATH = (Path(__file__).resolve().parent.parent / "shadowverseworldbyd"
              / "lib" / "knowledge" / "cards.json")
ALL = "全部"
BG = "#12161d"
PANEL = "#1a2029"
EDGE = "#333b47"
GOLD = "#c9a86a"
FG = "#efe9dc"
DIM = "#9aa7a0"


def load_followers(path):
    data = json.loads(Path(path).read_bytes())
    cards = data.get("cards") if isinstance(data, dict) else None
    if not isinstance(cards, dict):
        raise ValueError("卡库缺少随从列表")
    followers = {}
    for card in cards.values():
        if not isinstance(card, dict) or card.get("type") != 1:
            continue
        if (not isinstance(card.get("name"), str) or not card["name"].strip()
                or not isinstance(card.get("tribe"), str)
                or any(type(card.get(field)) is not int or card[field] < 0
                       for field in ("baseCardId", "star", "attack", "health"))
                or not 1 <= card["star"] <= 6):
            continue
        followers.setdefault(str(card["baseCardId"]), card)
    if not followers:
        raise ValueError("卡库没有有效随从")
    return sorted(followers.values(), key=lambda c: (c["star"], c["tribe"], c["name"], c["baseCardId"]))


def _search_text(value):
    return unicodedata.normalize("NFKC", value).casefold().strip()


def filter_followers(cards, *, name="", star=None, tribe=None, level=None, attack=None, health=None):
    query = _search_text(name)
    return [c for c in cards
            if (not query or query in _search_text(c["name"]))
            and (star is None or c["star"] == star)
            and (tribe is None or c["tribe"] == tribe)
            and (level is None or c["star"] <= level)
            and (attack is None or c["attack"] == attack)
            and (health is None or c["health"] == health)]


def _rules_text(text):
    if not isinstance(text, str):
        return ""
    text = text.replace(r"\n", "\n")
    text = re.sub(r"<(?:br|hr)\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]*>", "", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


class FollowerCatalog:
    def __init__(self, parent, font, small, path=CARDS_PATH):
        self.frame = tk.Frame(parent, bg=BG)
        self.frame._lp_dragged = True
        self.font = font
        self.small = small
        self.cards = {}
        self.path = path
        self.error = False
        self.pending = None
        self.vars = {key: tk.StringVar(self.frame, "")
                     for key in ("name", "star", "tribe", "level", "attack", "health")}
        self._build()
        self.frame.bind("<Destroy>", self._on_destroy, add="+")
        self.reload()
        for var in self.vars.values():
            var.trace_add("write", self._schedule)

    def _build(self):
        filters = tk.Frame(self.frame, bg=BG)
        filters.pack(fill="x", padx=10, pady=(2, 8))
        for column in range(3):
            filters.columnconfigure(column, weight=1, uniform="filters")

        def caption(parent, text):
            return tk.Label(parent, text=text, font=self.small, bg=BG, fg=DIM, anchor="w")

        search = tk.Frame(filters, bg=BG)
        search.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 6))
        caption(search, "名称").pack(side="left", padx=(0, 8))
        self.search = tk.Entry(search, textvariable=self.vars["name"], font=self.font,
                               bg=PANEL, fg=FG, insertbackground=FG, relief="flat", bd=5,
                               highlightthickness=1, highlightcolor=GOLD, highlightbackground=EDGE)
        self.search.pack(side="left", fill="x", expand=True)
        self.count = caption(search, "")
        self.count.pack(side="right", padx=(10, 0))

        self.menus = {}
        fields = (("星级", "star"), ("种族", "tribe"), ("幻境等级", "level"),
                  ("基础攻击", "attack"), ("基础生命", "health"))
        for i, (label, key) in enumerate(fields):
            cell = tk.Frame(filters, bg=BG)
            cell.grid(row=1 + i // 3, column=i % 3, sticky="ew",
                      padx=(0, 8) if i % 3 < 2 else 0, pady=2)
            caption(cell, label).pack(fill="x")
            menu = tk.OptionMenu(cell, self.vars[key], ALL)
            menu.configure(font=self.font, bg=PANEL, fg=FG, activebackground=EDGE, activeforeground=FG,
                           disabledforeground=DIM, bd=0, highlightthickness=0, anchor="w")
            menu["menu"].configure(font=self.font, bg=PANEL, fg=FG, activebackground=EDGE,
                                   activeforeground=FG, bd=0)
            menu.pack(fill="x")
            self.menus[key] = menu
        self.reset_btn = tk.Button(filters, text="清空筛选", command=self.reset, font=self.font,
                                   bg=PANEL, fg=GOLD, activebackground=EDGE, activeforeground=FG,
                                   borderwidth=0, highlightthickness=0, pady=3, cursor="hand2")
        self.reset_btn.grid(row=2, column=2, sticky="sew", pady=(0, 2))

        table = tk.Frame(self.frame, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)
        table.pack(fill="both", expand=True, padx=10)
        self.style = ttk.Style(self.frame)
        self.style.layout("HjCatalog.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        self.style.configure("HjCatalog.Treeview", background=PANEL, fieldbackground=PANEL,
                             foreground=FG, borderwidth=0, font=self.font)
        self.style.configure("HjCatalog.Treeview.Heading", background=PANEL, foreground=GOLD,
                             font=self.small, padding=(5, 4))
        self.style.map("HjCatalog.Treeview", background=[("selected", "#3a4557")],
                       foreground=[("selected", FG)])
        self.tree = ttk.Treeview(table, style="HjCatalog.Treeview", show="headings", selectmode="browse",
                                 columns=("name", "star", "tribe", "attack", "health"), height=5)
        for key, title, width in (("name", "随从", 160), ("star", "星级", 46), ("tribe", "种族", 74),
                                  ("attack", "攻击", 43), ("health", "生命", 43)):
            self.tree.heading(key, text=title, anchor="w" if key == "name" else "center")
            self.tree.column(key, width=width, minwidth=85 if key == "name" else width,
                             anchor="w" if key == "name" else "center", stretch=key == "name")
        scroll = self._scrollbar(table, self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._read_selected)

        details = tk.Frame(self.frame, bg=BG)
        details.pack(fill="x", padx=10, pady=(7, 10))
        self.detail_name = tk.Label(details, text="", bg=BG, fg=GOLD, font=self.font, anchor="w")
        self.detail_name.pack(fill="x", pady=(0, 3))
        self.detail = tk.Text(details, height=4, wrap="word", bg=PANEL, fg=FG, font=self.small,
                              bd=0, padx=8, pady=6, highlightthickness=0, state="disabled",
                              cursor="arrow", takefocus=False)
        bar = self._scrollbar(details, self.detail.yview)
        bar.pack(side="right", fill="y")
        self.detail.configure(yscrollcommand=bar.set)
        self.detail.pack(side="left", fill="both", expand=True)
        self.refresh_font()

    @staticmethod
    def _scrollbar(parent, command):
        style = ttk.Style(parent)
        style.configure("HjCatalog.Vertical.TScrollbar", background=EDGE, troughcolor=BG, arrowsize=12)
        return ttk.Scrollbar(parent, command=command, orient="vertical",
                             style="HjCatalog.Vertical.TScrollbar")

    def refresh_font(self):
        row_height = self.font.metrics("linespace") + 8
        self.style.configure("HjCatalog.Treeview", rowheight=row_height)
        active_style = self.tree.cget("style")
        if active_style != "HjCatalog.Treeview":
            self.style.configure(active_style, rowheight=row_height)
        for key, title in (("star", "6 星"), ("tribe", "皇家护卫"),
                           ("attack", "攻击"), ("health", "生命")):
            width = max(self.font.measure(title), self.small.measure(title)) + 18
            self.tree.column(key, width=width, minwidth=width)

    def reload(self):
        try:
            self.cards = {str(card["baseCardId"]): card for card in load_followers(self.path)}
            self.error = False
        except (OSError, ValueError, TypeError):
            self.cards = {}
            self.error = True
        cards = tuple(self.cards.values())
        choices = {
            "star": tuple(f"{n} 星" for n in range(1, 7)),
            "tribe": tuple(sorted({c["tribe"] for c in cards})),
            "level": tuple(f"{n} 级及以下" for n in range(1, 7)),
            "attack": tuple(str(n) for n in sorted({c["attack"] for c in cards})),
            "health": tuple(str(n) for n in sorted({c["health"] for c in cards})),
        }
        for key, values in choices.items():
            menu = self.menus[key]["menu"]
            menu.delete(0, "end")
            for value in (ALL, *values):
                menu.add_command(label=value, command=lambda k=key, v=value: self.vars[k].set(v))
            if self.vars[key].get() not in values:
                self.vars[key].set(ALL)
        self.reset_btn.configure(text="重读卡库" if self.error else "清空筛选",
                                 command=self.reload if self.error else self.reset)
        self._schedule()

    def reset(self):
        for key, var in self.vars.items():
            var.set("" if key == "name" else ALL)

    def _schedule(self, *_):
        if self.pending is None:
            self.pending = self.frame.after_idle(self.refresh)

    def refresh(self):
        self.pending = None
        previous = self.tree.selection()
        filters = {key: var.get() for key, var in self.vars.items()}
        for key in ("star", "level", "attack", "health"):
            first = filters[key].partition(" ")[0]
            filters[key] = int(first) if first.isdecimal() else None
        filters["tribe"] = None if filters["tribe"] == ALL else filters["tribe"]
        rows = filter_followers(self.cards.values(), **filters)
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)
        for card in rows:
            self.tree.insert("", "end", iid=str(card["baseCardId"]),
                             values=(card["name"], f'{card["star"]} 星', card["tribe"],
                                     card["attack"], card["health"]))
        self.count.configure(text=f"{len(rows)} / {len(self.cards)} 张" if not self.error else "卡库读取失败")
        if rows:
            current = previous[0] if previous and self.tree.exists(previous[0]) else str(rows[0]["baseCardId"])
            self.tree.selection_set(current)
            self.tree.focus(current)
            self.tree.see(current)
        self._read_selected()

    def _read_selected(self, _event=None):
        current = self.tree.selection()
        card = self.cards.get(current[0]) if current else None
        name = ""
        if card is None:
            text = "未能读取本地随从卡库。" if self.error else "没有符合筛选条件的随从。"
        else:
            name = card["name"]
            text_map = card.get("text")
            if isinstance(text_map, str):
                text_map = {"normal": text_map}
            elif not isinstance(text_map, dict):
                text_map = {}
            lines = []
            for field, label, stat in (("normal", "基础", card), ("evolve", "进化", card.get("evolve")),
                                       ("superEvolve", "超进化", card.get("superEvolve")),
                                       ("threeEvolve", "三连进化", card.get("threeEvolve"))):
                effect = _rules_text(text_map.get(field))
                if isinstance(stat, dict) and type(stat.get("attack")) is int and type(stat.get("health")) is int:
                    label += f'  {stat["attack"]}/{stat["health"]}'
                if field == "normal" or effect or isinstance(stat, dict):
                    lines.append(label + ("\n" + effect if effect else ""))
            text = "\n\n".join(lines)
        self.detail_name.configure(text=name)
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.yview_moveto(0)
        self.detail.configure(state="disabled")

    def _on_destroy(self, event):
        if event.widget is self.frame and self.pending is not None:
            self.frame.after_cancel(self.pending)
            self.pending = None
