"""Watch for a supported Windows game launch when enabled by the current user."""

import ctypes as C
from ctypes import wintypes as W
import hashlib
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import singleton

HERE = Path(__file__).resolve().parent
ENTRY = "Shadowverse Assistant - Game Autostart"
AUTO_LAUNCH = "SVWB_GAME_AUTOSTART"
INSTALL_ID = hashlib.sha256(os.fsencode(os.path.normcase(str(HERE)))).hexdigest()[:16]
CLIENTS = frozenset(("shadowversewb.exe", "shadowverseworldsbeyond.exe",
                     "mumu模拟器x影之诗高清版.o", "mumu模拟器x影之诗高清版.exe",
                     "mumu模拟器x影之诗高清版.o.exe"))


def startup_link():
    buffer = C.create_unicode_buffer(260)
    # CSIDL_STARTUP for the current user. This also handles redirected profiles.
    if C.windll.shell32.SHGetFolderPathW(None, 7, None, 0, buffer) != 0:
        raise OSError("找不到当前用户的 Windows 启动文件夹")
    return Path(buffer.value) / f"{ENTRY}-{INSTALL_ID}.lnk"


def enabled():
    return startup_link().is_file()


def set_enabled(enable):
    link = startup_link()
    if not enable:
        link.unlink(missing_ok=True)
        return

    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    if windowless.is_file():
        python = windowless
    script = Path(__file__).resolve()
    link.parent.mkdir(parents=True, exist_ok=True)
    pending = link.with_suffix(".pending.lnk")
    # WScript's shortcut API writes Windows shell links. Paths go through the
    # environment so quotes, spaces and non-ASCII install paths stay literal.
    command = (
        "$ErrorActionPreference='Stop'; "
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:SVWB_LINK_PATH); "
        "$s.TargetPath=$env:SVWB_WATCH_PYTHON; "
        "$s.Arguments='-B '+[char]34+$env:SVWB_WATCH_SCRIPT+[char]34+' --watch'; "
        "$s.WorkingDirectory=$env:SVWB_WATCH_FOLDER; $s.Save()"
    )
    try:
        subprocess.run(
            [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
             "-NoProfile", "-NonInteractive", "-Command", command],
            env=dict(os.environ, SVWB_LINK_PATH=str(pending), SVWB_WATCH_PYTHON=str(python),
                     SVWB_WATCH_SCRIPT=str(script), SVWB_WATCH_FOLDER=str(HERE)),
            creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, check=True, timeout=10,
        )
        pending.replace(link)
        try:
            subprocess.Popen([str(python), "-B", str(script), "--watch"],
                             cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            link.unlink(missing_ok=True)
            raise
    finally:
        pending.unlink(missing_ok=True)
    # Only the selected installation should start for this Windows account.
    for other in link.parent.glob(f"{ENTRY}-*.lnk"):
        if other != link and re.fullmatch(r"[0-9a-f]{16}", other.stem.removeprefix(ENTRY + "-")):
            other.unlink(missing_ok=True)


class ProcessEntry(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD),
                ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
                ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD),
                ("exe", W.WCHAR * 260)]


def game_processes():
    """Enumerate Windows processes and keep game clients in this session."""
    kernel = C.WinDLL("kernel32", use_last_error=True)
    kernel.CloseHandle.argtypes = (W.HANDLE,)
    kernel.CloseHandle.restype = W.BOOL
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = (W.DWORD, W.DWORD)
    snapshot.restype = W.HANDLE
    first = kernel.Process32FirstW
    next_process = kernel.Process32NextW
    for read in (first, next_process):
        read.argtypes = (W.HANDLE, C.POINTER(ProcessEntry))
        read.restype = W.BOOL
    session_of = kernel.ProcessIdToSessionId
    session_of.argtypes = (W.DWORD, C.POINTER(W.DWORD))
    session_of.restype = W.BOOL
    session = W.DWORD()
    if not session_of(os.getpid(), C.byref(session)):
        raise C.WinError(C.get_last_error())
    handle = snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if handle == C.c_void_p(-1).value:
        raise C.WinError(C.get_last_error())
    try:
        entry = ProcessEntry()
        entry.size = C.sizeof(entry)
        ok = first(handle, C.byref(entry))
        if not ok:
            raise C.WinError(C.get_last_error())
        matches = set()
        while ok:
            if entry.exe.casefold() in CLIENTS:
                owner = W.DWORD()
                if session_of(entry.pid, C.byref(owner)) and owner.value == session.value:
                    matches.add((entry.pid, entry.exe.casefold()))
            ok = next_process(handle, C.byref(entry))
        return matches
    finally:
        kernel.CloseHandle(handle)


def launch_assistant():
    windows = Path(os.environ["SystemRoot"]) / "System32"
    wscript = windows / "wscript.exe"
    if wscript.is_file():
        args = [str(wscript), str(HERE / "launch.vbs")]
    else:
        args = [str(windows / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile",
                "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                "-File", str(HERE / "launch.ps1")]
    subprocess.Popen(args, cwd=HERE, env=dict(os.environ, **{AUTO_LAUNCH: "1"}),
                     creationflags=subprocess.CREATE_NO_WINDOW)


def watch(link, interval=2):
    seen = set()
    while link.is_file() and (HERE / "launch.ps1").is_file():
        try:
            current = game_processes()
            if current - seen and not singleton.exists("SvwbConsole") and link.is_file():
                launch_assistant()
            # Closing the assistant in the same game session is intentional.
            seen = current
        except OSError:
            logging.exception("Game autostart check failed")
            time.sleep(15)
            continue
        time.sleep(interval)


if __name__ == "__main__" and "--watch" in sys.argv:
    link = startup_link()
    if link.is_file() and singleton.acquire("SvwbGameAutostart-" + INSTALL_ID, strict=True):
        # Avoid writing a log on successful polling or a clean user install.
        logging.basicConfig(filename=HERE / "logs/game-autostart.log", encoding="utf-8",
                            level=logging.ERROR, delay=True)
        watch(link)
