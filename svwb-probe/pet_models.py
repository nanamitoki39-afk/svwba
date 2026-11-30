"""Live2D model choices, available actions and per-model shortcuts."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
import time

HERE = Path(__file__).resolve().parent
BUILTIN = HERE / "_l2d" / "c_0120.model3.json"
STORE = HERE / "pet_models.json"
KEYS = list("1234567890abcdefghijklmnopqrstuvwxyz") + [f"f{i}" for i in range(1, 13)]
MODS = ("Alt", "Ctrl", "Ctrl+Alt")
PET_COMMAND = HERE / "logs" / "_pet_cmd.json"

_TONE_WORDS = {
    "worried": ("别慌", "危险", "小心", "威胁到", "撑不住", "有点悬", "快没血"),
    "sad": ("好可惜", "可惜", "遗憾", "难过", "抱抱", "输了", "输掉"),
    "annoyed": ("气死", "太过分", "真离谱", "气鼓鼓", "生气", "气坏"),
    "surprised": ("没想到", "居然", "竟然", "真的假的", "惊讶", "不会吧"),
    "excited": ("恭喜", "太棒", "赢了", "拿下", "能斩杀", "直接斩杀", "斩杀成立",
                "漂亮！", "厉害！", "好耶", "元气满满", "哈哈", "开心"),
    "playful": ("嘿嘿", "嘻嘻", "逗你", "调皮", "哼，", "就这？", "才、才不是"),
    "warm": ("放心", "没关系", "加油", "慢慢来", "谢谢", "喜欢", "辛苦", "交给我"),
    "thinking": ("我想想", "需要确认", "还不确定", "让我算", "先确认", "有两种"),
}

_MOOD_EXPRESSIONS = {
    "excited": ("开心兴奋", "星星眼", "双手比耶", "happy", "joy", "smile", "笑顔"),
    "worried": ("流汗", "晕晕", "worried", "nervous", "sweat", "困る"),
    "sad": ("悲伤", "哭", "sad", "cry", "悲しい"),
    "annoyed": ("生气", "阴暗", "angry", "mad", "怒り"),
    "surprised": ("感叹号", "呆呆眼", "surprise", "shocked", "びっくり"),
    "playful": ("调皮", "吐舌", "playful", "wink", "ウィンク"),
    "warm": ("脸红", "爱心眼", "love", "blush", "smile", "照れ"),
    "thinking": ("问号", "呆呆眼", "think", "puzzled", "悩む"),
    "neutral": ("neutral", "default", "普通", "通常"),
}


def reply_emotion(text):
    reply = str(text).casefold()
    # Tactical references to a missed lethal should not trigger celebration.
    reply = re.sub(r"(?:没(?:有|能)?|不能|无法|不足以)(?:直接)?(?:斩杀|赢了|拿下)", "", reply)
    return next((mood for mood, phrases in _TONE_WORDS.items()
                 if any(phrase in reply for phrase in phrases)), "neutral")


def emotion_expression(actions, mood, previous=None):
    names = [item.name for item in actions.values() if item.kind == "expression"]
    aliases = _MOOD_EXPRESSIONS.get(mood, _MOOD_EXPRESSIONS["neutral"])
    matches = []
    for alias in aliases:
        for name in names:
            tokens = [part.rstrip("0123456789") for part in re.split(r"[_\s-]+", name.casefold())]
            if (alias == name.casefold() or alias in tokens) and name not in matches:
                matches.append(name)
    return next((name for name in matches if name != previous), matches[0] if matches else "")


def send_reply_cue(text, *, show=False):
    data = {"emotion": reply_emotion(text), "at": time.time()}
    if show:
        data["say"] = text
    temp = None
    try:
        PET_COMMAND.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=PET_COMMAND.parent,
                                         delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False)
        os.replace(temp, PET_COMMAND)
    except OSError:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


@dataclass(frozen=True)
class Action:
    kind: str
    name: str
    index: int = 0
    extra: str = ""
    label: str = ""

    @property
    def id(self):
        return f"{self.kind}:{self.index}:{self.name}"


def catalog(path):
    path = Path(path)
    if not path.name.lower().endswith(".model3.json"):
        raise ValueError("请选择解压后的 .model3.json 文件。")
    doc = json.loads(path.read_text("utf-8-sig"))
    refs = doc.get("FileReferences") if isinstance(doc, dict) else None
    if not isinstance(refs, dict) or not isinstance(refs.get("Textures"), list) or not refs["Textures"]:
        raise ValueError("模型缺少 FileReferences 或纹理列表。")

    def asset(name):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("模型清单里有空的资源路径。")
        file = (path.parent / name).resolve()
        if not file.is_file():
            raise ValueError(f"模型缺少文件：{name}")
        return file

    with asset(refs.get("Moc")).open("rb") as moc:
        if moc.read(4) != b"MOC3":
            raise ValueError("模型的 .moc3 文件无效。")
    for file in refs["Textures"]:
        asset(file)
    for field in ("Physics", "Pose", "UserData"):
        if refs.get(field):
            asset(refs[field])
    actions, declared = {}, set()
    for expr in refs.get("Expressions", []):
        declared.add(asset(expr["File"]))
        a = Action("expression", expr["Name"])
        actions[a.id] = a
    for group, entries in refs.get("Motions", {}).items():
        for i, entry in enumerate(entries):
            file = asset(entry["File"])
            declared.add(file)
            a = Action("motion", group, i, label=f"{group} · {file.name.removesuffix('.motion3.json')}")
            actions[a.id] = a
    # The bundled model also ships loose expressions and motions outside its manifest.
    for kind, suffix, folders in (("expression", ".exp3.json", (".", "expressions")),
                                  ("motion", ".motion3.json", ("motions",))):
        for folder in folders:
            for file in sorted((path.parent / folder).glob("*" + suffix)):
                if file.resolve() in declared:
                    continue
                a = Action(kind, file.name[:-len(suffix)], extra=str(file))
                actions.setdefault(a.id, a)
    return actions


def model_key(path):
    file = Path(path).resolve()
    return "builtin" if file == BUILTIN else os.path.normcase(str(file))


def read_library(legacy):
    try:
        return json.loads(STORE.read_text("utf8"))
    except FileNotFoundError:
        path = legacy.get("model") or BUILTIN
        key = model_key(path)
        profiles = {"builtin": {}}
        profiles.setdefault(key, {})
        return {"active": key, "profiles": profiles}


def save_profile(key, bindings, background, legacy):
    data = read_library(legacy)
    data["active"] = key
    data["profiles"][key] = {"bindings": bindings, "background": background}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=STORE.parent,
                                     delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False, indent=2)
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, STORE)
    finally:
        temp.unlink(missing_ok=True)


def bindings_for(key, profile, actions, legacy):
    if "bindings" in profile:
        return {chord: aid for chord, aid in profile["bindings"].items() if aid in actions}
    if key != "builtin":
        return {}
    exprs = sorted(a.name for a in actions.values() if a.kind == "expression")
    by_key = legacy.get("expression_keys", dict(zip(KEYS[:44], exprs)))
    result = {}
    for k, name in by_key.items():
        aid = Action("expression", name).id
        if aid in actions and k.lower() in KEYS:
            result["Alt+" + k.upper()] = aid
    for k, name in legacy.get("keys", {}).items():
        aid = Action("motion", name).id
        if aid in actions and k.lower() in KEYS:
            result["Ctrl+" + k.upper()] = aid
            result.setdefault("Alt+" + k.upper(), aid)
    return result

