"""Local audio cues for recorded own-hand card plays."""
from collections import deque
import ctypes
import json
import os
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path

import ui_theme
from ui_dpi import px

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "logs" / "card-music.json"
PREFERENCES = ROOT / "logs" / "card-music-settings.json"
DEFAULT_VOLUME = 25
SNAPSHOT = ROOT / "logs" / "deck_live.json"
FORMATS = {".mp3", ".wav"}
PRESETS = {
    "10774110": {"title": "武林风", "path": "", "start": 31.0, "duration": 12.0},
    "10612120": {"title": "Animals", "path": "", "start": 185.0, "duration": 12.0},
}


def read_json(path, fallback):
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else fallback
    except (OSError, ValueError):
        return fallback


class PlayChanges:
    def __init__(self):
        self.clear()

    def clear(self):
        self.game = self.turn = self.at = None
        self.counts = {}

    def update(self, snap):
        at = snap.get("at")
        counts = snap.get("playedFromHand")
        if (snap.get("idle") or snap.get("ended") or snap.get("retire") or not snap.get("handReady")
                or not isinstance(counts, dict) or type(at) not in (int, float)
                or not 0 <= time.time() - at / 1000 < 8):
            self.clear()
            return []
        game, turn = snap.get("addr"), snap.get("turn")
        counts = {str(k): v for k, v in counts.items()
                  if len(str(k)) == 8 and str(k).isascii() and str(k).isdigit()
                  and type(v) is int and v >= 0}
        if (self.at is None or game != self.game or at < self.at
                or (type(turn) is int and type(self.turn) is int and turn < self.turn)):
            played = []
        else:
            played = [cid for cid, count in counts.items() if count > self.counts.get(cid, 0)]
            counts = {cid: max(counts.get(cid, 0), self.counts.get(cid, 0))
                      for cid in counts.keys() | self.counts.keys()}
        self.game, self.turn, self.at, self.counts = game, turn, at, counts
        return played


class Player:
    alias = "svwb_card_music"

    def __init__(self, volume=DEFAULT_VOLUME):
        self.stream = None
        self.mci_playing = False
        self.volume = volume if type(volume) is int and 0 <= volume <= 100 else DEFAULT_VOLUME

    def set_volume(self, volume):
        self.volume = volume
        if self.stream is not None:
            self.stream.set_volume(volume / 100)
        elif self.mci_playing:
            self.command(f"setaudio {self.alias} volume to {volume * 10}")

    def command(self, text):
        winmm = ctypes.windll.winmm
        out = ctypes.create_unicode_buffer(256)
        error = winmm.mciSendStringW(text, out, len(out), None)
        if error:
            winmm.mciGetErrorStringW(error, out, len(out))
            raise OSError(out.value or str(error))
        return out.value

    def stop(self):
        self.mci_playing = False
        if self.stream is not None:
            self.stream.stop()
            self.stream.unload()
            self.stream = None
        try:
            self.command(f"close {self.alias}")
        except OSError:
            pass

    def play(self, rule):
        path = Path(rule["path"]).resolve()
        if path.suffix.lower() not in FORMATS or not path.is_file():
            raise ValueError("请选择可读的本地 MP3 或 WAV 文件。")
        start = round(float(rule["start"]) * 1000)
        duration = round(float(rule["duration"]) * 1000)
        if start < 0 or duration <= 0:
            raise ValueError("开始时间须大于等于 0，播放长度须大于 0。")
        self.stop()
        kind = "waveaudio" if path.suffix.lower() == ".wav" else "mpegvideo"
        try:
            self.command(f'open "{path}" type {kind} alias {self.alias}')
            self.command(f"set {self.alias} time format milliseconds")
            length = int(self.command(f"status {self.alias} length"))
            if start >= length:
                raise ValueError(f"起播时间超出音频长度（{length / 1000:.1f} 秒）。")
            end = min(length, start + duration)
            duration = end - start
            self.command(f"setaudio {self.alias} volume to {self.volume * 10}")
            self.command(f"play {self.alias} from {start} to {end}")
            self.mci_playing = True
            return (end - start) / 1000
        except OSError:
            self.stop()
            # MCI drivers may lack per-track volume or MPEG playback.
            import pygame
            try:
                if not pygame.mixer.get_init():
                    pygame.mixer.init()
                pygame.mixer.music.load(str(path))
                self.stream = pygame.mixer.music
                self.stream.set_volume(self.volume / 100)
                self.stream.play(start=start / 1000)
            except pygame.error as exc:
                self.stop()
                raise OSError(str(exc)) from exc
            return duration / 1000
        except Exception:
            self.stop()
            raise


class MusicWindow:
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.badge = tk.Toplevel(self.root)
        self.badge.title("卡牌音乐")
        self.badge.attributes("-topmost", True)
        self.badge.overrideredirect(True)
        self.badge.geometry("+%d+%d" % (self.root.winfo_x() + 24, self.root.winfo_y() + 24))
        self.rules = read_json(CONFIG, {k: dict(v) for k, v in PRESETS.items()})
        self.detector = PlayChanges()
        self.player = Player(read_json(PREFERENCES, {}).get("volume", DEFAULT_VOLUME))
        self.volume_save_job = None
        self.settings = None
        self.enabled = True
        self.last_status = "等待记录到出牌"
        self.stamp = None
        self.snapshot_at = None
        self.deadline = None
        self.pending = deque()
        self.ball_size = max(28, px(56))
        self.badge.configure(bg="#010203")
        self.badge.attributes("-transparentcolor", "#010203")
        self.button = tk.Canvas(self.badge, width=self.ball_size, height=self.ball_size,
                                bg="#010203", highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
        self.button.pack()
        self.button.bind("<Enter>", lambda _: self.draw_ball(True))
        self.button.bind("<Leave>", lambda _: self.draw_ball(False))
        for key in ("<Return>", "<space>"):
            self.button.bind(key, lambda _: self.open_settings())
        self.draw_ball()
        self.button.bind("<ButtonPress-1>", self.press)
        self.button.bind("<B1-Motion>", self.drag)
        self.button.bind("<ButtonRelease-1>", self.release)
        self.button.bind("<Button-3>", lambda _: self.close())
        self.badge.bind("<Destroy>", self.cleanup, add="+")
        ui_theme.paint_console(self.badge, app.console_colors)
        self.job = self.root.after(100, self.poll)

    def press(self, event):
        self.origin = event.x_root, event.y_root, self.badge.winfo_x(), self.badge.winfo_y()
        self.dragging = False

    def drag(self, event):
        x, y, bx, by = self.origin
        dx, dy = event.x_root - x, event.y_root - y
        if self.dragging or abs(dx) + abs(dy) > 5:
            self.dragging = True
            self.badge.geometry(f"{bx+dx:+d}{by+dy:+d}")

    def release(self, _event):
        if not getattr(self, "dragging", False):
            self.open_settings()
        return "break"

    def draw_ball(self, hover=False):
        c, size = self.button, self.ball_size
        c.delete("all")
        colors = self.app.console_colors
        ui_theme.draw_orb(c, size, hover, colors)
        c.create_text(size / 2, size / 2, text="♫", font=("Segoe UI Symbol", -round(size * .54)),
                      fill=colors.get("#c9a86a", "#f8e9bd"))

    def refresh_theme(self):
        self.draw_ball()
        ui_theme.paint_console(self.badge, self.app.console_colors)
        if self.settings is not None and self.settings.winfo_exists():
            ui_theme.paint_console(self.settings, self.app.console_colors)

    def status(self, text):
        self.last_status = text
        if self.settings is not None and self.settings.winfo_exists():
            self.status_var.set(text)

    def stop(self):
        self.player.stop()
        self.pending.clear()
        self.deadline = None
        self.status("已停止播放")

    def play(self, rule):
        duration = self.player.play(rule)
        self.deadline = time.monotonic() + duration
        self.status("正在播放 " + rule.get("title", ""))

    def poll(self):
        try:
            if self.deadline is not None and (time.monotonic() >= self.deadline or
                    (self.player.stream is not None and not self.player.stream.get_busy())):
                self.player.stop()
                self.deadline = None
                self.status("等待记录到出牌")
            if not self.enabled or not any(r.get("path") for r in self.rules.values() if isinstance(r, dict)):
                return
            stamp = SNAPSHOT.stat().st_mtime_ns
            if stamp != self.stamp:
                self.stamp = stamp
                snap = read_json(SNAPSHOT, {})
                self.snapshot_at = snap.get("at")
                game = self.detector.game
                plays = self.detector.update(snap)
                if self.detector.at is None or game != self.detector.game:
                    self.pending.clear()
                for cid in plays:
                    rule = self.rules.get(cid)
                    if rule is None:
                        # Normal/foil variants retain the same base card ID.
                        if cid.endswith("1"):
                            rule = self.rules.get(cid[:-1] + "0")
                        if rule is None and 70000000 <= int(cid) < 72000000:
                            base = str(int(cid) - 60000000)
                            rule = self.rules.get(base) or (self.rules.get(base[:-1] + "0") if base.endswith("1") else None)
                    if isinstance(rule, dict) and rule.get("path") and len(self.pending) < 4:
                        self.pending.append(rule)
            elif type(self.snapshot_at) in (int, float) and time.time() - self.snapshot_at / 1000 >= 8:
                self.detector.clear()
                self.pending.clear()
            while self.deadline is None and self.pending:
                try:
                    self.play(self.pending.popleft())
                except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
                    self.status("播放失败 · " + str(exc))
        except OSError:
            self.stamp = None
            self.detector.clear()
            self.pending.clear()
        finally:
            if self.badge.winfo_exists():
                self.job = self.root.after(250, self.poll)

    def close(self):
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.destroy()
        self.badge.destroy()

    def cleanup(self, event):
        if event.widget is self.badge:
            self.root.after_cancel(self.job)
            self.player.stop()
            if self.volume_save_job is not None:
                self.root.after_cancel(self.volume_save_job)
                self.save_volume()

    def save_volume(self):
        self.volume_save_job = None
        try:
            PREFERENCES.parent.mkdir(exist_ok=True)
            temp = PREFERENCES.with_suffix(".tmp")
            temp.write_text(json.dumps({"volume": self.player.volume}), encoding="utf8")
            os.replace(temp, PREFERENCES)
        except OSError as exc:
            self.status("音乐音量未能保存 · " + str(exc))

    def open_settings(self):
        from ui_theme import focus_dialog
        if focus_dialog(self.root, "卡牌音乐设置") is not None:
            return
        win = tk.Toplevel(self.root)
        self.settings = win
        self.badge.withdraw()
        def collapse():
            win.destroy()
            self.settings = None
            self.badge.deiconify()
            self.badge.lift()
        win.protocol("WM_DELETE_WINDOW", collapse)
        win.bind("<Escape>", lambda _: collapse())
        win.title("卡牌音乐设置")
        from page_artwork import settings_page
        settings_page(win)
        win.attributes("-topmost", True)
        win.configure(bg="#12161d")
        self.status_var = tk.StringVar(win, value=self.last_status)
        active = tk.BooleanVar(win, value=self.enabled)

        def toggle():
            self.enabled = bool(active.get())
            self.detector.clear()
            self.stamp = None
            if not self.enabled:
                self.stop()
                self.status("自动播放已暂停")
            else:
                self.app._watch_deck_reader()
        tk.Checkbutton(win, text="自动播放", variable=active, command=toggle, bg="#12161d",
                       fg="#efe9dc", selectcolor="#171c25").pack(anchor="w", padx=12, pady=4)
        volume_row = tk.Frame(win, bg="#12161d")
        volume_row.pack(fill="x", padx=12, pady=2)
        tk.Label(volume_row, text="音乐音量", bg="#12161d", fg="#efe9dc").pack(side="left")
        volume_label = tk.Label(volume_row, text=f"{self.player.volume}%", width=5,
                                anchor="e", bg="#12161d", fg="#c9a86a")
        volume_label.pack(side="right")

        def adjust_volume(value):
            volume = int(value)
            if volume == self.player.volume:
                return
            volume_label.configure(text=f"{volume}%")
            try:
                self.player.set_volume(volume)
            except OSError as exc:
                self.stop()
                self.status("调节音量失败 · " + str(exc))
            if self.volume_save_job is not None:
                self.root.after_cancel(self.volume_save_job)
            self.volume_save_job = self.root.after(300, self.save_volume)

        slider = ui_theme.SettingsScale(volume_row, from_=0, to=100, resolution=1, orient="horizontal",
                          showvalue=False, bg="#171c25", troughcolor="#2a3341",
                          activebackground="#c9a86a", highlightthickness=0, bd=0)
        slider.set(self.player.volume)
        slider.configure(command=adjust_volume)
        slider.pack(side="left", fill="x", expand=True, padx=8)
        listing = tk.Listbox(win, height=5, bg="#171c25", fg="#efe9dc", exportselection=False)
        listing.pack(fill="x", padx=12, pady=4)
        labels = ("卡牌 ID", "曲目名称", "音乐文件", "起播秒数", "播放秒数")
        vars_ = [tk.StringVar(win, value=value) for value in ("", "", "", "0", "12")]
        for i, (name, var) in enumerate(zip(labels, vars_)):
            row = tk.Frame(win, bg="#12161d")
            row.pack(fill="x", padx=12, pady=2)
            tk.Label(row, text=name, width=11, anchor="w", bg="#12161d", fg="#efe9dc").pack(side="left")
            if i == 2:
                def browse():
                    path = filedialog.askopenfilename(parent=win, filetypes=[("音频（MP3 / WAV）", "*.mp3 *.wav")])
                    if path:
                        vars_[2].set(path)
                        if not vars_[1].get():
                            vars_[1].set(Path(path).stem)
                tk.Button(row, text="导入…", command=browse, bg="#2a3341", fg="#c9a86a",
                          relief="flat").pack(side="right", padx=(4, 0))
            tk.Entry(row, textvariable=var, bg="#171c25", fg="#efe9dc",
                     insertbackground="#efe9dc", relief="flat").pack(side="left", fill="x", expand=True)

        ids = []
        def refresh():
            ids[:] = sorted(self.rules)
            listing.delete(0, "end")
            for cid in ids:
                cue = self.rules[cid]
                listing.insert("end", f'{cid}　{cue["title"]}　{cue["start"]:g} 秒起　'
                               + ("已导入" if cue.get("path") else "待导入"))

        def selected(_event):
            if not listing.curselection():
                return
            cid = ids[listing.curselection()[0]]
            cue = self.rules[cid]
            for var, value in zip(vars_, (cid, cue["title"], cue["path"], cue["start"], cue["duration"])):
                var.set(value)

        def form():
            import math
            cid, title, chosen, start, duration = (v.get().strip() for v in vars_)
            if not cid.isascii() or not cid.isdigit() or len(cid) != 8:
                raise ValueError("请输入 8 位卡牌 ID。")
            path = Path(chosen)
            if path.suffix.lower() not in FORMATS or not path.is_file():
                raise ValueError("请导入本地 MP3 或 WAV。")
            start, duration = float(start), float(duration)
            if not math.isfinite(start) or not math.isfinite(duration) or start < 0 or not 0 < duration <= 300:
                raise ValueError("起播时间须为非负秒数，播放长度须为 0–300 秒且大于 0。")
            return cid, dict(title=title or path.stem, path=str(path.resolve()), start=start, duration=duration)

        def update_rules(rules):
            CONFIG.parent.mkdir(exist_ok=True)
            temp = CONFIG.with_suffix(".tmp")
            temp.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf8")
            os.replace(temp, CONFIG)
            self.rules = rules
            refresh()
            self.app._watch_deck_reader()

        def save():
            cid, rule = form()
            update_rules({**self.rules, cid: rule})

        def remove():
            cid = vars_[0].get().strip()
            update_rules({key: rule for key, rule in self.rules.items() if key != cid})

        def run(action):
            try:
                action()
            except (ValueError, OSError) as exc:
                messagebox.showerror("卡牌音乐", str(exc), parent=win)

        bar = tk.Frame(win, bg="#12161d")
        bar.pack(fill="x", padx=12, pady=6)
        for label, action in (("保存规则", save), ("试听", lambda: self.play(form()[1])),
                              ("停止", self.stop), ("删除规则", remove), ("收起", collapse), ("关闭悬浮窗", self.close)):
            tk.Button(bar, text=label, command=lambda action=action: run(action),
                      bg="#2a3341", fg="#c9a86a", relief="flat", padx=6).pack(side="left", padx=(0, 5))
        tk.Label(win, textvariable=self.status_var, bg="#12161d", fg="#9aa7a0",
                 anchor="w").pack(fill="x", padx=12)
        listing.bind("<<ListboxSelect>>", selected)
        refresh()
        if ids:
            listing.selection_set(0)
            selected(None)
        self.refresh_theme()
        win.update_idletasks()
        width = min(max(580, win.winfo_reqwidth()), win.winfo_screenwidth() - 32)
        height = min(win.winfo_reqheight() + 12, win.winfo_screenheight() - 80)
        x = max(0, min(self.badge.winfo_x(), win.winfo_screenwidth() - width))
        y = max(0, min(self.badge.winfo_y(), win.winfo_screenheight() - height - 48))
        win.geometry(f"{width}x{height}+{x}+{y}")
