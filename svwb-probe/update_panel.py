"""Console startup announcements and background release updates."""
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
    lines = sum(max(1, (len(line) + 33) // 34) for line in body.splitlines())
    height = min(390, max(185, 88 + 16 * lines))
    dialog = dialog_class.open(root, "更新公告", 480, height, scrollable=lines > 9)
    if dialog is None:
        return
    dialog.section(f"影之诗助手 {tag}")
    tk.Message(dialog.body, text=body, width=392, justify="left", anchor="w", bg=bg, fg=fg,
               font=dialog.f_s).pack(fill="x", pady=(6, 10))
    dialog.buttons(dialog.w.destroy, label="知道了", cancel=False, primary_fg="#14253b")

    def shown(event):
        if event.widget is dialog.w:
            dialog.w.unbind("<Map>", handler)
            try:
                release_update.mark_announcement(tag)
            except OSError as exc:
                print(f"更新公告状态未保存：{exc}")

    handler = dialog.w.bind("<Map>", shown, add="+")


class UpdatePanel:
    def __init__(self, root, button, open_settings, launch_update):
        self.root, self.button = root, button
        self.open_settings, self.launch_update = open_settings, launch_update
        self.status = tk.StringVar(root, value="尚未检查更新")
        self.action = tk.StringVar(root, value="检查更新")
        self.release = None
        self.target = None
        self.busy = False
        self.checked = False
        button.configure(command=self.main_action)
        root.after(8000, self._automatic)

    def main_action(self):
        if self.busy:
            return
        if self._recover_prepared():
            self._run("")
            return
        if self.target or (self.release and self.release.url):
            self._run(release_update.preferences()[2])
        else:
            self.open_settings()

    def _run(self, proxy):
        if self.busy:
            return
        if not self.target:
            self._start(proxy, install=bool(self.release and self.release.url), show_error=True)
            return
        try:
            self.launch_update(self.target)
        except (OSError, ValueError) as exc:
            self.status.set(f"无法启动新版 · {exc}")
            messagebox.showerror("启动新版", str(exc), parent=self.root)
            return
        self.busy = True
        self.status.set("正在启动新版")
        self.action.set("正在启动新版")
        self.button.configure(text="正在启动新版", state="disabled")

    def _automatic(self):
        if self.busy or self._recover_prepared():
            return
        enabled, download, proxy = release_update.preferences()
        if download and self.release and self.release.url and not self.target:
            self._start(proxy, install=True)
        elif (enabled or download) and not self.checked:
            self._start(proxy, install=False)

    def _recover_prepared(self):
        try:
            target = release_update.find_staged_update()
        except OSError:
            return False
        if target is None:
            if self.target is not None:
                self.target = None
                self.status.set("新版目录已移走")
                self._refresh_action()
            return False
        self.target = target
        self.status.set("新版已准备好。点击「启动新版」切换。")
        self._refresh_action()
        return True

    def _start(self, proxy, install, *, show_error=False):
        if self.busy:
            return
        self.busy = True
        self.checked = True
        self.status.set("正在准备下载" if install else "正在检查更新")
        self.action.set("请稍候")
        self.button.configure(text="正在下载更新" if install else "正在检查", state="disabled")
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
                    if install:
                        self.button.configure(text=value if value.startswith("下载中") else "正在准备新版")
                    continue
                self.busy = False
                if kind == "error":
                    self.status.set(f"更新失败 · {value}")
                    if install and show_error:
                        messagebox.showerror("更新失败", str(value), parent=self.root)
                elif install:
                    self.target = value
                    self.status.set("新版已准备好。点击「启动新版」切换。")
                else:
                    self.release = value
                    if value:
                        self.status.set(f"发现 {value.tag}" if value.url else
                                        f"发现 {value.tag}，发行页暂无可安装的 Windows 包")
                    else:
                        self.status.set("当前已是最新版本")
                    if value:
                        self.target = release_update.staged_target(value)
                        if self.target:
                            self.status.set("新版已准备好。点击「启动新版」切换。")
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
        self.action.set("启动新版" if self.target else
                        "下载并安装" if self.release and self.release.url else "检查更新")
        text = "启动新版" if self.target else f"有可用更新 {self.release.tag}" if self.release else "更新"
        self.button.configure(text=text, state="normal")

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
            self._run(proxy)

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
