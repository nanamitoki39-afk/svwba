"""Rules and observation boundaries for Shadowverse: Worlds Beyond advice."""
import re

from draw_probability import at_least_one, probability_text, remaining_groups

PRIORITIES = (
    "建议优先级由高到低：确认斩杀 → 解场 → 召唤守护随从 → 回血。"
    "先查手里是否已有斩杀或解场牌，并分目标、费用、出牌顺序模拟。"
    "按顺序处理对方所有相关卡牌：多重守护、屏障、潜行、谢幕曲、护符与破坏保护。"
    "对同一目标的一次伤害不能同时计作打脸和解场；清掉守护未必有剩余攻击。"
    "确定能赢就先报顺序，不为找更漂亮的路线额外过牌。比较赌抽与稳解时，保留失败后仍付得起的动作。"
    "同一张牌兼具解场和直伤时，两个命中率不能相加；抽中组件与本回合可斩杀要分开。"
    "手里缺方案时，先查可用过牌、牌库命中率和抽到后剩余费用；"
    "概率路线单独标为赌抽，失败后的已确认备选也说清。"
)

RULES = (
    "《影之诗：超凡世界》对局规则。开局4张牌并可换牌，自己的回合开始抽1张；"
    "出牌消耗本回合剩余能量；卡面基础费不等于当前实费，"
    "打多张牌要逐张核算。后手有额外能量，使用当回合临时+1；本局最多两次，"
    "用过第一次后第6回合起才可能再次可用。以当前客户端按钮为准，只有确认能用才算进预算。"
    "手牌最多9张；场上随从和护符共占最多5格；留意入场曲、召唤与抽牌的顺序。"
    "常规进化先手第5、后手第4回合解锁，+2/+2；超进化先手第7、后手第6回合解锁，+3/+3。"
    "两种点数不能在同一回合各消耗一次。超进化随从在自己的回合免受伤害和能力破坏，"
    "攻击并消灭敌方随从额外打对方主战者1点。新随从通常不能攻击；突进或进化允许攻击随从，"
    "疾驰才允许新下场随从直接攻击主战者。先检查守护和攻击资格。"
    "找斩杀时先保留可攻击随从，再从敌方血量倒推伤害、进化目标与费用。"
    "若主动进化会使另一名随从进化，要先让目标进场，再逐个计入双方的实际攻击增量。"
    "效果进化不另花进化点。已有疾驰或已经能打脸的随从，进化后仍可打脸；"
    "进化本身不让新召唤且无疾驰的随从打脸。群伤逐个比较随从剩余生命而非攻击力；"
    "没有可拦截的守护时，打脸并不要求先清场，但要检查其他实际限制与触发。"
    "寻找抽到就赢的路线时，把场上启动、随从进场抽牌和手牌融合触发都当成独立动作。"
    "可以先用最便宜的过牌，抽中就停；没中再重算可用的新过牌，始终预留终结费用和场地。"
    "起始牌表减已知打出数只给剩余上界，牌库里的确切张数不足以确认时用条件式概率。"
    + PRIORITIES +
    "给出具体先后顺序，"
    "回血至多补到现有生命上限，当前满血的回血收益为0。镜像牌表只说明对手可能携带哪些卡，不等于已在手。"
    "从实际动作后状态规划备选，不能再用已消耗的融合机会、已经离场的护符或下过的牌。普通主动进化仅消耗进化点，不需要留能量。"
    "随从交战用己方攻击力比较目标生命，同时用目标攻击力比较己方生命。双方都受致死伤害时可以同归于尽；敌方攻击高不代表不能换掉它。"
    "回复前复核行动方、实际费用总和、出牌后的空位、合法目标、攻击资格和进化次数，"
    "逐步重算斩杀伤害。只输出建议和必要条件。资料不足就给条件式建议，别把猜测当已确认。"
    "只使用列出的手牌和卡效；不要杜撰对手手牌或把场攻之和当成可打脸伤害。"
)

# Cygames: https://shadowverse-wb.com/chs/system/cardbattle/battle/
# https://shadowverse-wb.com/chs/deck/cardslist/card/?card_id=10061120

# 入门指南 BV1chNezZE3m P1：00:00 职业，00:56 卡牌卡组，02:47 对局与规则，05:39 词条。
# 视频是开服时期的教学。职业特征与现行规则使用 Cygames 官方资料复核。
CLASSES = {
    1: ("精灵", "常利用低费牌累积连击。先算已使用的牌和腾格，再安排吃连击的牌。"),
    2: ("皇家护卫", "常用随从铺场和强化。先查士兵等类型要求及剩余格数，再安排交换和增益。"),
    3: ("巫师", "先分清魔力增幅与土之秘术。手里需要增幅的牌考虑在法术之前保留，土系要先核对土之印数量。"),
    4: ("龙族", "跳费改变后续回合；觉醒检查最大能量点是否达到7。眼下受威胁时先比较解场和跳费。"),
    5: ("梦魇", "唤灵要核对墓场资源；亡者召还要看符合卡效的可复活对象。卖血前先算对方的公开威胁。"),
    6: ("主教", "留意护符位置和倒计时。比较回复、消失与破坏的区别，再决定解场手段。"),
    7: ("超越者", "区分傀儡、创造物等组件，检查它们的使用条件和空位。见到相关卡才推断具体体系。"),
}

CONSTRUCTION = (
    "标准构筑为同一职业加中立共40张，同名通常最多3张，特殊限制依赛制。"
    "随从可以攻击和进化；法术结算后进入墓场且本身不占格；护符留在战场，普通攻击不能选护符。"
    "铜银金虹是稀有度；评估卡组优先看费用曲线、过牌、解场、制胜手段和卡之间的配合。"
    "职业机制只提供候选思路，不代表玩家一定携带某套牌。"
)

KEYWORDS = {
    "入场曲": "检查是否从手牌使用；仅被召唤上场通常不触发入场曲。",
    "谢幕曲": "按破坏触发；消失或回手通常不触发，仍以该卡文字为准。",
    "守护": "有可被攻击的守护时，普通攻击优先受它限制；法术能否选目标看卡效。",
    "突进": "新上场回合能攻击随从，不能仅靠突进打主战者。",
    "疾驰": "新上场就有机会攻击主战者，仍要处理守护与其他限制。",
    "虹吸": "由该随从攻击造成的伤害触发回复，不能把所有伤害都当成回血。",
    "毁灭": "和随从交战时，即使伤害为0也能触发破坏；检查目标是否有免于能力破坏的保护。",
    "吟唱": "看护符剩余倒数和触发时机，不能把尚未触发的效果计入当前场面。",
    "启动": "主动能力的使用条件和费用看该卡。积蓄型护符每个场上实例一回合只能启动一次，叠层不刷新次数。层数归零而离场后，新进场的是另一实例，可同回合启动，仍要支付启动费。",
    "证据": "同类证据进场可能叠到现有证据上。旧实例启动后仍在场时，继续叠层不会得到一次新启动。若需要第二次启动，先核对旧实例能否归零离场、再补一张新证据。",
    "融合": "手牌融合与付费使用宿主牌是两种动作。融合每回合限一次，核对宿主、素材类型与空位。融合本身不消耗能量。只处理融合时效果，不同时结算宿主出牌时的费用、层数变化或其他牌效。",
    "连击": "按本回合使用的牌和卡面阈值安排顺序。",
    "魔力增幅": "核对手中受增幅牌的实际效果和当前费用，再决定法术顺序。",
    "觉醒": "判断最大能量点是否达到7。",
    "爆能强化": "达到阈值时按爆能强化费用结算，不额外加上基础费；出牌顺序会改变触发与否。",
    "进化时": "核对是否实际消耗进化点或超进化点，自动进化通常不会触发这类能力。",
}

# 小型练习题只作为推理范例，不描述当前对局。
SCENARIOS = {
    "费用": "确认当前4费、额外可用，实费3与2的组合共5费。只有用了额外能量才能同回合完成。",
    "场地": "场上已有5张牌，手中是随从和解场法术。先考虑交换腾格，或评估只用法术的路线。",
    "守护": "新下的4攻突进面对3血主战者和守护，不能算作4点打脸；优先验证能否解掉守护。",
    "进化": "本回合已经消耗普通进化点，即使有超进化点也不能再主动消耗一次。卡牌自动进化是另一回事。",
    "召唤": "效果把随从从牌库直接叫上来。核对剩余场地和该随从是否写有其他进场触发，不能把入场曲算进去。",
    "爆能强化": "剩4费时先出不屈的剑斗士会触发爆能强化4，不能再留2费。若先花2费，剑斗士可按基础2费打出，但没有强化。",
    "残局": "用两步以上的路线时，先写每步结算后的费用、空位、已触发次数和剩余目标。"
            "例如场上已有3个单位，一张牌进场还要召唤1个衍生随从，结算后场地已满，第三张随从不能跟进。"
            "若两次随机破坏面对两个合法目标且无补位，则顺序不影响清空；若有第三个目标或谢幕曲补位，就要分支。"
            "被同一张牌的不同条件限制时，分别检查费用、攻击资格和守护，少一个条件也不能贸然宣称斩杀。",
    "复杂场面": "例：敌方3血，有带屏障的2/2守护、3/2守护、潜行4/4、谢幕曲3/3及吟唱护符。"
              "3点全体随从伤害消耗第一道屏障，击破第二个守护和谢幕曲3/3；第一个守护仍在，潜行4/4剩1血，护符不受影响。"
              "结算谢幕曲后重读目标，再决定用单解还是交换；没有可打脸的剩余攻击就不宣称斩杀。",
}


def lesson(question):
    parts = []
    if any(term in question for term in ("职业", "中立", *(name for name, _ in CLASSES.values()))):
        parts.extend(f"{name}：{text}" for name, text in CLASSES.values())
    if any(term in question for term in ("牌组", "卡组", "构筑", "稀有度", "卡牌")):
        parts.append(CONSTRUCTION)
    if "词条" in question:
        parts.extend(f"{word}：{text}" for word, text in KEYWORDS.items())
    else:
        parts.extend(f"{word}：{text}" for word, text in KEYWORDS.items() if word in question)
    parts.extend(f"练习范例：{scenario}" for key, scenario in SCENARIOS.items() if key in question)
    return "\n".join(parts)


def battle_notes(snap, cards, effects, facts):
    notes = []
    classes = {card.get("class") for card in cards if card.get("class") in CLASSES}
    if len(classes) == 1:
        name, tip = CLASSES[next(iter(classes))]
        notes.append(f"可见我方牌与{name}有关，供参考：{tip}")
    terms = " ".join(effects)
    field = snap.get("field")
    if isinstance(field, list) and len(field) == 5:
        notes.append("我方当前无空位。打出站场牌或召唤前，必须先核对场地变化。")
    if facts["own"] is False:
        notes.append("已确认是对手回合，当前只分析威胁。")
    notes.extend(f"{word}：{definition}" for word, definition in KEYWORDS.items() if word in terms)
    if any(card.get("name") == "不屈的剑斗士" for card in cards):
        notes.append("练习范例：" + SCENARIOS["爆能强化"])
    if "使其进化" in terms and facts["evolve"] is True:
        notes.append("斩杀自检：逐一试算让一个已有攻击资格的随从主动进化，同时让另一个已有攻击资格的随从效果进化。两者通常各加2攻，合计加4，只消耗一个进化点。把抽到后能以疾驰打脸的牌也放进试算。")
    if "证据" in terms and "融合" in terms:
        notes.append("出牌顺序自检：先识别场上证据的启动费用、当前层数和是否会归零。若本次启动使旧证据归零离场，再检查手牌中是否能免费融合并召唤新证据；新实例可以再次付启动费。分别计算首抽命中和首抽落空的剩余费用。")
    if "证据" in terms:
        notes.append("证据规则：现存证据与新进场的证据合并并合计层数。不要把叠加当成新增启动机会。")
    return notes


def direct_face_damage(text):
    hit = re.fullmatch(r"(?:对对手的主战者|选择对手的战场上的1个随从或对手的主战者，对其)造成(\d+)点伤害。"
                       r"(?:回复自己的主战者\d+点生命值。)?", text)
    return int(hit[1]) if hit else 0


def burn_route(snap, meta, costs, facts, effect):
    """Minimum-cost subset of observed spells with a literal unconditional face hit."""
    hp = (snap.get("enemy") or {}).get("life")
    if facts["own"] is not True or not facts["pp"] or type(hp) is not int or hp <= 0:
        return []
    pp = facts["pp"][0]
    budget = pp + int(facts["extra"] is True)
    routes = {0: (0, ())}
    for cid, fee in zip(snap.get("hand") or [], costs):
        card = meta.get(str(cid), {})
        if card.get("type") != 4 or type(fee) is not int or not 0 <= fee <= budget:
            continue
        hit = direct_face_damage(effect(card))
        if not hit:
            continue
        for damage, (spent, names) in list(routes.items()):
            new = min(hp, damage + hit)
            cost = spent + fee
            route = names + (card["name"],)
            old = routes.get(new)
            if cost <= budget and (old is None or (cost, len(route)) < (old[0], len(old[1]))):
                routes[new] = (cost, route)
    if hp not in routes:
        return []
    spent, cards = routes[hp]
    extra = "，先用额外能量" if spent > pp else ""
    return [f"手牌直伤路线：{' → '.join(cards)}均选择敌方主战者，共{spent}费{extra}，"
            f"卡面伤害足以覆盖当前{hp}血。核对主战者免伤、减伤及触发效果后再确认斩杀；"
            "这些牌不可同时用于解场。"]


def area_damage_notes(snap, meta, costs, facts, effect):
    """Preview the first unconditional enemy-wide hit, before triggers and modifiers."""
    field = (snap.get("enemy") or {}).get("field")
    if not field or facts["own"] is False:
        return []
    notes = []
    for cid, cost in dict.fromkeys(zip(snap.get("hand") or [], costs)):
        card = meta.get(str(cid), {})
        if card.get("type") != 4:
            continue
        hit = re.match(r"对对手的战场上的所有随从造成(\d+)点伤害。", effect(card))
        if not hit:
            continue
        damage = int(hit[1])
        targets = []
        for unit in field:
            if not isinstance(unit, dict):
                continue
            target = meta.get(str(unit.get("cardId")), {})
            if target.get("type") != 1:
                continue
            hp = unit.get("life")
            if type(hp) is not int or hp <= 0:
                continue
            if unit.get("barrier") is True:
                outcome = "先破屏障"
            elif damage >= hp:
                outcome = "达到当前生命值"
            else:
                outcome = f"预计剩{hp - damage}血"
            targets.append(f'{target.get("name") or "未知随从"}（{outcome}）')
        if targets:
            budget = facts["pp"]
            fee = "当前费用待确认"
            if cost is not None and budget and facts["own"] is True:
                if cost <= budget[0]:
                    fee = f"普通费用足够，剩{budget[0] - cost}费"
                elif facts["extra"] is True and cost == budget[0] + 1:
                    fee = "需要额外能量"
                else:
                    fee = "普通费用不足"
            notes.append(f'{card["name"]}首段群伤{damage}点，{fee}：' + "、".join(targets)
                         + "。按当前生命预估；另查伤害减免、免伤、替代效果和谢幕曲，再决定后续交换。")
    return notes


_EVIDENCE_DRAW = re.compile(r"费用(\d+)【启动】抽取1张卡牌。使自己的战场上的证据-1")
_FUSION_SUMMON = re.compile(r"【融合】护符[； ]*与本卡牌【融合】时，召唤1张『([^』]+)』。")


def draw_combo_notes(snap, rows, meta, costs, facts, effect):
    """Check one charged draw and one hand-fusion refill for a dual-evolution finisher."""
    own, enemy = snap.get("field"), snap.get("enemy") or {}
    hp = enemy.get("life")
    if (facts["own"] is not True or not facts["pp"] or facts["evolve"] is not True
            or type(hp) is not int or hp <= 0 or not isinstance(own, list) or len(own) >= 5):
        return []
    get = lambda cid: meta.get(str(cid), {})
    pp = facts["pp"][0]
    notes = []
    budgets = []
    hand = [get(cid) for cid in snap.get("hand") or []]
    for unit in own:
        if not isinstance(unit, dict):
            continue
        card = get(unit.get("cardId"))
        attack = unit.get("atk")
        if (unit.get("canAttack") is not True or unit.get("evolved") is not False or type(attack) is not int
                or "选择自己的战场上的1个进化前的其他随从，使其进化" not in effect(card)):
            continue
        for cid, _ in remaining_groups(rows, lambda cid: get(cid).get("name")):
            finisher = get(cid)
            atk, fee = finisher.get("atk"), finisher.get("cost")
            if (finisher.get("type") != 1 or "【疾驰】" not in effect(finisher)
                    or type(atk) is not int or type(fee) is not int or not 0 <= fee < pp or attack + atk + 4 < hp):
                continue
            budgets.append(pp - fee)
            notes.append(f'本地斩杀验算：若抽到{finisher["name"]}且实费为{fee}，先下场，再主动进化{card["name"]}'
                         f'并选择让{finisher["name"]}效果进化。两者可打脸时分别为{attack+2}和{atk+2}，'
                         f'共{attack+atk+4}点。主动进化消耗1个普通进化点、0费；出牌后即使剩0费也可进化。'
                         f'普通费用最多可先花{pp-fee}费过牌；另核对守护、减伤和实际攻击资格。')
    if not notes:
        return []
    for unit in own:
        if not isinstance(unit, dict):
            continue
        card = get(unit.get("cardId"))
        text = effect(card)
        act = _EVIDENCE_DRAW.search(text)
        if not act or unit.get("canActivate") is not True:
            continue
        stacks = unit.get("stacks")
        if type(stacks) is not int or stacks < 1:
            continue
        fee = int(act[1])
        if fee > pp:
            continue
        if stacks > 1:
            notes.append(f'{card["name"]}可付{fee}费启动抽1，之后仍有{stacks-1}层。用融合补证据只会叠加，不能再次启动。')
        for draw_card, draw_fee in zip(hand, costs):
            if (draw_card.get("type") == 1 and type(draw_fee) is int
                    and re.fullmatch("本随从进入战场时，抽取1张卡牌。", effect(draw_card))
                    and fee + draw_fee <= max(budgets)
                    and len(hand) < 9 and len(own) <= (4 if stacks == 1 else 3)):
                notes.append(f'另一种第二抽：首抽落空后可用{draw_fee}费下{draw_card["name"]}抽1，'
                             f'两次过牌累计{fee+draw_fee}费，剩{pp-fee-draw_fee}费。若剩余费用及空位足够，仍可出终结牌。')
                break
        if stacks > 1:
            continue
        material = next((c for c in hand if c.get("type") in (2, 3) and "【证据】" in effect(c)), None)
        if not material or len(hand) >= 9:
            continue
        for host in hand:
            summon = _FUSION_SUMMON.search(effect(host))
            if not summon:
                continue
            summoned_name = summon[1]
            summoned_card = (card if card.get("name") == summoned_name else
                             next((c for c in meta.values() if c.get("name") == summoned_name), None))
            if not summoned_card:
                continue
            summoned_text = effect(summoned_card)
            new_act = _EVIDENCE_DRAW.search(summoned_text)
            if "【证据】" not in summoned_text or not new_act or fee + int(new_act[1]) > max(budgets):
                continue
            new_fee = int(new_act[1])
            notes.append(f'本地过牌验算：先启动{card["name"]}，付{fee}费抽1且旧证据归零离场。'
                         f'首抽未中时，若{host["name"]}还可融合，可用{material["name"]}作素材，'
                         f'融合消耗0费，召唤全新的{summoned_name}。新证据再付{new_fee}费抽1，'
                         f'累计{fee+new_fee}费，剩{pp-fee-new_fee}费。融合只移除素材，宿主留在手里。')
            break
    return notes


# Legacy card tables omit traits for these two verified Artifact followers.
_ARTIFACT_FOLLOWERS = {"击针看守", "解析的创造物"}


def artifact_clear_notes(snap, meta, costs, facts, effect):
    own = snap.get("field")
    enemy = (snap.get("enemy") or {}).get("field")
    if (facts["own"] is not True or not facts["pp"] or not isinstance(own, list)
            or not isinstance(enemy, list) or not enemy):
        return []
    if not all(isinstance(unit, dict) and meta.get(str(unit.get("cardId")), {}).get("type") in (1, 2, 3)
               for unit in enemy):
        return []
    targets = [unit for unit in enemy if meta[str(unit["cardId"])]["type"] == 1]

    hand = [(meta.get(str(cid), {}), fee) for cid, fee in zip(snap.get("hand") or [], costs)
            if type(fee) is int and fee >= 0]
    for card, fee in hand:
        text = effect(card)
        token = re.search(r"【入场曲】召唤1个『([^』]+)』。", text)
        if not token or "自己的创造物·随从进入战场时，破坏对手的战场上的随机1个随从。" not in text:
            continue
        if token[1] not in _ARTIFACT_FOLLOWERS or not any(
                c.get("type") == 1 and c.get("name") == token[1] for c in meta.values()):
            continue
        pp = facts["pp"][0]
        budget = pp + int(facts["extra"] is True)
        prefix = f'{card["name"]}的召唤可触发一次破坏。'
        followups = [(other, cost) for other, cost in hand
                     if other.get("type") == 1 and other.get("name") in _ARTIFACT_FOLLOWERS]
        if not followups:
            return [prefix + "手里没有已识别且费用已知的后续创造物。场上已有的创造物不会再次触发进场。"]
        if len(own) > 2:
            return [prefix + f"我方已有{len(own)}个场上单位，敌方有{len(targets)}个随从。宿主本身占1格，召唤物再占1格，后续创造物还需1格。这个顺序的场地容量不足。先打后续创造物也不能补触发，因为当时宿主还没进场。"]
        if len(targets) > 2:
            return [prefix + f"组合至多触发两次破坏，对手有{len(targets)}个随从，单靠组合清不完。"]
        if any(unit.get("destructionImmune") is True for unit in targets):
            return [prefix + "对手有免于能力破坏的随从，不能把这套组合当成清场。"]
        for follow, follow_fee in followups:
            if fee + follow_fee > budget:
                continue
            extra = "，需要先启用额外能量" if fee + follow_fee > pp else ""
            return [f'本地解场验算：先打{card["name"]}（{fee}费），入场召唤的{token[1]}也是创造物，'
                    f'进场触发第一次随机破坏。再打仍在手中的{follow["name"]}（{follow_fee}费），'
                    f'其进场触发第二次。总计{fee+follow_fee}费{extra}，新增占3格，不消耗进化点，'
                    "无需先拿随从交换。对方至多两名随从且无破坏保护或触发补出新随从时，可清空现有随从。"]
        return [prefix + f"后续最便宜的已识别创造物与本牌共{fee+min(cost for _, cost in followups)}费，当前普通预算{pp}。"]
    return []


def _roles(text):
    """Classify candidates by visible card text; targeting and conditions still apply."""
    roles = []
    if "疾驰" in text or re.search(r"对手的主战者[^。；]{0,30}造成[^。；]+点伤害", text):
        roles.append("斩杀组件")
    for sentence in re.split(r"[。；]", text):
        if "随从" not in sentence or ("对手" not in sentence and
                ("所有" not in sentence or "自己" in sentence)):
            continue
        if re.search(r"(?:破坏|消失|造成[^。；]+点伤害)", sentence):
            roles.append("解场组件")
            break
    return roles


def draw_lines(snap, rows, meta, costs, facts, effect):
    total = snap.get("deck")
    if type(total) is not int or total <= 0:
        return []
    get_card = lambda cid: meta.get(str(cid), {})
    groups = remaining_groups(rows, lambda cid: get_card(cid).get("name"))
    if not groups or sum(qty for _, qty in groups) != total:
        return ["牌库构成与实时总数未对齐，斩杀和解场的抽取概率未知。"]

    options = []
    face_spells = []
    enemy_life = (snap.get("enemy") or {}).get("life")
    lines = [f"牌库{total}张。以下按所选牌组和已记录移动估算，不保证候选满足伤害、目标或触发条件。"]
    for cid, qty in groups:
        card = get_card(cid)
        skills = effect(card)
        roles = _roles(skills)
        if not roles or not card.get("name"):
            continue
        cost = card.get("cost")
        options.append((qty, cost, roles))
        if card.get("type") == 4 and type(cost) is int and cost >= 0 and type(enemy_life) is int and enemy_life > 0:
            if direct_face_damage(skills) >= enemy_life:
                face_spells.append((qty, cost, card["name"]))
        lines.append(f'{card["name"]}：{"、".join(roles)}，{qty}张，单抽{probability_text(qty, total)}，'
                     f'基础费{cost if type(cost) is int else "未知"}；{skills}')
    if not options:
        lines.append("卡面筛选未找到明确的打脸或解场候选；其他卡牌联动仍需单独评估。")

    budget = facts["pp"][0] if facts["pp"] is not None and facts["own"] is True else None
    hand = snap.get("hand") or []
    for cid, cost in dict.fromkeys(zip(hand, costs)):
        card = get_card(cid)
        skills = effect(card)
        match = re.search(r"抽取(\d+)张卡牌", skills)
        if not match or not card.get("name"):
            continue
        if facts["own"] is False:
            continue
        if budget is not None and type(cost) is int and cost > budget + int(facts["extra"] is True):
            lines.append(f'{card["name"]}超出已确认的本回合预算，不能列为当前可执行的过牌路线。')
            continue
        draws = int(match[1])
        lines.append(f'手牌过牌候选 {card["name"]}：{skills}；'
                     f'当前费用{cost if cost is not None else "未知"}。')
        pure_draw = card.get("type") == 4 and re.fullmatch(r"抽取\d+张卡牌[。.]?", skills)
        if not 1 <= draws <= total:
            if draws > total:
                lines.append("该抽牌量超过牌库剩余张数，先检查空库败北条件。")
            continue
        if pure_draw:
            # Playing the spell frees one hand slot before drawing.
            kept = min(draws, max(0, 10 - len(hand)))
            if kept < draws:
                lines.append(f"{card['name']}最多留住前{kept}张，后续会爆牌。")
            draws = kept
        elif len(hand) + draws > 9:
            lines.append("过牌可能超过手牌上限，必须先核对结算顺序；可用命中率未知。")
            continue
        for role in ("斩杀组件", "解场组件"):
            hits = sum(qty for qty, _, roles in options if role in roles)
            chance = at_least_one(hits, total, draws)
            lines.append(f'若{card["name"]}让{draws}张抽牌进入手牌，命中至少1张{role}约{chance:.1%}（未筛费用）。')
        # Only quote post-draw budgets for a confirmed-cost spell that just draws.
        if budget is None or cost is None or not pure_draw:
            continue
        for label, available in [("普通能量", budget)] + ([("使用额外能量", budget + 1)] if facts["extra"] is True else []):
            left = available - cost
            if left < 0:
                continue
            finishers = [(qty, name) for qty, fee, name in face_spells if fee <= left]
            if finishers:
                chance = at_least_one(sum(qty for qty, _ in finishers), total, draws)
                names = "、".join(name for _, name in finishers)
                lines.append(f'{card["name"]}按{label}过牌后剩{left}费。抽到单张直伤足以覆盖对手{enemy_life}血'
                             f'且基础费付得起的牌（{names}）约{chance:.1%}。实费和对手减伤仍需确认。')
            for role in ("斩杀组件", "解场组件"):
                hits = sum(qty for qty, fee, roles in options
                           if type(fee) is int and 0 <= fee <= left and role in roles)
                chance = at_least_one(hits, total, draws)
                lines.append(f'{card["name"]}按{label}过{draws}张后剩{left}费；'
                             f'按基础费用筛到至少1张{role}的概率约{chance:.1%}。')
    return lines


def resources(snap):
    """Only explicitly verified snapshot fields are allowed to authorize actions."""
    pp, maximum = snap.get("pp"), snap.get("maxpp")
    valid_pp = (snap.get("pp_verified") is True and type(pp) is int and
                type(maximum) is int and 0 <= pp <= 20 and 0 <= maximum <= 10)
    extra = snap.get("extra_pp_available")
    ep, sep = snap.get("evolve_points"), snap.get("super_evolve_points")
    can_evolve = snap.get("can_evolve")
    can_super = snap.get("can_super_evolve")
    own = snap.get("is_my_turn")
    return {
        "pp": (pp, maximum) if valid_pp else None,
        "extra": False if own is False else extra if type(extra) is bool else None,
        "ep": ep if type(ep) is int and 0 <= ep <= 9 else None,
        "sep": sep if type(sep) is int and 0 <= sep <= 9 else None,
        "evolve": False if own is False or (type(ep) is int and ep == 0)
        else can_evolve if type(can_evolve) is bool else None,
        "super": False if own is False or (type(sep) is int and sep == 0)
        else can_super if type(can_super) is bool else None,
        "own": own if type(own) is bool else None,
    }


def describe(resources):
    def allowed(value):
        return {True: "可用", False: "不可用", None: "未知"}[value]

    pp = resources["pp"]
    return "；".join((
        "剩余费用" + ("%d/%d" % pp if pp else "未知"),
        "当前行动方" + {True: "我方", False: "对手", None: "未知"}[resources["own"]],
        "额外能量点" + allowed(resources["extra"]),
        "进化点%s（本回合%s）" % (
            resources["ep"] if resources["ep"] is not None else "未知", allowed(resources["evolve"])),
        "超进化点%s（本回合%s）" % (
            resources["sep"] if resources["sep"] is not None else "未知", allowed(resources["super"])),
    ))
