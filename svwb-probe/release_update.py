"""Check the official release feed and stage verified Windows updates."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies
from zipfile import ZipFile

from upgrade_helper import DATA, migrate_overlay_settings, profile


ROOT = Path(__file__).resolve().parent.parent
PREFS = ROOT / "svwb-probe/logs/update-settings.json"
REPO = "nanamitoki39-afk/svwba"
RELEASES = f"https://github.com/{REPO}/releases"
FEED = f"https://api.github.com/repos/{REPO}/releases/latest"
HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
         "objects.githubusercontent.com"}
MAX_DOWNLOAD = 512 * 1024**2
MAX_EXTRACTED = 2 * 1024**3
CHUNK = 256 * 1024
CURL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/curl.exe"


def version(value):
    match = re.fullmatch(r"v?(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})(?:\.(0|[1-9][0-9]{0,5}))?", value.strip())
    if not match:
        raise ValueError("版本号格式不正确")
    return tuple(int(part) for part in match.groups() if part is not None)


def installed_version(root=ROOT):
    return version((root / "svwb-probe/版本.txt").read_text(encoding="utf-8-sig"))


def installed_tag(root=ROOT):
    return "v" + ".".join(map(str, installed_version(root)))


def announcement():
    tag = installed_tag()
    marker = PREFS.with_name("announcement-seen.txt")
    try:
        text = (ROOT / "更新公告.txt").read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    heading, _, notes = text.partition("\n")
    if heading.strip() != tag or not notes.strip():
        return None
    try:
        if marker.read_text(encoding="utf-8").strip() == tag:
            return None
    except OSError:
        pass
    return tag, notes.strip()


def mark_announcement(tag):
    marker = PREFS.with_name("announcement-seen.txt")
    marker.parent.mkdir(parents=True, exist_ok=True)
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(tag + "\n", encoding="utf-8")
    temporary.replace(marker)


def preferences():
    try:
        values = json.loads(PREFS.read_bytes())
        return (values.get("automatic") is not False, values.get("auto_download") is True,
                str(values.get("proxy") or ""))
    except (OSError, ValueError, AttributeError):
        return True, False, ""


def save_preferences(automatic, auto_download, proxy):
    proxy = proxy.strip()
    if proxy:
        url = urlsplit(proxy)
        if (url.scheme != "http" or not url.hostname or not url.port or
                url.username or url.password or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("请填 HTTP 代理地址，例如 http://127.0.0.1:7890")
    PREFS.parent.mkdir(parents=True, exist_ok=True)
    temporary = PREFS.with_suffix(".tmp")
    temporary.write_text(json.dumps(dict(automatic=automatic, auto_download=auto_download, proxy=proxy)),
                         encoding="utf-8")
    temporary.replace(PREFS)


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.hostname not in HOSTS:
            raise ValueError("GitHub 返回了未知的下载地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ExplicitProxy(ProxyHandler):
    def proxy_open(self, req, proxy, type):
        # An explicitly selected update proxy takes priority over NO_PROXY.
        req.set_proxy(urlsplit(proxy).netloc, "http")


def _open(url, proxy, accept):
    handlers = [ExplicitProxy({"https": proxy})] if proxy else [ProxyHandler(), ProxyHandler({})]
    for index, handler in enumerate(handlers):
        request = Request(url, headers={"Accept": accept, "User-Agent": "Shadowverse-Assistant-Updater"})
        try:
            return build_opener(handler, GitHubRedirect()).open(request, timeout=8)
        except HTTPError:
            raise
        except (URLError, TimeoutError):
            if index == len(handlers) - 1:
                raise ConnectionError("无法连接 GitHub，请检查更新代理或网络")


@dataclass(frozen=True)
class Release:
    tag: str
    url: str = ""
    sha256: str = ""
    size: int = 0


def _curl_fetch(url, path, proxy, accept, limit, timeout, report=None):
    """Use Windows' TLS trust store for GitHub and its HTTPS download redirects."""
    system_proxy = getproxies().get("https", "")
    routes = (proxy,) if proxy else ((system_proxy, "") if system_proxy else ("",))
    for route in routes:
        args = [str(CURL), "--disable", "--silent", "--show-error", "--fail", "--location", "--max-redirs", "5",
                "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "8",
                "--max-time", str(timeout), "--max-filesize", str(limit),
                "--header", f"Accept: {accept}", "--user-agent", "Shadowverse-Assistant-Updater",
                "--proxy", route, "--noproxy", "", "--output", str(path),
                "--write-out", "%{http_code}", url]
        if report is not None:
            args[2:2] = ["--retry", "2", "--retry-max-time", str(timeout)]
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            while report is not None and process.poll() is None:
                try:
                    received = path.stat().st_size
                except FileNotFoundError:
                    received = 0
                report(f"下载中 {min(received * 100 // limit, 100)}%")
                time.sleep(.3)
            code = process.communicate()[0].decode("ascii", errors="replace").strip()
            if process.returncode == 0:
                return
            path.unlink(missing_ok=True)
            if process.returncode == 22 and code[-3:].isdigit():
                raise HTTPError(url, int(code[-3:]), "GitHub 请求失败", {}, None)
    raise ConnectionError("无法完成 GitHub 下载，请检查更新代理或稍后重试")


def check(proxy="", root=ROOT):
    current = installed_version(root)
    try:
        if CURL.is_file():
            with tempfile.TemporaryDirectory(prefix="svwba-check-") as scratch:
                path = Path(scratch) / "latest.json"
                _curl_fetch(FEED, path, proxy, "application/vnd.github+json", 1024**2, 12)
                if path.stat().st_size > 1024**2:
                    raise ValueError("版本信息超出大小限制")
                raw = path.read_bytes()
        else:
            with _open(FEED, proxy, "application/vnd.github+json") as response:
                raw = response.read(1024**2 + 1)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise ValueError(f"GitHub 版本查询失败（HTTP {exc.code}）") from exc
    if len(raw) > 1024**2:
        raise ValueError("版本信息超出大小限制")
    release = json.loads(raw)
    if release.get("draft") or release.get("prerelease"):
        return None
    latest = version(release["tag_name"])
    if latest <= current:
        return None
    tag = "v" + ".".join(map(str, latest))
    name = f"svwba-windows-{tag}.zip"
    url = f"{RELEASES}/download/{tag}/{name}"
    for asset in release.get("assets", ()):
        if asset.get("name") != name or asset.get("browser_download_url") != url:
            continue
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", asset.get("digest") or "")
        size = asset.get("size")
        if digest and type(size) is int and 0 < size <= MAX_DOWNLOAD and asset.get("state") == "uploaded":
            return Release(tag, url, digest[1], size)
    return Release(tag)


def _download(release, path, proxy, report):
    if CURL.is_file():
        _curl_fetch(release.url, path, proxy, "application/octet-stream", release.size, 1200, report)
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if path.stat().st_size != release.size or digest != release.sha256:
            raise ValueError("更新包 SHA-256 或大小校验失败")
        return
    digest = hashlib.sha256()
    written = 0
    last_report = 0.0
    deadline = time.monotonic() + 1200
    with _open(release.url, proxy, "application/octet-stream") as response, path.open("xb") as output:
        while chunk := response.read(CHUNK):
            written += len(chunk)
            now = time.monotonic()
            if written > release.size or now > deadline:
                raise ValueError("下载大小超出预期或下载超时")
            digest.update(chunk)
            output.write(chunk)
            if now - last_report >= .15:
                report(f"下载中 {written * 100 // release.size}%")
                last_report = now
    if written != release.size or digest.hexdigest() != release.sha256:
        raise ValueError("更新包 SHA-256 或大小校验失败")


def _unpack(path, folder, name):
    seen = set()
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 16000 or sum(item.file_size for item in entries) > MAX_EXTRACTED:
            raise ValueError("更新包解压大小超出限制")
        for item in entries:
            parts = item.filename.rstrip("/").split("/")
            if (parts[0] != name or item.filename != item.orig_filename or
                    stat.S_ISLNK(item.external_attr >> 16) or
                    any(not part or part.endswith((".", " ")) or
                        re.search(r'[<>:"\\|?*\x00-\x1f]', part) or
                        re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])", part.split(".")[0], re.I)
                        for part in parts)):
                raise ValueError("更新包含不安全的文件路径")
            key = item.filename.rstrip("/").casefold()
            if key in seen:
                raise ValueError("更新包含重复路径")
            seen.add(key)
            dest = folder.joinpath(*parts)
            if item.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as source, dest.open("xb") as output:
                    shutil.copyfileobj(source, output, CHUNK)
    return folder / name


def _preserve_data(root, stage):
    extra = ("companion_config.json", "logs/update-settings.json", "logs/card-subtitle-window.json",
             "logs/tracker-window.json", "logs/panel-settings.json", "logs/leader-settings.json",
             "logs/judge-settings.json", "logs/meta-settings.json", "logs/panel-pos.json")
    paths = [f"svwb-probe/{part}" for part in (*DATA, *extra)]
    for relative in paths:
        source, dest = root / relative, stage / relative
        if source.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
    migrate_overlay_settings(root, stage)
    source_config = profile(root / "svwb-probe")
    target_config = profile(stage / "svwb-probe")
    if source_config.is_file():
        target_config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_config, target_config)
    old_backgrounds = root / "svwb-probe/assets/home"
    if not old_backgrounds.is_symlink() and old_backgrounds.is_dir():
        new_backgrounds = stage / "svwb-probe/assets/home"
        new_backgrounds.mkdir(parents=True, exist_ok=True)
        for asset in old_backgrounds.iterdir():
            if (not asset.is_symlink() and asset.is_file() and
                    (asset.name == "names.json" or re.fullmatch(r"hi_.*\.(webp|jpg|jpeg|png|mp4)", asset.name, re.I))):
                shutil.copyfile(asset, new_backgrounds / asset.name)
    relative = "svwb-probe/logs/companion-chat.sqlite3"
    if (root / relative).is_file():
        dest = stage / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        from contextlib import closing
        with closing(sqlite3.connect((root / relative).as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(dest)) as output:
                source.backup(output)
    marker = stage / "svwb-probe/logs/.upgrade-complete"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(root.name, encoding="utf-8")


def staged_target(release, root=ROOT):
    target = root.parent / f"影之诗助手-{release.tag}"
    info = target / "svwb-probe/logs"
    try:
        if (target.resolve() == target and installed_version(target) == version(release.tag) and
                any((info / name).is_file() and (info / name).read_text("utf-8").strip() == root.name
                    for name in (".update-source", ".upgrade-complete"))):
            return target
    except (OSError, ValueError):
        pass
    return None


def install(release, proxy="", root=ROOT, report=lambda message: None):
    if not release.url or version(release.tag) <= installed_version(root):
        raise ValueError("没有可安装的更新")
    name = f"影之诗助手-{release.tag}"
    target = root.parent / name
    if target.exists():
        raise FileExistsError(f"{name} 已存在，请检查同级目录")
    with tempfile.TemporaryDirectory(prefix=".svwba-update-", dir=root.parent) as scratch:
        staging = Path(scratch)
        bundle = staging / "update.zip"
        _download(release, bundle, proxy, report)
        report("正在解压并准备新版")
        stage = _unpack(bundle, staging, name)
        if (installed_version(stage) != version(release.tag) or
                not all((stage / file).is_file() for file in
                        ("启动.bat", "svwb-probe/app.py", "svwb-probe/launch.vbs"))):
            raise ValueError("更新包缺少启动文件或版本不匹配")
        # Migrate at first launch, when the previous version has flushed its current data.
        source_marker = stage / "svwb-probe/logs/.update-source"
        source_marker.parent.mkdir(parents=True, exist_ok=True)
        source_marker.write_text(root.name, encoding="utf-8")
        stage.rename(target)
    return target


def _check_launch_target(target, root=ROOT):
    target = Path(target)
    tag = installed_tag(target)
    if (version(tag) <= installed_version(root) or staged_target(Release(tag), root) != target
            or not (target / "启动.bat").is_file()):
        raise ValueError("找不到已准备好的新版助手")
    return target


def schedule_launch(target, python):
    target = _check_launch_target(target)
    subprocess.Popen([python, "-B", __file__, "--start-prepared", str(target), str(os.getpid())],
                     cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)


def _launch_after_exit(target, previous_pid):
    from parent_guard import _alive
    target = _check_launch_target(target)
    deadline = time.monotonic() + 60
    while _alive(previous_pid):
        if time.monotonic() >= deadline:
            raise TimeoutError("旧版助手尚未退出，请退出后重新打开新版。")
        time.sleep(.25)
    os.startfile(target / "启动.bat")


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--start-prepared":
    try:
        _launch_after_exit(sys.argv[2], int(sys.argv[3]))
    except (OSError, ValueError) as exc:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(exc), "启动新版", 0x10)
