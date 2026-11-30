"""Display local results and opponent cards observed on the public board."""
import os
import tkinter as tk
from tkinter import messagebox

import battle_stats
import deck_reader


def opponent_craft(entry, meta):
    craft = entry.get("enemy_craft")
    if type(craft) is int and 1 <= craft < len(battle_stats.CRAFTS):
        return battle_stats.CRAFTS[craft]
    candidates = {
        meta.get(str(cid), {}).get("class") for cid in (entry.get("enemy_cards") or [])
        if type(cid) is int and str(cid).startswith(("1", "7"))
    }
    candidates = {c for c in candidates if type(c) is int and 1 <= c < len(battle_stats.CRAFTS)}
    if len(candidates) == 1:
        return battle_stats.CRAFTS[next(iter(candidates))] + "（推断）"
    return "未知"


def populate(window, bg, fg, dim, accent, panel, font):
    window.geometry("680x480")
    bar = tk.Frame(window, bg=bg)
    bar.pack(fill="x", padx=14, pady=(12, 6))
    summary = tk.Label(bar, bg=bg, fg=accent, font=font)
    summary.pack(side="left")
    tk.Button(bar, text="重置", command=lambda: reset(), bg=panel, fg=fg,
              font=font, relief="flat", padx=8).pack(side="right")
    body = tk.Frame(window, bg=bg)
    body.pack(fill="both", expand=True, padx=14, pady=(0, 12))
    listing = tk.Listbox(body, width=38, bg=panel, fg=fg, font=font,
                         relief="flat", exportselection=False)
    listing.pack(side="left", fill="both", expand=True)
    scroll = tk.Scrollbar(body, command=listing.yview)
    scroll.pack(side="left", fill="y")
    listing.configure(yscrollcommand=scroll.set)
    detail = tk.Text(body, width=23, wrap="word", bg=panel, fg=fg,
                     font=font, relief="flat", padx=10, pady=8)
    detail.pack(side="left", fill="both", expand=True, padx=(8, 0))
    note = tk.Label(window, bg=bg, fg=dim, font=font, anchor="w",
                    text="只记录在公开场面出现的牌，含召唤物。法术记录可能不全。")
    note.pack(fill="x", padx=14, pady=(0, 10))
    entries, meta = [], deck_reader.load_meta()
    last_stamp = object()
    job = None

    def show(_event=None):
        selected = listing.curselection()
        message = "暂无已结算对局。"
        if selected:
            entry = entries[selected[0]]
            cards = list(dict.fromkeys(meta.get(str(cid), {}).get("name") or "卡牌 %s" % cid
                                       for cid in (entry.get("enemy_cards") or [])))
            result = "胜利" if entry["win"] else "失败"
            message = f"{result}　{entry.get('at', '')}\n对手职业　{opponent_craft(entry, meta)}\n\n对手公开场面记录\n"
            message += "\n".join(cards) if cards else "这局没有记录到对手的公开场面卡牌。"
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        detail.insert("1.0", message)
        detail.configure(state="disabled")

    def refresh():
        nonlocal entries
        selected = listing.curselection()
        previous = entries[selected[0]] if selected else None
        entries = [entry for entry in battle_stats.match_history()
                   if isinstance(entry, dict) and type(entry.get("win")) is bool]
        listing.delete(0, "end")
        wins = sum(entry["win"] for entry in entries)
        summary.configure(text=f"最近 {len(entries)} 局　{wins} 胜 {len(entries)-wins} 负")
        for entry in entries:
            result = "胜" if entry["win"] else "负"
            listing.insert("end", f"{result}　{entry.get('at', '')}　{opponent_craft(entry, meta)}")
        if entries:
            index = entries.index(previous) if previous in entries else 0
            listing.selection_set(index)
            listing.see(index)
        show()

    def reset():
        if not messagebox.askyesno("重置对战战绩", "清空对战战绩列表？", parent=window):
            return
        try:
            battle_stats.reset_match_history()
        except OSError as exc:
            messagebox.showerror("重置失败", str(exc), parent=window)
            return
        refresh()

    def poll():
        nonlocal last_stamp, job
        try:
            stamp = os.stat(battle_stats.PATH).st_mtime_ns
        except OSError:
            stamp = None
        if stamp != last_stamp:
            last_stamp = stamp
            refresh()
        job = window.after(1000, poll)

    def close(event):
        if event.widget is window and job is not None:
            window.after_cancel(job)

    listing.bind("<<ListboxSelect>>", show)
    window.bind("<Destroy>", close, add="+")
    poll()
