#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
影之诗/影之幻境 · AI 陪玩（2026-10-27，插件内置模块）

设计：
  · 读 logs/deck_live.json（Frida 常驻写的实时状态）；
  · 检测事件：抽牌/出牌/牌库变化/生命变化；
  · 调 OpenAI 兼容接口（用户自己填 key/base/model，DeepSeek/方舟/本地 Ollama 都行）；
  · 生成 1~2 句短评，回调给 UI 气泡；
  · 语音：Edge TTS（云端、免费、0 显存）→ 临时 mp3 → MCI 播放 → 播完删除。

别人拿到插件：不填 key 就不调用，填了就能用；不联网就只出文字。
"""
import asyncio
import ctypes
import io
import json
import os
import re
import sys
import tempfile
import threading
import time

THINKING_TEXT = "AI 思考中…"
ROLE_READY = "ROLE_READY"
BATTLE_REPLY_SECONDS = 15
CHAT_REPLY_SECONDS = 30

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import companion_personas
import companion_tactics
from companion_personas import BUILTINS as PERSONALITIES


def _user_dir():
    """配置放在用户目录，不随插件包分发（避免打包时泄漏 API Key）。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "影之诗助手")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


CONFIG_PATH = os.path.join(_user_dir(), "companion.json")
LEGACY_CONFIG = os.path.join(HERE, "companion_config.json")
LIVE_PATH = os.path.join(HERE, "logs", "deck_live.json")

DEFAULT_CONFIG = {
    "enabled": False,
    "api_key": "",
    "provider": "通义千问（DashScope）",
    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "model": "qwen3.8-flash",
    "tts_enabled": True,
    "voice": "zh-CN-XiaoxiaoNeural",
    "rate": "+8%",
    "max_per_min": 6,
    "style": "简短、有情绪、像一起打牌的朋友，不剧透对手隐藏信息",
    "api_history": [],
    "personality": "gentle",
}

_KNOW = {"data": None}


def _knowledge():
    """影之诗黑话/梗知识库（companion_knowledge.json）。"""
    if _KNOW["data"] is None:
        try:
            with io.open(os.path.join(HERE, "companion_knowledge.json"),
                         encoding="utf-8") as fh:
                _KNOW["data"] = json.load(fh)
        except Exception:
            _KNOW["data"] = {}
    return _KNOW["data"]


def remember_api(cfg):
    """把当前 API 配置记进历史（AI 设置里可直接选回用过的）。"""
    try:
        cfg = normalize_config(cfg or {})
        key = (cfg.get("api_key") or "").strip()
        if not key:
            return
        item = {"provider": cfg.get("provider") or "",
                "base_url": cfg.get("base_url") or "",
                "model": cfg.get("model") or "",
                "api_key": key}
        cur = load_config()
        hist = list(cur.get("api_history") or [])
        hist = [h for h in hist if not (
            h.get("provider") == item["provider"]
            and h.get("base_url") == item["base_url"]
            and h.get("model") == item["model"])]
        hist.insert(0, item)
        cur["api_history"] = hist[:10]
        save_config(cur)
    except Exception:
        pass

# 语音备选（Edge TTS 在线音色，只保留女声）
VOICES = [
    ("zh-CN-XiaoxiaoNeural", "晓晓（女，活泼）"),
    ("zh-CN-XiaoyiNeural", "晓伊（女，温柔）"),
]

# 模型提供商预设（OpenAI 兼容接口）：选哪个就自动填 base_url + 可选模型列表
PROVIDERS = {
    "DeepSeek": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "火山方舟": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seed-evolving",
        "models": [
            "glm-5-3-flash-260828",
            "glm-5-2-260617",
            "doubao-seed-evolving",
            "doubao-seed-2-1-pro-260628",
            "doubao-seed-2-1-turbo-260628",
            "doubao-seedance-1-0-pro-250528",
        ],
    },
    "OpenAI": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "o3-mini"],
    },
    "Kimi（月之暗面）": {
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
    },
    "通义千问（DashScope）": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "models": ["qwen-plus", "qwen-max", "qwen3.8-flash"],
    },
    "智谱 GLM": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-plus", "glm-5-3-flash"],
    },
    "OpenRouter（含 Claude/GPT）": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "anthropic/claude-3.5-sonnet",
        "models": ["anthropic/claude-3.5-sonnet", "openai/gpt-4o-mini"],
    },
    "Ollama（本地）": {
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:3b",
        "models": ["qwen2.5:3b", "qwen2.5:7b", "llama3.2:3b"],
    },
}


def resolve_provider(cfg, fallback="自定义"):
    """按 Base URL / 模型名推断真实提供商。

    旧配置可能没有 provider，或保存了过时的旧值（例如实际用 DeepSeek，
    界面却仍显示「通义千问」）。这里以显式填写的 Base URL 为准，其次看模型名。
    """
    cfg = cfg or {}
    cur = str(cfg.get("provider") or "").strip()
    base = normalize_base_url(cfg.get("base_url")).lower().rstrip("/")
    model = str(cfg.get("model") or "").strip().lower()
    if base:
        for name, preset in PROVIDERS.items():
            pb = str(preset.get("base_url") or "").strip().lower().rstrip("/")
            if pb and (base == pb or base.startswith(pb + "/")):
                return name
    if model:
        for name, preset in PROVIDERS.items():
            models = [str(m).strip().lower()
                      for m in (preset.get("models") or [])]
            if model in models:
                return name
    if cur in PROVIDERS:
        return cur
    return fallback


def normalize_config(cfg):
    """修正旧配置的 provider / model，避免「用着 DS 却显示千问」。"""
    out = dict(cfg or {})
    try:
        fixed = normalize_base_url(out.get("base_url"))
        if fixed:
            out["base_url"] = fixed
    except Exception:
        pass
    old_provider = str(out.get("provider") or "").strip()
    provider = resolve_provider(out)
    out["provider"] = provider
    preset = PROVIDERS.get(provider)
    if not preset:
        return out
    model = str(out.get("model") or "").strip()
    allowed = [str(m).strip().lower() for m in (preset.get("models") or [])]
    if not model:
        out["model"] = preset.get("model") or ""
        return out
    # 只有「提供商被修正」且模型明显属于另一个提供商时才替换；
    # 显式选了 OpenRouter/Ollama 等、又用别家模型名的配置保持不动。
    if (old_provider != provider and allowed
            and model.lower() not in allowed):
        known_elsewhere = any(
            model.lower() in [str(m).strip().lower()
                              for m in (p.get("models") or [])]
            for name, p in PROVIDERS.items() if name != provider)
        if known_elsewhere:
            out["model"] = preset.get("model") or model
    return out


def load_config():
    cfg = {}
    try:
        with io.open(CONFIG_PATH, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except Exception:
        # 旧版配置在插件目录里：读一次并迁移到用户目录
        try:
            with io.open(LEGACY_CONFIG, encoding="utf-8") as fh:
                cfg = json.load(fh)
            if cfg:
                save_config(cfg)
        except Exception:
            cfg = {}
    base = dict(DEFAULT_CONFIG)
    base.update(cfg or {})
    base = normalize_config(base)
    try:
        fixed_base = normalize_base_url(base.get("base_url"))
        if fixed_base:
            base["base_url"] = fixed_base
    except Exception:
        pass
    # 历史 API 里的旧 provider 也一起修正，否则下拉框仍会显示「千问」。
    hist = []
    for item in base.get("api_history") or []:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        item["provider"] = resolve_provider(item)
        hist.append(item)
    base["api_history"] = hist
    return base


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, CONFIG_PATH)


def _card_name(cid):
    import deck_reader
    name = deck_reader.card_name(cid) or deck_reader.load_names().get(str(cid))
    return name if isinstance(name, str) and name.strip() else "这张牌"


def _named_reply(text, partial=False):
    if partial:
        # SSE 可能把一个卡号切成几段，等编号完整后再显示。
        text = re.sub(r"[#＃][0-9]{0,7}$", "", text)
    return re.sub(r"[#＃]([0-9]+)", lambda m: _card_name(m.group(1)), text)


def _strip_bubble_prefix(text):
    """去掉模型加上的「（气泡）」/「[气泡]」等前缀（模型会误当成输出格式）。"""
    t = (text or "").strip()
    for pref in ("（气泡）", "[气泡]", "(气泡)", "【气泡】", "气泡：", "气泡:"):
        while t.startswith(pref):
            t = t[len(pref):].lstrip("：: 　")
    return t


def _norm(cards):
    """手牌列表 → 名字列表（去重前保留重复）。"""
    return [_card_name(c) for c in (cards or []) if c]


def _guess_class():
    """从当前卡组推断我方职业（卡表 class 众数）。"""
    try:
        import deck_reader
        decks = deck_reader._decks_from_file()
        item = deck_reader._chosen_deck(decks) or next(iter(decks), None)
        if not item:
            return ""
        meta = deck_reader.load_meta()
        from collections import Counter
        c = Counter()
        for cid in item["cards"]:
            v = meta.get(str(cid)) or {}
            cls = v.get("class")
            if cls:
                c[cls] += 1
        if not c:
            return ""
        return {0: "中立", 1: "精灵", 2: "皇家护卫", 3: "巫师",
                4: "龙族", 5: "梦魇", 6: "主教", 7: "复仇者"}.get(
            c.most_common(1)[0][0], "")
    except Exception:
        return ""


def explain_http_error(status, body):
    """将常见 API HTTP 错误转成可操作的中文原因。"""
    text = str(body or "")[:700]
    low = text.lower()
    if status in (401, 403):
        reason = "API Key 无效、已过期，或没有调用该模型的权限。请核对密钥和平台账号状态。"
    elif status == 400:
        reason = "请求被拒绝：模型名、参数或 Base URL 与接口不匹配。请核对提供商预设和模型 ID。"
    elif status == 404:
        reason = ("接口地址或模型/接入点名称不存在。请核对 Base URL"
                  "（通常要带 /v1、/api/v3 等路径）和模型 ID。")
    elif status == 429:
        reason = "请求频率或账户额度已达限制。请稍后重试并检查模型额度。"
    elif status >= 500:
        reason = "模型服务端暂时故障。请稍后重试，或查看服务商状态。"
    elif "model" in low and any(x in low for x in ("not found", "does not exist", "不存在")):
        reason = "模型 ID 不存在或当前账号未开通，请核对模型/接入点名称。"
    elif "余额" in text or "billing" in low or "quota" in low:
        reason = "账户余额或模型额度不足，请检查服务商控制台。"
    else:
        reason = "服务商返回 HTTP 错误，请核对 API 配置和账户状态。"
    detail = " ".join(text.split())
    return "HTTP %s：%s%s" % (status, reason,
                              ("\n服务端信息：" + detail[:280]) if detail else "")


def normalize_base_url(url):
    """把用户填的 Base URL 规范成接口根地址。

    - 没写 http(s):// 自动补 https://
    - 去掉末尾的 /chat/completions（用户常把完整接口粘进来）
    - 去掉多余斜杠
    """
    u = str(url or "").strip().strip('"').strip("'")
    if not u:
        return ""
    if not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    u = u.rstrip("/")
    low = u.lower()
    for suffix in ("/chat/completions", "/completions"):
        if low.endswith(suffix):
            u = u[:-len(suffix)].rstrip("/")
            break
    # 常见服务只填域名时补齐接口前缀，避免 404 / 连接不上。
    try:
        from urllib.parse import urlparse
        host = (urlparse(u).hostname or "").lower()
        path = (urlparse(u).path or "").rstrip("/")
        if not path:
            if host in ("api.deepseek.com", "api.openai.com",
                        "api.moonshot.cn", "openrouter.ai"):
                u += "/v1" if host != "openrouter.ai" else "/api/v1"
            elif host.endswith("volces.com"):
                u += "/api/v3"
            elif host.endswith("dashscope.aliyuncs.com"):
                u += "/compatible-mode/v1"
            elif host == "open.bigmodel.cn":
                u += "/api/paas/v4"
            elif host in ("127.0.0.1", "localhost"):
                u += "/v1"
    except Exception:
        pass
    return u


def _system_proxies():
    """读取环境变量 + Windows 系统代理。

    Clash / v2rayN / 加速器通常只开“系统代理”，requests 默认不读 WinINET，
    结果就是明明浏览器能开网页，陪玩却一直连接超时。
    """
    try:
        import urllib.request
        raw = urllib.request.getproxies() or {}
    except Exception:
        return {}
    out = {}
    for key in ("http", "https"):
        val = str(raw.get(key) or "").strip()
        if val:
            if "://" not in val:
                val = "http://" + val
            out[key] = val
    if "https" not in out:
        allp = str(raw.get("all") or "").strip()
        if allp:
            if "://" not in allp:
                allp = "http://" + allp
            out["https"] = allp
            out.setdefault("http", allp)
    return out


def _force_ipv4():
    """部分网络 IPv6 不可达，requests 会先试 IPv6 卡到连接超时。"""
    try:
        import urllib3.util.connection as conn
        conn.HAS_IPV6 = False
        return True
    except Exception:
        return False


def _new_http_session(requests):
    """新建会话：带系统代理、keep-alive 和流式响应头。"""
    session = requests.Session()
    try:
        proxies = _system_proxies()
        if proxies:
            # 不打印代理地址：里面可能带账号密码
            session.proxies.update(proxies)
            print("AI：已启用系统代理", flush=True)
    except Exception:
        pass
    try:
        session.headers.update({
            "User-Agent": "svwb-companion/1.0",
            "Accept": "text/event-stream",
            "Connection": "keep-alive",
        })
    except Exception:
        pass
    return session


class Companion:
    """事件检测 + LLM 短评 + Edge TTS。"""

    def __init__(self, on_text=None, on_state=None, on_thinking=None, on_emotion=None):
        self.cfg = load_config()
        self.last_error = ""
        self.on_text = on_text or (lambda s: None)
        self.on_state = on_state or (lambda s: None)
        self.on_thinking = on_thinking or (lambda active: None)
        self.on_emotion = on_emotion or (lambda mood: None)
        self._confirmed_role = None
        self._network_gate = threading.Lock()
        self._last = {}
        self._hand = []
        self._deck = None
        self._life = None
        self._last_call = 0.0
        self._last_turn = None
        self._context = None
        self._generation = 0
        self._valid_until = 0.0
        self._in_battle = False      # 是否在对局中（用于对局结束检测）
        self._end_done = False       # 本局结束语是否已说过
        self._last_life = None
        self._lock = threading.Lock()
        self._busy = False
        self._tmp_audio = []
        self._cfg_mtime = 0.0
        self._deck_context_key = None
        self._deck_context = {"name": "", "cards": (), "class": ""}
        self.timing = {}
        self._http_session = None
        self._closed = False

    def close(self):
        """Stop scene collection, invalidate queued replies and close HTTP."""
        self._closed = True
        self._generation += 1
        self._context = None
        self._hand = []
        self._last = {}
        session, self._http_session = self._http_session, None
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    # ---------------- 状态读取 ----------------
    def _live(self):
        try:
            with io.open(LIVE_PATH, encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return None

    def _diff(self, snap, commit=True):
        """返回事件列表。"""
        ev = []
        # 新对局：addr 变了（重开/换局）→ 重置基线，否则会把「上一局结束的牌库」
        # 和「新局开局牌库」的差值报成「有 N 张牌回到了牌库」。
        addr = snap.get("addr")
        if not hasattr(self, "_last_addr") or self._last_addr != addr:
            if commit:
                self._last_addr = addr
                self._deck = snap.get("deck")
                self._life = snap.get("life")
                self._hand = _norm(snap.get("hand"))
            return ev
        hand = _norm(snap.get("hand"))
        deck = snap.get("deck")
        life = snap.get("life")
        if self._deck is not None and deck is not None:
            if deck < self._deck:
                ev.append("牌库减少 %d 张" % (self._deck - deck))
            elif deck > self._deck:
                ev.append("牌库增加 %d 张" % (deck - self._deck))
        if self._life is not None and life is not None and life < self._life:
            ev.append("生命值掉了 %d 点（现在 %d）" % (self._life - life, life))
        old = list(self._hand)
        for name in hand:
            if name in old:
                old.remove(name)
            else:
                ev.append("「%s」加入手牌" % name)
        for name in old:
            ev.append("「%s」离开了手牌" % name)
        if commit:
            self._hand = hand
            self._deck = deck
            self._life = life
        return ev

    # ---------------- LLM ----------------
    def _deck_context_cached(self):
        """只在卡组文件或卡表变更时重新读取并分析当前卡组。"""
        try:
            import deck_reader
            decks_path = os.path.join(HERE, "gamedata", "user_decks.json")
            legacy_path = os.path.join(HERE, "gamedata", "user_deck.json")
            def _stamp(path):
                try:
                    st = os.stat(path)
                    return (st.st_mtime_ns, st.st_size)
                except OSError:
                    return None
            key = (_stamp(decks_path), _stamp(legacy_path),
                   _stamp(deck_reader.META_PATH))
            if key == self._deck_context_key:
                return self._deck_context
            decks = deck_reader._decks_from_file()
            item = deck_reader._chosen_deck(decks) or next(iter(decks), None)
            meta = deck_reader.load_meta()
            from collections import Counter
            classes = Counter()
            cards = tuple(item.get("cards") or ()) if item else ()
            for cid in cards:
                card = meta.get(str(cid)) or {}
                cls = card.get("class")
                if cls:
                    classes[cls] += 1
            cls_id = classes.most_common(1)[0][0] if classes else None
            class_name = {0: "中立", 1: "精灵", 2: "皇家护卫", 3: "巫师",
                          4: "龙族", 5: "梦魇", 6: "主教", 7: "复仇者"}.get(
                              cls_id, "")
            self._deck_context = {"name": item.get("name", "") if item else "",
                                  "cards": cards, "class": class_name}
            self._deck_context_key = key
        except Exception:
            # 读取失败时保留最近一次有效快照，不在每个回合重复扫描。
            pass
        return self._deck_context

    def _use_battle_model(self):
        # The existing control is “启用陪玩”. Older configurations lack use_llm.
        return bool((self.cfg.get("api_key") or "").strip() and self.cfg.get("use_llm", True))

    def _battle_context(self, snap, events, include_roster=False):
        import deck_reader
        meta = deck_reader.load_meta() or {}
        own_cards = []
        effects = []

        def effect(card):
            text = re.sub(r"<br\s*/?>|<hr\s*/?>", "；", card.get("skill") or "", flags=re.I)
            return " ".join(re.sub(r"<[^>]+>", "", text).split())[:450]

        def name(cid, card):
            return card.get("name") or _card_name(cid)

        def board(data, own=False):
            units = data.get("field")
            if not isinstance(units, list):
                return "未知"
            result = []
            for unit in units:
                if not isinstance(unit, dict):
                    continue
                cid = unit.get("cardId")
                card = meta.get(str(cid), {})
                if own:
                    own_cards.append(card)
                label = name(cid, card)
                if card.get("type") in (2, 3):
                    label += "（护符）"
                elif unit.get("atk") is not None and unit.get("life") is not None:
                    label += " %s/%s" % (unit["atk"], unit["life"])
                    attack = unit.get("canAttack")
                    if type(attack) is bool:
                        label += "（可攻击）" if attack else "（本回合不能攻击）"
                if card.get("type") in (2, 3):
                    stacks = unit.get("stacks")
                    if type(stacks) is int and stacks >= 0:
                        label += f"（积蓄{stacks}）"
                    if type(unit.get("canActivate")) is bool:
                        label += "（可启动）" if unit["canActivate"] else "（当前不可启动）"
                active_tags = [word for key, word in (("ward", "守护"), ("barrier", "屏障"),
                               ("ambush", "潜行"), ("destructionImmune", "免于能力破坏"))
                               if unit.get(key) is True]
                if active_tags:
                    label += "（当前" + "、".join(active_tags) + "）"
                rules = effect(card)
                effects.append(rules)
                result.append(label + ("，卡面：" + rules if rules else ""))
            return " | ".join(result) or "空"

        facts = companion_tactics.resources(snap)
        enemy = snap.get("enemy") or {}
        hand = []
        from collections import Counter
        cards = snap.get("hand") or []
        costs = snap.get("hand_costs")
        if snap.get("hand_costs_verified") is not True or not isinstance(costs, list) or len(costs) != len(cards):
            costs = [None] * len(cards)
        else:
            costs = [cost if type(cost) is int and 0 <= cost <= 99 else None for cost in costs]
        for (cid, current), count in Counter(zip(cards, costs)).items():
            card = meta.get(str(cid), {})
            cost = card.get("cost")
            rules = effect(card)
            own_cards.append(card)
            effects.append(rules)
            actual = "；当前费用%d" % current if type(current) is int and 0 <= current <= 99 else ""
            kind = {1: "随从", 2: "护符", 3: "护符", 4: "法术"}.get(card.get("type"))
            if kind == "随从" and type(card.get("atk")) is int and type(card.get("life")) is int:
                kind += " %d/%d" % (card["atk"], card["life"])
            if kind:
                actual += "；" + kind
            hand.append("%s ×%d | 基础费用%s%s | %s" % (
                name(cid, card), count, cost if type(cost) is int else "未知",
                actual, rules or "卡面效果未知"))
        lines = [
            "快照回合%s；我方生命%s；对手生命%s。" % (
                snap.get("turn", "未知"), snap.get("life", "未知"), enemy.get("life", "未知")),
            companion_tactics.describe(facts),
            "我方场上：" + board(snap, own=True),
            "对手场上：" + board(enemy),
            "我方手牌（只标注已确认的当前费用）：",
            *(hand or (["空"] if isinstance(snap.get("hand"), list) and snap.get("handReady") is not False else ["未知"])),
        ]
        for side, player in (("我方", snap), ("对手", enemy)):
            cap = player.get("maxLife", player.get("max_life"))
            life = player.get("life")
            if type(cap) is int and type(life) is int and 0 <= life <= cap:
                lines.append(f"{side}当前生命{life}/{cap}，最多可回复{cap-life}点。")
        if facts["pp"] is not None and facts["own"] is True:
            available, _ = facts["pp"]
            lines.append("已确认普通预算%d；额外能量可用并选择消耗时的预算%d。"
                         % (available, available + 1)
                         if facts["extra"] is True else "已确认普通预算%d。" % available)
        if events:
            lines.append("刚发生：" + "；".join(events[:2]))
        lines.extend(companion_tactics.burn_route(snap, meta, costs, facts, effect))
        lines.extend(companion_tactics.area_damage_notes(snap, meta, costs, facts, effect))
        lines.extend(companion_tactics.artifact_clear_notes(snap, meta, costs, facts, effect))
        lines.extend(companion_tactics.battle_notes(snap, own_cards, effects, facts))
        if include_roster or (type(snap.get("deck")) is int and snap["deck"] > 0):
            try:
                ledger = deck_reader._snapshot_impl(live=snap, allow_scan=False) or {}
                rows = ledger.get("rows") or []
                if include_roster:
                    roster = Counter()
                    for cid, original, _, _ in rows:
                        if original > 0:
                            roster[name(cid, meta.get(str(cid), {}))] += original
                    lines.append("记牌器当前卡组（起始构成）：" + ("、".join(
                        f"{card}×{n}" for card, n in roster.items()) or "未知"))
                lines.extend(companion_tactics.draw_combo_notes(snap, rows, meta, costs, facts, effect))
                lines.extend(companion_tactics.draw_lines(snap, rows, meta, costs, facts, effect))
            except (OSError, ValueError, TypeError, KeyError):
                lines.append("牌库构成暂不可用，抽到斩杀或解场组件的概率未知。")
        return "\n".join(lines)

    def _prompt(self, snap, events, hand_names):
        return "\n".join((
            companion_tactics.RULES,
            "先给推荐路线，列出卡名、顺序、目标和费用，再说明赌抽或备选。若正在对手回合，只分析威胁和下回合计划。",
            self._battle_context(snap, events),
        ))

    def _persona_message(self):
        return {"role": "system", "content":
                "按以下设定扮演陪玩角色。角色设定决定口吻，卡牌规则与实际数据决定操作建议。\n"
                + companion_personas.instruction(self.cfg.get("personality"))}

    def _confirm_role(self, is_current=None, deadline=None):
        persona = self._persona_message()
        cfg = self.cfg
        key = (persona["content"], *(cfg.get(field) for field in
               ("provider", "base_url", "model", "api_key")))
        request = {"role": "user", "content":
                   "先接收上述角色设定。确认可以按它扮演后，只回复 ROLE_READY。"}
        if self._closed or (is_current is not None and not is_current()):
            return None
        if key != self._confirmed_role:
            response = self._call_llm("", timeout=(4, 10), max_tokens=32, stream=False,
                                      messages=[persona, request], is_current=is_current, deadline=deadline)
            if response != ROLE_READY:
                if response:
                    self.last_error = "模型未确认角色设定，请重试或更换模型。"
                return None
            self._confirmed_role = key
        if self._closed or cfg is not self.cfg or (is_current is not None and not is_current()):
            return None
        return [dict(persona), request, {"role": "assistant", "content": ROLE_READY}]

    def _reply_in_role(self, prompt, is_current=None, deadline=None, **kwargs):
        messages = self._confirm_role(is_current, deadline)
        if messages is None:
            return None
        messages.append({"role": "user", "content": prompt})
        return self._call_llm(prompt, messages=messages, is_current=is_current, deadline=deadline, **kwargs)

    def _call_llm(self, prompt, timeout=(6, 20), max_tokens=None,
                  on_chunk=None, stream=True, messages=None, is_current=None, deadline=None):
        if deadline is None:
            return self._request_llm(prompt, timeout, max_tokens, on_chunk, stream, messages, is_current)
        left = deadline - time.monotonic()
        if left <= 0:
            self.last_error = "AI 思考超时"
            return None
        if not self._network_gate.acquire(False):
            self.last_error = "上一次 AI 请求正在收尾，请稍后再试。"
            return None
        finished = threading.Event()
        stopped = threading.Event()
        result, partial = [], []
        latest_emit = 0.0

        def current():
            return (not self._closed and not stopped.is_set() and time.monotonic() < deadline
                    and (is_current is None or is_current()))

        def receive(text):
            nonlocal latest_emit
            if current():
                partial[:] = [text]
                now = time.monotonic()
                if on_chunk and now - latest_emit >= .08:
                    latest_emit = now
                    on_chunk(text)

        def work():
            try:
                result.append(self._request_llm(prompt, tuple(min(t, left) for t in timeout),
                                                max_tokens, receive, stream, messages, current))
            finally:
                self._network_gate.release()
                finished.set()

        try:
            threading.Thread(target=work, name="companion-api", daemon=True).start()
        except (RuntimeError, OSError):
            self._network_gate.release()
            self.last_error = "无法启动 AI 请求"
            return None
        while current() and not finished.wait(min(.10, max(0, deadline - time.monotonic()))):
            pass
        if finished.is_set() and current():
            return (result[0] if result else None) or (partial[0] if stream and partial else None)
        stopped.set()
        if not self._closed and (is_current is None or is_current()):
            self.last_error = "AI 思考超时"
            return partial[0] if stream and partial else None
        return None

    def _request_llm(self, prompt, timeout, max_tokens, on_chunk, stream, messages, is_current):
        """调用 OpenAI 兼容接口。

        · 连接失败（DNS / IPv6 / 代理）时强制 IPv4 重试一次；
        · 陪玩用流式，测试 AI 用非流式，避免等完整 SSE；
        · 所有异常都写入 last_error，不再让后台线程静默死掉。
        """
        if getattr(self, "_closed", False) or (is_current is not None and not is_current()):
            return None
        try:
            import requests
        except Exception as e:
            self.last_error = ("缺少 requests 库（%s）。"
                               "请双击「修复环境.bat」安装。" % e)
            if not getattr(self, "_dep_warned", False):
                self._dep_warned = True
                try:
                    self.on_state("缺少 requests，请双击「修复环境.bat」")
                except Exception:
                    pass
            return None
        exc = getattr(requests, "exceptions", None)

        cfg = self.cfg
        key = (cfg.get("api_key") or "").strip()
        if not key:
            self.last_error = "未填写 API Key。请在 AI 设置中填写有效密钥。"
            return None
        base = normalize_base_url(cfg.get("base_url"))
        if not base:
            base = normalize_base_url(
                (PROVIDERS.get(cfg.get("provider")) or {}).get("base_url"))
        if not base:
            self.last_error = ("未填写 Base URL。请在 AI 设置中选择提供商，"
                               "或填写完整的接口地址。")
            return None
        url = base + "/chat/completions"
        headers = {
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        model = (cfg.get("model") or "").strip()
        if not model:
            model = ((PROVIDERS.get(cfg.get("provider")) or {}).get("model")
                     or "deepseek-chat")
        payload = {"model": model,
                   "messages": messages if messages is not None else
                   [self._persona_message(), {"role": "user", "content": prompt}],
                   "temperature": 0.7,
                   "stream": bool(stream)}
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        started = time.monotonic()
        connected = None
        first = None
        pieces = []
        try:
            session = self._http_session
            if session is None:
                session = _new_http_session(requests)
                self._http_session = session
        except Exception as e:
            self.last_error = "创建 HTTP 会话失败：%s" % str(e)[:180]
            return None

        def _post(timeout_value, stream_value=None):
            if getattr(self, "_closed", False) or (is_current is not None and not is_current()):
                raise RuntimeError("AI 陪玩已关闭")
            if stream_value is None:
                stream_value = bool(stream)
            return session.post(url, json=payload, timeout=timeout_value,
                                headers=headers, stream=stream_value)

        r = None
        try:
            try:
                r = _post(timeout)
            except Exception as e:
                # 只有连接类错误才换 IPv4 重试；读超时重试只会越等越久。
                retry = (not getattr(self, "_closed", False) and exc is not None
                         and not isinstance(e, exc.SSLError) and isinstance(
                    e, (exc.ConnectTimeout, exc.ConnectionError)))
                if not retry:
                    raise
                _force_ipv4()
                try:
                    session.close()
                except Exception:
                    pass
                session = _new_http_session(requests)
                self._http_session = session
                r = _post(timeout)
            connected = time.monotonic()
            # 接口不返回 charset 时 requests 会按 ISO-8859-1 解 → 中文乱码，强制 UTF-8
            try:
                r.encoding = "utf-8"
            except Exception:
                pass
            if r.status_code != 200:
                self.last_error = explain_http_error(r.status_code, r.text)
                return None

            content_type = str(getattr(r, "headers", {}).get("Content-Type", "")).lower()
            if not stream or "application/json" in content_type:
                data = {}
                try:
                    data = r.json() or {}
                except Exception:
                    data = {}
                choice = (data.get("choices") or [{}])[0]
                result = ((choice.get("message") or {}).get("content")
                          or (choice.get("delta") or {}).get("content") or "")
                result = str(result).strip()
                if first is None:
                    first = time.monotonic()
                if result and on_chunk:
                    on_chunk(_named_reply(result))
            else:
                for raw in r.iter_lines(chunk_size=1, decode_unicode=True):
                    if self._closed or (is_current is not None and not is_current()):
                        return None
                    if not raw:
                        continue
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", "replace")
                    if not raw.startswith("data:"):
                        continue
                    chunk = raw[5:].strip()
                    if chunk == "[DONE]":
                        break
                    try:
                        obj = json.loads(chunk)
                        choice = (obj.get("choices") or [{}])[0]
                        delta = (choice.get("delta") or {}).get("content")
                        if delta is None:
                            delta = (choice.get("message") or {}).get("content")
                    except Exception:
                        continue
                    if not delta:
                        continue
                    if first is None:
                        first = time.monotonic()
                    pieces.append(str(delta))
                    if on_chunk:
                        on_chunk(_named_reply("".join(pieces), partial=True))
                result = "".join(pieces).strip()
                if not result:
                    if is_current is not None and not is_current():
                        return None
                    # 兼容不返回 SSE 内容的 OpenAI 代理；用较短超时只补一次。
                    try:
                        r.close()
                    except Exception:
                        pass
                    payload["stream"] = False
                    headers["Accept"] = "application/json"
                    fallback_timeout = (timeout[0], min(12, timeout[1]))
                    r = _post(fallback_timeout, False)
                    connected = time.monotonic()
                    if r.status_code != 200:
                        self.last_error = explain_http_error(r.status_code, r.text)
                        return None
                    data = r.json() or {}
                    choice = (data.get("choices") or [{}])[0]
                    result = (choice.get("message", {}).get("content", "")
                              .strip())
                    if result and on_chunk:
                        on_chunk(_named_reply(result))
            ended = time.monotonic()
            self.timing = {"api_first_byte": connected - started if connected else None,
                           "first_token": first - started if first else None,
                           "total": ended - started}
            if not result:
                self.last_error = ("接口返回成功，但没有文本内容。"
                                   "请确认模型是文本聊天模型，且 Base URL 指向 chat/completions。")
                return None
            print("AI 耗时：接口首包 %.2fs / 模型首段 %s / 总计 %.2fs" % (
                self.timing["api_first_byte"] or 0,
                ("%.2fs" % self.timing["first_token"]
                 if self.timing["first_token"] is not None else "无首段"),
                self.timing["total"]), flush=True)
            self.last_error = ""
            return _strip_bubble_prefix(_named_reply(result)) or None
        except Exception as e:
            msg = ""
            try:
                if exc is not None:
                    if isinstance(e, exc.ConnectTimeout):
                        msg = ("连接超时：无法及时连接 API。请检查网络、DNS 或代理；"
                               "若使用 Clash/加速器，请开启系统代理或设置 HTTPS_PROXY。")
                    elif isinstance(e, exc.ReadTimeout):
                        msg = ("模型响应超时：API 已连接，但模型未及时返回。"
                               "可换 deepseek-chat 等更快的模型，或检查接入点状态。")
                    elif isinstance(e, exc.SSLError):
                        msg = "TLS 安全连接失败：检查系统时间、代理证书或网络拦截。"
                    elif isinstance(e, exc.ConnectionError):
                        msg = ("网络连接失败：请检查网络、代理和 API 地址；"
                               "若使用 Clash/加速器，请开启系统代理或设置 HTTPS_PROXY。")
                if not msg:
                    msg = "请求失败（%s）：%s" % (type(e).__name__, str(e)[:180])
            except Exception:
                msg = "请求失败：%s" % str(e)[:180]
            self.timing = {"api_first_byte": (connected - started) if connected else None,
                           "first_token": (first - started) if first else None,
                           "total": time.monotonic() - started}
            self.last_error = msg
            return None
        finally:
            try:
                if r is not None:
                    r.close()
            except Exception:
                pass

    # ---------------- Edge TTS ----------------
    def _template_reply(self, events, hand_names, snap):
        """Use observed risks for a short fallback when the model is unavailable."""
        enemy = snap.get("enemy") or {}
        attackers = [unit for unit in (enemy.get("field") or [])
                     if type(unit.get("atk")) is int and unit["atk"] > 0]
        life = snap.get("life")
        if attackers and type(life) is int and sum(unit["atk"] for unit in attackers) >= life:
            threat = max(attackers, key=lambda unit: unit["atk"])
            card = _card_name(threat.get("cardId"))
            return f"对面场攻可能威胁到{life}血，优先检查能否解掉{card}。"
        if len(snap.get("field") or []) >= 5:
            return "我方场地满了，考虑先交换腾一格，再下随从或护符。"
        if len(hand_names) >= 9:
            return "手牌已经满了，抽牌前可以先腾一个手牌位。"
        return "先确认当前费用和进化资格，再决定是解场还是保留资源。"

    def _show_reply(self, text):
        from pet_models import reply_emotion
        self.on_emotion(reply_emotion(text))
        self.on_text(text)

    def _speak(self, text):
        if not self.cfg.get("tts_enabled"):
            return
        text = _named_reply(text or "").strip()
        if not text:
            return
        voice = self.cfg.get("voice") or "zh-CN-XiaoxiaoNeural"
        rate = self.cfg.get("rate") or "+0%"
        fd, path = tempfile.mkstemp(suffix=".mp3", prefix="coo_")
        os.close(fd)
        try:
            import edge_tts

            async def _gen():
                c = edge_tts.Communicate(text, voice, rate=rate)
                await c.save(path)

            asyncio.run(_gen())
            if os.path.getsize(path) > 0:
                play_mp3_blocking(path)
        except Exception:
            pass
        finally:
            try:
                os.remove(path)
            except Exception:
                pass

    # ---------------- 主循环 ----------------
    def tick(self):
        if getattr(self, "_closed", False):
            return
        # 配置仅在文件变更时重读，避免每 2 秒重复解析磁盘文件。
        try:
            mt = os.path.getmtime(CONFIG_PATH)
            if mt != self._cfg_mtime:
                self.cfg = load_config()
                self._cfg_mtime = mt
        except Exception:
            pass
        enabled = self.cfg.get("enabled")
        snap = self._live() if enabled else None
        now = time.time()
        if enabled and not snap and now < self._valid_until:
            return
        active = bool(enabled and snap and not snap.get("idle")
                      and now < (snap.get("at") or 0) / 1000.0 + 6)
        context = None
        if active:
            enemy = snap.get("enemy") or {}
            context = (snap.get("addr"), snap.get("turn"), snap.get("handReady"),
                       snap.get("hand"), snap.get("field"), snap.get("life"),
                       enemy.get("field"), enemy.get("life"), snap.get("deck"),
                       companion_tactics.resources(snap),
                       snap.get("hand_costs") if snap.get("hand_costs_verified") is True else None)
        if context is None and self._context is not None:
            self._last_turn = None
            if hasattr(self, "_last_addr"):
                del self._last_addr
        if context != self._context:
            self._generation += 1
            self._context = context
        if active:
            self._valid_until = (snap["at"] / 1000.0) + 6
        if not active:
            if enabled and not self._busy:
                self._maybe_end_battle()
            return
        if self._busy or self._network_gate.locked():
            return
        # 换牌阶段不开口，等他确定手牌再说
        if not snap.get("handReady", bool(snap.get("mulliganDone") or (snap.get("turn") or 0) > 0)):
            return
        # 记录战况（结束判断用）：进入对局、记最后生命
        self._in_battle = True
        self._last_life = snap.get("life")
        if self._end_done:
            self._end_done = False
        # 每个回合最多说一次
        turn = snap.get("turn")
        if turn is not None and turn == self._last_turn and snap.get("addr") == getattr(self, "_last_addr", None):
            return
        with self._lock:
            events = self._diff(snap, commit=False)
        hand_names = _norm(snap.get("hand"))
        if not events and not hand_names and not snap.get("field"):
            if not (snap.get("enemy") or {}).get("field"):
                return
        now = time.time()
        # Respond to a new turn promptly while spacing retries of changed snapshots.
        if now - self._last_call < 3.0:
            return
        with self._lock:
            self._diff(snap)
        self._last_call = now
        if not self._use_battle_model():
            self._last_turn = turn
            # 默认模板：即时开口（LLM 动辄 30~60 秒，对局结束才回来）
            try:
                line = self._template_reply(events, hand_names, snap)
                self._show_reply(line)
                threading.Thread(target=self._speak, args=(line,), daemon=True).start()
            except Exception:
                pass
            return
        self._busy = True
        generation = self._generation

        def is_current():
            return not self._closed and generation == self._generation

        def publish(text):
            if is_current():
                self.on_text(text)

        def _work():
            try:
                prompt = self._prompt(snap, events, hand_names)
                if not is_current():
                    return
                line = self._reply_in_role(prompt, timeout=(4, BATTLE_REPLY_SECONDS),
                                      deadline=time.monotonic() + BATTLE_REPLY_SECONDS,
                                      on_chunk=publish, is_current=is_current)
                if not is_current():
                    return
                self._last_turn = turn
                if line:
                    print("AI 说：%s" % line, flush=True)
                    try:
                        with open(os.path.join(HERE, "logs",
                                               "companion.log"), "a",
                                  encoding="utf-8") as fh:
                            fh.write("%s %s\n"
                                     % (time.strftime("%H:%M:%S"), line))
                    except Exception:
                        pass
                    self._show_reply(line)
                    threading.Thread(target=self._speak, args=(line,),
                                     daemon=True).start()
                else:
                    # 没 key / 请求失败：只写日志，不往宠物气泡上弹错误
                    # （用户 2026-10-29：戳模型时只会显示错误 → 错误不再覆盖气泡）
                    err = getattr(self, "last_error", "") or "未知原因"
                    if "超时" in err:
                        self._show_reply("AI 思考超时。参考：" + self._template_reply(events, hand_names, snap))
                    print("AI 未接入：%s" % err, flush=True)
                    try:
                        with open(os.path.join(HERE, "logs",
                                               "companion-err.log"), "a",
                                  encoding="utf-8") as fh:
                            fh.write("%s AI 未接入：%s\n"
                                     % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                        err))
                    except Exception:
                        pass
            finally:
                self.on_thinking(False)
                self._busy = False

        self._start_thinking(_work)

    def _start_thinking(self, work):
        self.on_thinking(True)
        try:
            threading.Thread(target=work, daemon=True).start()
        except (OSError, RuntimeError):
            self.on_thinking(False)
            self._busy = False
            raise

    def _end_prompt(self, win):
        """对局结束的告别语：输了鼓励，赢了按性格夸/嘲讽。"""
        lines = [
            "你是「鲸鲸」，二头身鲸鱼女仆娘，只输出一句话（不要加任何前缀或括号，比如不要写「（气泡）」）。",
        ]
        if win is None:
            lines.append("对局状态已结束，胜负未知，只说一句中性的陪伴语。")
        elif win:
            lines.append(
                "这局赢了。按性格说一句：温柔/元气就夸主人；傲娇可以嘲讽对手，"
                "用原句梗（「弱小的家伙没资格玩影之诗」「输给你的人都不玩影之诗了」）。")
        else:
            lines.append(
                "这局输了。鼓励主人一句、别嘲讽（「下一把稳的」「别灰心」这种）。")
        lines.append("只说 1 句、15~30 字，别自称 AI。")
        return "\n".join(lines)

    def _maybe_end_battle(self):
        """对局数据过期（10 秒无更新）→ 认为一局结束，按胜负说一句。"""
        if not getattr(self, "_in_battle", False):
            return
        if getattr(self, "_end_done", False):
            return
        self._in_battle = False
        self._end_done = True
        life = getattr(self, "_last_life", None)
        self._last_turn = None
        if hasattr(self, "_last_addr"):
            del self._last_addr
        win = False if life == 0 else None
        if not self._use_battle_model():
            return
        prompt = self._end_prompt(win)
        self._busy = True
        generation = self._generation

        def is_current():
            return not self._closed and generation == self._generation

        def publish(text):
            if is_current():
                self.on_text(text)

        def _work():
            try:
                line = self._reply_in_role(prompt, on_chunk=publish, is_current=is_current,
                                           deadline=time.monotonic() + BATTLE_REPLY_SECONDS)
                if not is_current():
                    return
                if line:
                    self._show_reply(line)
                    try:
                        threading.Thread(target=self._speak, args=(line,),
                                         daemon=True).start()
                    except Exception:
                        pass
            finally:
                self.on_thinking(False)
                self._busy = False

        self._start_thinking(_work)

    def chat_reply(self,history,on_chunk=None):
        """Attach an existing snapshot only for an explicit battle question."""
        if self._closed:return None
        self.cfg=load_config()
        deadline = time.monotonic() + CHAT_REPLY_SECONDS
        messages = self._confirm_role(deadline=deadline)
        if messages is None:
            return None
        messages[0]["content"] += "\n" + companion_tactics.RULES + (
                   "\n只使用本次问题和本次附带的场面判断当前回合；旧聊天里的资源不能当作当前数值。"
                   "用户在本次明确提供的数值可用于计算，若与快照有冲突，提醒确认。")
        recent=history[-21:]
        last = recent[-1] if recent else {}
        lesson = companion_tactics.lesson(str(last.get("content") or ""))
        if lesson:
            messages[0]["content"] += "\n对局教学参考：\n" + lesson
        question = str(last.get("content") or "").strip()
        inspect_scene = last.get("role") == "user" and re.match(
            r"^(?:/对局(?=\s|$)|/?检查场面(?=[\s，。！？：,:!?]|$))", question)
        if inspect_scene and self.cfg.get("enabled"):
            snap = self._live()
            if (snap and snap.get("handReady") and not snap.get("idle") and not snap.get("ended") and not snap.get("retire")
                    and type(snap.get("at")) in (int, float)
                    and 0 <= time.time() - snap["at"] / 1000 <= 6):
                enemy = snap.get("enemy") or {}
                enemy_pp = companion_tactics.resources(enemy)["pp"]
                count = snap.get("opponentHandCount")
                enemy_count = count if type(count) is int and 0 <= count <= 9 else "未知"
                own_count = len(snap["hand"]) if isinstance(snap.get("hand"), list) else "未知"
                from opponent_public import public_counts
                revealed = "、".join(f"{_card_name(cid)}×{n}" for cid, n in public_counts(snap).items())
                messages[0]["content"] += ("\n当前对局快照：\n" + self._battle_context(snap, [], include_roster=True)
                    + f"\n我方手牌数{own_count}，对手手牌数{enemy_count}。"
                    + "\n对手已公开的手牌：" + (revealed or ("无" if snap.get("opponentPublicHandReady") else "未知"))
                    + "\n对手剩余能量/上限：" + ("%d/%d" % enemy_pp if enemy_pp else "未知")
                    + "\n先说当前最值得做的一步，再说明目标、费用和备选；区分起始牌表、剩余牌库与已在手里的牌。")
            else:
                return "当前没有可用的对局快照。请在换牌结束、记牌器读到当前对局后，再发「检查场面」。"
        elif inspect_scene:
            return "请先在设置中启用陪玩，再发「检查场面」。"
        while recent and recent[0].get("role")!="user":recent=recent[1:]
        for item in recent:
            if item.get("role") in ("user","assistant") and isinstance(item.get("content"),str):
                messages.append({"role":item["role"],"content":item["content"][:6000]})
        return self._call_llm("", timeout=(6,30), on_chunk=on_chunk,
                              stream=True, messages=messages, deadline=deadline)

    def test_llm(self):
        """测试连接：短超时 + 短回复，别让用户等太久。"""
        return self._reply_in_role("请按角色设定用一句简短的中文向玩家打招呼。", timeout=(4, 10),
                              max_tokens=48, stream=False)

    def test_tts(self, text="陪玩语音测试，听得见吗？"):
        self._speak(text)


# ---------------- Windows 播放 ----------------
def play_mp3_blocking(path):
    """用 MCI 播放 mp3，阻塞到播完（零依赖）。"""
    try:
        mci = ctypes.windll.winmm.mciSendStringW
        alias = "coo_play_%d" % (int(time.time() * 1000) % 100000)
        buf = ctypes.create_unicode_buffer(256)
        mci('open "%s" type mpegvideo alias %s' % (path, alias), buf, 256, 0)
        mci("play %s wait" % alias, buf, 256, 0)
        mci("close %s" % alias, buf, 256, 0)
    except Exception:
        pass


def main():
    """命令行自测：python companion.py test"""
    cfg = load_config()
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        c = Companion(on_text=lambda s: print("[AI]", s))
        print("cfg:", {k: ("***" if k == "api_key" and v else v)
                       for k, v in cfg.items()})
        if cfg.get("api_key"):
            print("llm:", c.test_llm())
        else:
            print("llm: 未填 api_key")
        c.test_tts()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "voices":
        for v, n in VOICES:
            print(v, n)
        return
    print("用法: companion.py test | voices")


if __name__ == "__main__":
    main()
