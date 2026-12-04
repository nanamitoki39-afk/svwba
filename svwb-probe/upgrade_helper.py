"""Migrate user data from an earlier installation on first launch."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
VERSION_DIR = re.compile(r"影之诗助手-v(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?")
DATA = ("gamedata/user_decks.json", "gamedata/user_deck.json",
        "gamedata/imported_fonts.json", "companion_config.json",
        "logs/battle_result.json", "logs/history.json", "logs/console-settings.json",
        "logs/console-pos.json", "pet_config.json", "pet_models.json", "logs/splash-gallery.json",
        "logs/update-settings.json", "logs/card-subtitle-window.json", "logs/tracker-window.json",
        "logs/panel-settings.json", "logs/panel-pos.json", "logs/leader-settings.json",
        "logs/judge-settings.json", "logs/meta-settings.json", "logs/card-music-settings.json")


def profile(probe):
    key = hashlib.sha256(os.path.normcase(os.path.realpath(probe)).encode("utf-8")).hexdigest()[:16]
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "影之诗助手" / "installs" / key / "companion.json"


def copy_missing(src, dst):
    if not src.is_file() or dst.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as fh:
        tmp = Path(fh.name)
    try:
        before = src.stat()
        shutil.copyfile(src, tmp)
        after = src.stat()
        if (before.st_ino, before.st_mtime_ns, before.st_size) != (after.st_ino, after.st_mtime_ns, after.st_size):
            raise OSError("源文件在迁移时发生变化，请关闭旧版后重试")
        try:
            tmp.rename(dst)  # Windows: existing destinations are never replaced.
        except FileExistsError:
            pass
    finally:
        tmp.unlink(missing_ok=True)


def migrate_overlay_settings(old, new):
    source = old / "shadowverseworldbyd/shots/live"
    if not source.is_dir():
        source = old / "dsh-shadowverse-huanjing/shots/live"
    target = new / "shadowverseworldbyd/shots/live"
    for name in ("overlay-settings.json", "overlay-pos.json"):
        copy_missing(source / name, target / name)


def migrate_data(old, root):
    source, probe = old / "svwb-probe", root / "svwb-probe"
    for relative in DATA:
        copy_missing(source / relative, probe / relative)
    migrate_overlay_settings(old, root)

    config = profile(source)
    if not config.is_file():
        previous = source / "companion.py"
        shared = config.parents[2] / "companion.json"
        if previous.is_file() and '"installs"' not in previous.read_text("utf-8-sig") and shared.is_file():
            config = shared
        else:
            config = source / "companion_config.json"
    copy_missing(config, profile(probe))

    backgrounds = source / "assets/home"
    if backgrounds.is_dir() and not backgrounds.is_symlink():
        for asset in backgrounds.iterdir():
            if not asset.is_symlink() and (asset.name == "names.json" or re.fullmatch(
                    r"hi_.*\.(webp|jpg|jpeg|png|mp4)", asset.name, re.I)):
                copy_missing(asset, probe / "assets/home" / asset.name)

    source_chat = source / "logs/companion-chat.sqlite3"
    target_chat = probe / "logs/companion-chat.sqlite3"
    if source_chat.is_file() and not target_chat.exists():
        target_chat.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target_chat.parent) as scratch:
            temporary = Path(scratch) / "chat.sqlite3"
            with closing(sqlite3.connect(source_chat.as_uri() + "?mode=ro", uri=True)) as source_db, \
                    closing(sqlite3.connect(temporary)) as output:
                source_db.backup(output)
            temporary.rename(target_chat)


def record_migration(marker, source_name):
    marker.parent.mkdir(parents=True, exist_ok=True)
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(source_name, encoding="utf-8")
    temporary.replace(marker)


def migrate_version(root, check=False):
    probe = root / "svwb-probe"
    marker = probe / "logs" / ".upgrade-complete"
    match = VERSION_DIR.fullmatch(root.name)
    if not match or marker.exists():
        return
    current = tuple(int(part) for part in match.groups() if part is not None)
    update_source = marker.with_name(".update-source")
    if update_source.is_file():
        name = update_source.read_text(encoding="utf-8").strip()
        old = root.parent / name
        previous = VERSION_DIR.fullmatch(name)
        valid = previous and tuple(int(part) for part in previous.groups() if part is not None) < current
        if not valid or old.resolve() != old or not (old / "svwb-probe/app.py").is_file():
            print("旧版目录不可用，直接启动新版")
            if not check:
                record_migration(marker, root.name)
                update_source.unlink(missing_ok=True)
            return
    else:
        candidates = []
        for old in root.parent.iterdir():
            m = VERSION_DIR.fullmatch(old.name)
            if m and old.resolve() == old and (old / "svwb-probe/app.py").is_file():
                logs = old / "svwb-probe/logs"
                if (logs / ".update-source").is_file() and not (logs / ".upgrade-complete").is_file():
                    continue
                version = tuple(int(part) for part in m.groups() if part is not None)
                if version < current:
                    candidates.append((version, old))
        if not candidates:
            return
        _, old = max(candidates)
    source = old / "svwb-probe"
    if check:
        print("可迁移的旧版：", old)
        return
    from parent_guard import _alive
    import singleton
    if singleton.exists("SvwbConsole"):
        raise OSError("请先关闭旧版助手，再启动新版")
    for name in ("_app.pid", "frida_live.lock"):
        path = source / "logs" / name
        if path.is_file():
            pid = path.read_text().strip()
            if pid.isdigit() and _alive(int(pid)):
                raise OSError("请先关闭旧版助手和读取器，再启动新版")
    migrate_data(old, root)
    record_migration(marker, old.name)
    update_source.unlink(missing_ok=True)
    print("已迁移旧版资料：", old)


def upgrade(root, check=False):
    if check:
        return migrate_version(root, True)
    import msvcrt
    log_dir = root / "svwb-probe" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / ".upgrade.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            migrate_version(root)
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


if __name__ == "__main__":
    try:
        upgrade(ROOT, "--check" in sys.argv)
    except OSError as exc:
        print("升级未完成：", exc, file=sys.stderr)
        sys.exit(1)
