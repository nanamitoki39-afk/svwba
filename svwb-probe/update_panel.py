"""Console startup announcements and background release updates."""
import os
from queue import Empty, SimpleQueue
import threading
import tkinter as tk
from tkinter import messagebox
import webbrowser

import release_update


def show_startup_announcement(root, dialog_class, bg, fg):
    notice = release_update.announcement()
    if notice is None:
        return
    tag, body = notice
    dialog = dialog_class.open(root, "更新公告", 480, 310, scrollable=True)
    if dialog is None:
        return
    dialog.section(f"影之诗助手 {tag}")
    tk.Message(dialog.body, text=body, width=392, justify="left", anchor="w", bg=bg, fg=fg,
               font=dialog.f_s).pack(fill="x", pady=(6, 10))
    dialog.buttons(dialog.w.destroy, label="知道了", cancel=False)

    def shown(event):
        if event.widget is dialog.w:
            dialog.w.unbind("<Map>", handler)
            try:
                release_update.mark_announcement(tag)
            except OSError as exc:
                print(f"更新公告状态未保存：{exc}")

    handler = dialog.w.bind("<Map>", shown, add="+")


class UpdatePanel:
    def __init__(self, root, button):
        self.root, self.button = root, button
        self.status = tk.StringVar(root, value="尚未检查更新")
        self.action = tk.StringVar(root, value="检查更新")
        self.release = None
        self.target = None
        self.busy = False
        self.checked = False
        root.after(8000, self._automatic)

    def _automatic(self):
        enabled, download, proxy = release_update.preferences()
        if download and self.release and self.release.url and not self.target:
            self._start(proxy, install=True)
        elif (enabled or download) and not self.checked:
            self._start(proxy, install=False)

    def _start(self, proxy, install):
        if self.busy:
            return
        self.busy = True
        self.checked = True
        self.status.set("正在准备下载" if install else "正在检查更新")
        self.action.set("请稍候")
        events = SimpleQueue()

        def work():
            try:
                if install:
                    result = release_update.install(
                        self.release, proxy, report=lambda text: events.put(("progress", text)))
                else:
                    result = release_update.check(proxy)
            except Exception as exc:
                events.put(("error", str(exc)[:200]))
            else:
                events.put(("done", result))

        def poll():
            while True:
                try:
                    kind, value = events.get_nowait()
                except Empty:
                    self.root.after(120, poll)
                    return
                if kind == "progress":
                    self.status.set(value)
                    continue
                self.busy = False
                if kind == "error":
                    self.status.set(f"更新失败 · {value}")
                elif install:
                    self.target = value
                    self.status.set("新版已安装。退出当前助手后，从新版目录启动。")
                    self.button.config(text="新版已安装")
                else:
                    self.release = value
                    if value:
                        self.status.set(f"发现 {value.tag}" if value.url else
                                        f"发现 {value.tag}，发行页暂无可安装的 Windows 包")
                    else:
                        self.status.set("当前已是最新版本")
                    self.button.config(text=f"有可用更新 {value.tag}" if value else "更新")
                    if value:
                        self.target = release_update.staged_target(value)
                        if self.target:
                            self.status.set("新版已准备好。退出当前助手后，从新版目录启动。")
                            self.button.config(text="新版已准备好")
                        elif value.url and (preferences := release_update.preferences())[1]:
                            self._start(preferences[2], install=True)
                            return
                self._refresh_action()
                return

        try:
            threading.Thread(target=work, name="release-update", daemon=True).start()
        except (RuntimeError, OSError) as exc:
            events.put(("error", str(exc)))
        self.root.after(120, poll)

    def _refresh_action(self):
        self.action.set("打开新版目录" if self.target else
                        "下载并安装" if self.release and self.release.url else "检查更新")

    def populate(self, dialog, bg, fg, dim):
        dialog.section("软件更新")
        automatic, download, proxy = release_update.preferences()
        automatic = dialog.check("启动后自动检查更新", "update_automatic", automatic)
        auto_download = dialog.check("自动下载并准备更新", "update_download", download)
        dialog.entry("更新代理", "update_proxy", proxy)
        tk.Label(dialog.body, text="留空使用系统代理，连接失败时尝试直连。",
                 bg=bg, fg=dim, font=dialog.f_s, anchor="w").pack(fill="x")
        tk.Label(dialog.body, textvariable=self.status, bg=bg, fg=fg, font=dialog.f_s,
                 justify="left", anchor="w", wraplength=430).pack(fill="x")

        def save():
            try:
                proxy = dialog.vars["update_proxy"].get().strip()
                release_update.save_preferences(automatic.get(), auto_download.get(), proxy)
                return proxy
            except (OSError, ValueError) as exc:
                messagebox.showerror("更新设置", str(exc), parent=dialog.w)
                return None

        def run():
            if self.busy:
                return
            proxy = save()
            if proxy is None:
                return
            if self.target:
                try:
                    os.startfile(self.target)
                except OSError as exc:
                    self.status.set(f"无法打开新版目录 · {exc}")
            else:
                self._start(proxy, install=bool(self.release and self.release.url))

        def save_and_check():
            proxy = save()
            if proxy is not None:
                self._automatic()

        row = tk.Frame(dialog.body, bg=bg)
        row.pack(fill="x", pady=(3, 4))
        tk.Button(row, textvariable=self.action, command=run, font=dialog.f_s).pack(side="left")
        tk.Button(row, text="保存更新设置", command=save_and_check, font=dialog.f_s).pack(side="left", padx=6)
        tk.Button(row, text="GitHub 发布页", command=lambda: webbrowser.open(release_update.RELEASES),
                  font=dialog.f_s).pack(side="left")
        return save
