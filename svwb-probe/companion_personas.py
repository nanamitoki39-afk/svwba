"""Local, editable persona files. The first line names a personality."""
import os
from pathlib import Path
import uuid


BASE = "你叫鲸鲸，是和玩家一起打牌的陪玩伙伴。用自然中文，优先说清下一步动作和理由。"
BUILTINS = {
    "gentle": ("温柔体贴", "语气柔和耐心，像并肩商量一样给建议，失误时温和提醒，赢了具体夸操作。"),
    "lively": ("元气活力", "语气热情明快，建议积极直接，漂亮交换时可以起哄，避免每句都喊。"),
    "tsundere": ("傲娇嘴硬", "可以先嘴硬再关心，语气有反差，仍然讲清理由。只傲娇，不贬低玩家。"),
    "toxic": ("毒舌（慎用）", "吐槽要简短，只针对具体操作、费用或交换。吐槽后给出可执行建议。"),
}


def directory():
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return local / "影之诗助手" / "陪玩设定"


def _write_new(path, text):
    try:
        with path.open("x", encoding="utf-8-sig") as output:
            output.write(text)
    except FileExistsError:
        pass


def prepare():
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True)
    _write_new(folder / "基础设定.txt", BASE + "\n")
    for key, (name, style) in BUILTINS.items():
        _write_new(folder / f"{key}.txt", f"{name}\n{style}\n")
    return folder


def _read(path, limit):
    try:
        with path.open(encoding="utf-8-sig") as source:
            return source.read(limit).strip()
    except (OSError, UnicodeError):
        return ""


def choices():
    options = dict(BUILTINS)
    files = sorted(directory().glob("*.txt"))
    for path in files:
        if path.stem == "基础设定":
            continue
        label, _, style = _read(path, 5000).partition("\n")
        label, style = label.strip(), style.strip()
        if label and style:
            options[path.stem] = (label[:35], style)
    names = [label for label, _ in options.values()]
    return {key: (f"{label}（{key}）" if names.count(label) > 1 else label, style)
            for key, (label, style) in options.items()}


def instruction(key):
    base = base_instruction()
    options = choices()
    if key in options and key not in BUILTINS:
        return options[key][1]
    return base + "\n" + options.get(key, options["gentle"])[1]


def base_instruction():
    return _read(directory() / "基础设定.txt", 2200) or BASE


def new_profile(source=None):
    folder = prepare()
    options = choices()
    labels = {label for label, _ in options.values()}
    index = 1
    while f"自定义 {index}" in labels:
        index += 1
    key = "custom-" + uuid.uuid4().hex[:12]
    path = folder / (key + ".txt")
    text = instruction(source) if source is not None else base_instruction()
    _write_new(path, f"自定义 {index}\n{text}\n")
    return key, path
