#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
伤害概率分布 —— 用户的核心需求。

需求澄清（用户原话）：
  "我不需要判定主战者的血量，我需要主战者在这次战斗中受到不同伤害的可能性"

所以输出不是"我现在多少血"，而是：
  P(受到 0 点) / P(受到 1 点) / ... / P(受到 N 点)

这正好是蒙特卡洛模拟的直接产物（引擎的 damage.toOpponent.entries）。

伤害公式（用户确认过）：
  伤害 = 胜利方幻境等级 + 残存随从的星级和

用法：
  python tools/damage_dist.py <局面.json> [--sims 20000]
  python tools/damage_dist.py --from-minions <截图>  # 从截图识别后直接算
"""
import io
import json
import os
import queue
import shutil
import subprocess
import threading
import time
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
ROOT = os.path.dirname(PKG)          # 包根（…\影之诗助手-v0.1.0）


def _node_path():
    """
    node 解析顺序（能用随包的就先不用系统装的）：

      1. 环境变量 SVWB_NODE / DSH_NODE（调试时手动指定）
      2. 随包 node\\node.exe —— setup_env.ps1 首次启动时下载解压的（免安装、免管理员）
      3. svwb-probe\\node-path.txt —— 安装器写下的绝对路径（装在别处时）
      4. PATH 里的 node —— 系统自己装过

    ⚠️ 这里以前写死过一条 `C:\\Users\\<开发机>\\.dsh\\...\\node.exe`：
       开发机上能跑，换台机器只是噪音（虽然最后会 fallback 到 PATH）。
       已删，改成"随包优先"。
    """
    for key in ("SVWB_NODE", "DSH_NODE"):
        p = os.environ.get(key)
        if p and os.path.isfile(p):
            return p
    cand = os.path.join(ROOT, "svwb-probe", "node", "node.exe")
    if os.path.isfile(cand):
        return cand
    txt = os.path.join(ROOT, "svwb-probe", "node-path.txt")
    try:
        with io.open(txt, "rb") as fh:
            raw = fh.read()
        p = ""
        for enc in ("utf-8-sig", "gbk"):    # 安装器写 UTF-8；旧文件可能是 ANSI
            try:
                p = raw.decode(enc).strip().strip('"')
                break
            except UnicodeDecodeError:
                p = ""
        if p and os.path.isfile(p):
            return p
    except OSError:
        pass
    # 5. 系统常见安装目录（装过 Node 但没进 PATH 的情况）
    for c in (r"C:\Program Files\nodejs\node.exe",
              r"C:\Program Files (x86)\nodejs\node.exe",
              os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs",
                           "nodejs", "node.exe")):
        if c and os.path.isfile(c):
            return c
    return shutil.which("node") or "node"


NODE = _node_path()


class _Worker:
    """
    常驻 node 模拟器。

    关键收益：省掉「每场都重启 node、重载引擎和知识库」的 ~300ms 固定开销。
    用 stdin/stdout 逐行 JSON 通信，一次启动、反复使用。
    """

    def __init__(self):
        self.proc = None
        self.responses = None
        self.lock = threading.Lock()

    @staticmethod
    def _read_output(proc, responses):
        try:
            for line in proc.stdout:
                responses.put(line)
        except OSError:
            pass
        finally:
            responses.put(None)

    def _start(self):
        jsf = os.path.join(HERE, "extracted", "sim_worker.mjs")
        if not os.path.isfile(jsf):
            return False
        self.proc = subprocess.Popen(
            [NODE, jsf], cwd=PKG,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.responses = queue.Queue()
        threading.Thread(target=self._read_output, args=(self.proc, self.responses), daemon=True).start()
        return True

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _stop(self):
        proc, self.proc = self.proc, None
        self.responses = None
        if proc is not None:
            proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    def call(self, payload, timeout=20.0):
        with self.lock:
            for attempt in (0, 1):
                try:
                    if not self._alive():
                        self._stop()
                        if not self._start():
                            return None
                    self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
                    line = self.responses.get(timeout=timeout)
                    if not line:
                        raise RuntimeError("worker 无输出")
                    data = json.loads(line)
                    if not data.get("ok"):
                        raise ValueError(data.get("error") or "worker 返回失败")
                    return data["result"]
                except (OSError, queue.Empty, RuntimeError):
                    self._stop()
                    if attempt == 1:
                        return None
        return None


_WORKER = _Worker()


def run_sim(battle, sims=1200, seed="dist", *, budget_ms=None, min_sims=None):
    """Reuse the worker, or use the same protocol in a one-shot process."""
    payload = {"battle": battle, "simulations": sims, "seed": seed,
               "budgetMs": budget_ms, "minSimulations": min_sims}
    got = _WORKER.call(payload)
    if got is not None:
        return got

    worker = os.path.join(HERE, "extracted", "sim_worker.mjs")
    proc = subprocess.run([NODE, worker], input=json.dumps(payload, ensure_ascii=False) + "\n",
                          capture_output=True, cwd=PKG, encoding="utf-8", errors="replace", timeout=45,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = proc.stdout.splitlines()
    if proc.returncode != 0 or not lines:
        raise RuntimeError((proc.stderr or "worker 无输出")[-800:])
    response = json.loads(lines[-1])
    if not response.get("ok"):
        raise ValueError(response.get("error") or "模拟失败")
    return response["result"]


def run_budgeted(battle, budget_ms=300, min_sims=120, max_sims=30000):
    """Compile the matchup once and accumulate all trials in the worker."""
    return run_sim(battle, sims=max_sims, seed=str(time.time_ns()),
                   budget_ms=budget_ms, min_sims=min_sims)


def has_summon_lastword(battle, cards_path=None):
    """
    判断场上是否有「谢幕曲会召唤其他随从」的牌
    （不弑的团结者、慈颜的拥趸、腐臭的僵尸、树海的战士、死亡主持人…）。

    这类连锁模拟更贵，用户允许把预算放宽到 1 秒。
    """
    import json as _json
    try:
        if cards_path is None:
            cards_path = os.path.join(PKG, "lib", "knowledge", "cards.json")
        with io.open(cards_path, encoding="utf-8") as fh:
            db = _json.load(fh)
        by_name = {}
        for c in (db.get("cards") or {}).values():
            n = c.get("name")
            if n and n not in by_name:
                by_name[n] = c
        for side in ("player", "opponent"):
            for f in (battle.get(side) or {}).get("board") or []:
                card = by_name.get(f.get("name"))
                if not card:
                    continue
                for s in (card.get("skills") or []):
                    if s.get("timing") != "when_destroy":
                        continue
                    if s.get("action") in ("summon_token", "random_array", "attach_skill"):
                        return True
    except Exception:
        return False
    return False


def dist_table(damage_obj, hp=None, label=""):
    """
    把引擎的 damage 结构转成「伤害 → 概率」表。

    damage_obj: {denominator, entries:[{value, count, probability, probabilityPercent, cumulative}]}
    """
    if not damage_obj or not damage_obj.get("entries"):
        return None
    tot = sum(e["count"] for e in damage_obj["entries"]) or 1
    rows = []
    for e in damage_obj["entries"]:
        rows.append({
            "damage": e["value"],
            "count": e["count"],
            "p": round(e["count"] / tot, 5),
            "pPercent": round(e["count"] / tot * 100, 2),
            "cumulative": e.get("cumulative"),
        })
    rows.sort(key=lambda r: r["damage"])
    # 累计（这是最实用的：P(至少受 N 点)）
    acc = 0.0
    for r in rows[::-1]:
        acc += r["p"]
        r["atLeast"] = round(acc, 5)
    return rows


def format_rows(rows, label, hp=None):
    """人类可读的分布表（含概率条）"""
    if not rows:
        return f"{label}：无数据\n"
    out = [f"{label}（共 {sum(r['count'] for r in rows)} 次样本）"]
    for r in rows:
        bar = "█" * max(0, int(round(r["pPercent"] / 2)))
        line = f"  {r['damage']:>3} 点  {r['pPercent']:>6.2f}%  ≥{r['damage']:+4d}血概率 {r['atLeast']*100:>6.2f}%  {bar}"
        if hp is not None:
            if r["damage"] >= hp:
                line += f"   ← 致死（≥{hp}）"
        out.append(line)
    return "\n".join(out) + "\n"


def compute(battle, sims=1200):
    """返回结构化结果：双方受伤的伤害分布"""
    raw = run_sim(battle, sims)
    win = raw["winRate"]
    dmg_all = raw.get("damage") or {}
    res = {
        "winRate": win,
        "expectedDamage": raw.get("expected"),
        "avgSurvivors": raw.get("avgSurvivors"),
        "avgRounds": raw.get("avgRounds"),
    }
    # 对手掉血 = 我方胜利时
    opp = dist_table(dmg_all.get("toOpponent"))
    # 我方掉血 = 我方失败时
    me = dist_table(dmg_all.get("toPlayer"))
    res["damageToOpponent"] = opp
    res["damageToPlayer"] = me
    return res


def print_result(res, hp_me=None, hp_opp=None):
    w = res["winRate"]
    print(f"\n=== 胜率 {w['player']}%  败率 {w['opponent']}%  平率 {w['draw']}% ===")
    ex = res.get("expectedDamage") or {}
    if ex:
        print(f"（期望掉血：我方 {ex.get('toPlayer', 0):.2f}  对方 {ex.get('toOpponent', 0):.2f}）")
    print("")
    print(format_rows(res["damageToOpponent"], "对方受到的伤害分布", hp_opp))
    print(format_rows(res["damageToPlayer"], "我方受到的伤害分布", hp_me))


def main():
    if "--from-minions" in sys.argv:
        src = sys.argv[sys.argv.index("--from-minions") + 1]
        sys.path.insert(0, HERE)
        import locate_by_samples as LS
        r = LS.run(src)
        if not r["minions"]:
            print("没有识别到随从（这局出现的卡可能还没标注过）")
            return 1
        # 按纵坐标分敌我：上排=对方，下排=我方
        mid = 0.45
        opp = [m for m in r["minions"] if m["box"][1] < mid]
        me = [m for m in r["minions"] if m["box"][1] >= mid]
        battle = {
            "phase": "battle",
            "player": {"hp": 40, "level": 3,
                       "board": [{"name": m["name"], "attack": m["attack"] or 0,
                                  "health": m["health"] or 1, "star": m["star"] or 1} for m in me]},
            "opponent": {"hp": 40, "level": 3,
                         "board": [{"name": m["name"], "attack": m["attack"] or 0,
                                    "health": m["health"] or 1, "star": m["star"] or 1} for m in opp]},
        }
        print(f"识别：我方 {len(me)} 张，对方 {len(opp)} 张")
        for m in me:
            print(f"   我 {m['name']} {m['attack']}/{m['health']} {m['star']}星")
        for m in opp:
            print(f"   敌 {m['name']} {m['attack']}/{m['health']} {m['star']}星")
        res = compute(battle)
        print_result(res)
        return 0

    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    with open(sys.argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
    battle = data.get("battle", data)
    sims = int(sys.argv[sys.argv.index("--sims") + 1]) if "--sims" in sys.argv else 1200
    res = compute(battle, sims)
    print_result(res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
