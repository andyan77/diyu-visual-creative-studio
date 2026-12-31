"""拿一份照委托原文手写的预期，和委托、授权、专业资料三样原件，核一份委托接收（intake.json）。只用标准库，不引用被测的程序。

应当有什么，全由预期和原件推出，不从交出的结果里数。交出的每一格都要有一条依据对着核，换掉哪一格都要看得出来。

用法：python3 check.py 预期.json intake.json 委托.json 授权.json 资料.md 资料名称 资料版本 运行名
退出码：0 全部对上，1 有确定的错，2 没有确定的错、但有程序说不准的。

预期里每条要求写：
  in     在哪一句原话
  name   这一条叫什么，报错时用它指明对象
  on     说到哪些东西，都要有，竖线隔开的有一个就算。on 里的东西不能被排除在外
  not    不能扯上哪些东西，用来分清同一句里的另一条
  means  说的是什么关系，见 RELATIONS。写成几组的，满足其中一组就算，用来收合法的同义说法
  count  说到哪些数目，连方向和单位，如“最多 1 张”。没有写就是不该有数目，前面加 ? 的可有可无
  force  强度，原文有合理歧义的写成几种。说明的语气也要和强度相符
  each   每份都要，还是整批里有就行。没有写的照 scope 推
  distinct、rule  这一条带的交付数目，写 ? 是带不带都行（数目和“要不同”可以列成一条，也可以拆成两条）
先抵掉双重否定，再核三样：约定的关系成不成立，谁对什么、在哪里（只认几种固定句式，和原话读出来的对着比），数目连方向和单位对不对。
说明里的每个小句都要有交代：没有说到约定关系的那几句，看它是许可、不许、必须还是例外，和这一条相反的判错。
认不出关系、或多出原话没有的字，报“说不准”，不当成对，也不当成错。只核约定的这几种，不做通用推理。
每处不符写明应为什么、读出来是什么，都是能比的值。给人看的话另写，不参与比较。
"""

import hashlib
import json
import re
import sys

RELATIONS = {"是": "肯定", "不": "否定", "可": "允许", "须": "必须", "才": "满足条件才行", "只": "只限它", "当": "只在此时", "除": "除它以外", "定": "由创作者定"}
STATES = {"yes": "肯定", "no": "否定", "free": "不强求"}
CLAUSE = re.compile(r"[，。；！？,;!?\n]+")
# 双重否定先抵掉，后面各处只看一层。“不能不同”“不能不过”里的后一个“不”不是否定。
TWICE = (
    (re.compile(r"不(?:能|得|可以|可|许|准|该|应该?|要)(?:没有|缺少?|少了?)"), "必须有"),
    (re.compile(r"(?:不(?:能|得|可以|可|许|准|该|应该?|要)|无法)不(?!同|过|限|论|管|止)"), "必须"), (re.compile(r"非([^，。；]{1,10}?)不(?:可以|可|行)"), r"必须\1"),
    (re.compile(r"不([^，。；]{1,8}?)(?:就)?不(?:可以|可|行|成)(?![^，。；])"), r"必须\1"), (re.compile(r"(?:没有?|缺了?|少了?)([^，。；]{1,8}?)(?:就|都|是|可)?不(?:可以|可|行|成)(?![^，。；])"), r"必须有\1"),
    (re.compile(r"不是不(可以|能|许)"), r"\1"))
TURNS = re.compile(r"[，,；;]?(?:但是?|可是|然而|而且|并且)")  # 转折和并列后面是另一句
AGAIN = re.compile(r"（另一次列成：(.*)）$", re.S)
# 含“不”“别”“无”等字、却不是否定的说法。先盖住，再数否定词。
PLAIN = re.compile(r"(\w)[不没]\1|有没有|不同|不(?:能|得|可以|可|要|许|准|应|该)?(?:有)?(?:多于|超过)|不(?:能|得|可以|可|要|许|准|应|该)?(?:有)?(?:少于|低于)|差不多|不过|不仅|不论|不管|无论|不限|是否|别的|别人|区别|特别|分别|类别|级别|性别|无扣|非常")
LOOSE = re.compile(r"(可以|也可|可|也许)不|不一定|不必|不用|无需|无须|不需要|不需|不强求|不要求|不强制|(没有?|无|不)必要|(不是|并非|并不|没有?|不)(说|是)?(必须|必需|务必|一定要?|强制|非要|须)")
DENY = re.compile(r"不能|不得|不要|不可以|不可|不许|不准|不应|不该|不宜|不会|没有|除非|未经|未获|禁止|严禁|避免|杜绝|谢绝|拒绝|不|没|未|无|别|勿|禁|非")
AFTER = re.compile(r"^(不[上了成到]|不得(?![^，。；])|[^，。]{0,4}?(是|属于)?(不允许|不可以|不行|不许|不准|禁止|被禁止|不被允许)的?$)")
ALLOW = re.compile(r"可以|可|能|允许|准许|自行|自由|任选|随意|不限|由")
OBLIGE = re.compile(r"必须|务必|一定要|强制|必需|只能|只许|须")
SOFT = re.compile(r"最好|尽量|尽可能|优先|倾向|建议|希望|不强求|可有可无|可选|不必|不一定|随意")
# 这几种绕着说的句式，下面的规则理不清是在否定还是在限定。对不上的只报说不准，由人看，不判成错。
ALLOWED = re.compile(r"可以|可|能|允许|准许|也行|都行|也成|无妨|没关系|随意|不限|任选")
# “不裁也行”是不强求，不是不许。
EITHER = re.compile(r"[不没无][^，。；]{1,8}(也|都)(行|可以|可|成|无妨|没关系|没问题)")
# 例外的说法。“没有例外”不算。
EXCEPT = re.compile(r"(?<![没无])(?<!没有)(?<!不得)例外|除外|除非|除了|以外|之外|除[^，。；]{1,12}外|不在此限|不受此限")
UNLIMITED = re.compile(r"(不作|不做|不设|不加|没有|无|不再)(任何)?(限制|限定|限)")
ROUND = re.compile(r"只要不|或者?不|别处|(别的|其他)地方|先经|须经|(光|单)[换改]")
IFS = re.compile(r"时(?!候|间)|如果|若|一旦|的话|情况下|只要")
WHOLE, SOME = re.compile(r"每一?[套份个款]|各套|所有|全部|套套|一律"), re.compile(r"整批|总共|一共|合计|其中|部分|有的|某一?套")
ONLY = re.compile(r"只|仅|唯一|限定")
TURN = re.compile(r"可以|可|能|允许|必须|须|要|但|却|就|才|也|则|而")
CREATOR = r"(创作者|设计师|搭配师|专家|你们|你方|你)"
OTHERS = r"(委托人|用户|客户|甲方|买家|我们|我)"
AND = re.compile(r"\s*(和|与|或者?|及|以及|、)\s*")
SHORT = re.compile(r"不到|不足")  # 说的是少于，不是否定
DIGIT = {**{name: n for n, name in enumerate("零一二三四五六七八九")}, "两": 2, "十": 10}
N, UNIT = r"(\d+|[一二两三四五六七八九十]+)", r"(张|套|份|位|名|款|件|种|组|幅|次|个(?:人)?|人)"
SPAN = re.compile(rf"([一二两三四五六七八九])([二三四五六七八九十])\s*{UNIT}|{N}\s*(?:到|至|—|–|-|～|~)\s*{N}\s*{UNIT}")
AMOUNT = re.compile(rf"{N}\s*{UNIT}(以内|以下|以上|左右)?")
NOTNUMBER = re.compile(r"哪一|没有一|无一|[一二两三四五六七八九]套之间|另一|每一|同一|这一|那一|任一|某一|唯一|统一|一律|一致|一样|一定|一直|一起|一些|之一|一共|一并|第[一二三四五六七八九十]+")
BOUNDS = (("最多", r"最多|至多|不(?:能|得|可以|可|要|许|准|应|该)?(?:有)?(?:多于|超过)|上限"), ("至少", r"至少|最少|起码|不(?:能|得|可以|可|要|许|准|应|该)?(?:有)?(?:少于|低于)|下限"), ("恰好", r"恰好|正好|刚好|整整|只能|只(?=有?[一二两三四五六七八九十0-9])|仅"), ("大约", r"大约|大概|左右|约"), ("超过", r"超过|多于"), ("少于", r"少于|不到|不足"))
# 说明里常见、又不带新内容的字，包括上面几种关系的用字和数目（数目另外核）。这些以外、那句原话里也没有的字，要人看一眼。
GLUE = set("0123456789唯更改变任何允许准至少多最足超过尽量优先几上下面后前非其他以者自由意随供参考必需务一定恰好约大小于低高此律起码希望这那了候")
GLUE |= set("仍哪着的地得是都均由要须需应必每套个份各共一二两三四五六七八九十只仅可以能够不没有未经无别勿禁止之间在和与或及并且则就才也还再为作做成给让被把将从到对于其中内外时如果若当适合进行使用提供设计展示出现使算作当成委托人创作者决定自行选择方案搭配摆法另区差异明显件张位名款种组（）()“”「」、：:；;，,。.！!？? ")


def settled(text: str) -> str:
    """一层否定、一句一个意思的写法。"""
    text = re.sub(r"(?<=[，,；;])不过", "", text)  # 转折的“不过”不是否定
    for pattern, plain in TWICE:
        text = pattern.sub(plain, text)
    return TURNS.sub("，", text)


def readings(text: str) -> list[str]:
    """一条说明里的几种说法。两次列举说法不同的，程序把另一种写在括号里，两种都要各自成立。"""
    match = AGAIN.search(text)
    return [settled(part) for part in ((text[:match.start()], match[1]) if match else (text,))]


def _cover(text: str, pattern) -> str:
    return pattern.sub(lambda match: "·" * len(match.group()), text)


def _clauses(text: str):
    at = 0
    for part in (*CLAUSE.finditer(text), None):
        end = part.start() if part else len(text)
        if text[at:end].strip():
            yield text[at:end]
        at = part.end() if part else end


def stance(text: str, word: str, others=()) -> list[tuple[str, str, str]]:
    """每次说到 word 时是肯定、否定还是不强求。返回（态度，它前面的那一段，整个小句）。others 是同一条里别的关系词，用来分清否定的是谁。"""
    found = []
    for clause in _clauses(text):
        spots = sorted({(m.start(), m.end()) for one in (word, *others) for m in re.finditer(one, clause)})
        last = None  # 同一小句里上一次说到 word 的（态度，到哪里）
        for match in re.finditer(word, clause):
            # “没有文字和标识”里，否定管到并列的后一样，所以隔着“和、或”的往前看。
            start, at = 0, match.start()
            for low, high in reversed([spot for spot in spots if spot[1] <= match.start()]):
                if not AND.fullmatch(clause[high:at]):
                    start = high
                    break
                at = low
            ahead = _cover(clause[start:match.start()], PLAIN)
            if (either := EITHER.search(clause)) and either.start() < match.start() < either.end():
                state = "free"
            elif free := LOOSE.search(ahead):
                state = "yes" if DENY.search(ahead[:free.start()]) else "free"  # “没有哪一套可以不配”是每套都要配。
            elif last and last[1] == start and last[0] == "no" and not DENY.search(ahead) and not TURN.search(ahead):
                state = "no"  # “不能使用木桌摆放陶瓶”里，否定管到后面那个动作。
            else:
                state = "no" if (len(DENY.findall(ahead)) + bool(AFTER.match(clause[match.end():]))) % 2 else "yes"
            last = state, match.end()
            found.append((state, clause[start:match.start()], clause))
    return found


def said(text: str, pattern) -> bool:
    """真的这样说了，不是在否定它。“不是必须”不算说了必须。"""
    return any(state == "yes" for state, *_ in stance(text, pattern.pattern if hasattr(pattern, "pattern") else pattern))


def mood(clause: str) -> str:
    """一个小句是例外、必须、不强求、许可还是不许。看不出来的是 plain。"""
    line = _cover(clause, UNLIMITED)
    if EXCEPT.search(line):
        return "except"
    if said(line, OBLIGE):
        return "oblige"
    if line != clause or LOOSE.search(line) or EITHER.search(line):
        return "free"
    if states := {state for state, *_ in stance(line, ALLOWED.pattern)}:
        return "permit" if "yes" in states else "deny"
    return "deny" if len(DENY.findall(_cover(line, PLAIN))) % 2 else "plain"


MOODS = {"except": "例外", "oblige": "必须", "free": "不强求", "permit": "允许", "deny": "不许", "plain": "另一句"}
# 同一条里另外多说的一句，和这一条的意思相反的：（这一条是哪一种，那一句是哪一种）。
AGAINST = {("deny", "permit"), ("deny", "except"), ("deny", "oblige"), ("only", "permit"), ("only", "except"), ("must", "free"), ("must", "except"), ("open", "oblige"), ("open", "deny"), ("open", "except"), ("soft", "oblige")}
AGREED = {("open", "permit"), ("open", "free"), ("soft", "permit"), ("soft", "free")}


def _besides(item: dict, group: list[str], groups: list, text: str, known: set[str], phrases=()) -> list[tuple[bool, str]]:
    """说明里没有说到约定关系的那几句，各是什么意思。返回（是不是确定的错，读出来是什么）。一句也不能略过。"""
    lead = [rule for rule in group if rule[0] in "当除"] + [rule for rule in group if rule[0] == "只" and len(group) > 1]
    core = [rule[2:] for rules in groups for rule in rules if rule not in lead and rule[2:]]
    kinds = {rule[0] for rule in group}
    force = item["force"] if isinstance(item["force"], str) else item["force"][0]
    kind = "deny" if "不" in kinds else "open" if kinds & {"定", "可"} else "soft" if force in ("prefer", "reference") else "only" if "只" in kinds else "must"
    found, clauses = [], list(_clauses(text))
    for n, clause in enumerate(clauses):
        # “除了它，没有别的”说的就是只有它。
        if kind == "only" and mood(clause) == "except" and any(re.search(word, clause) for word in item.get("on", ())) and n + 1 < len(clauses) and mood(clauses[n + 1]) == "deny":
            continue
        if any(re.search(word, clause) for word in core) or "定" in kinds and re.search(CREATOR + r"[^，。；]*(决定|定|选|安排)", clause):
            continue
        state = mood(clause)
        if state == "plain" and (amounts(clause) or any(re.search(word, clause) for word in (*item.get("on", ()), *(rule[2:] for rule in lead)))) or any(rule[0] == "除" and state == "except" and re.search(rule[2:], clause) for rule in lead):
            continue
        # 预期写明可以这样补充的，和“其余”说清了是除什么以外的，都是这一条自己的意思。
        if (kind, state) in AGREED or any(clause.strip() in phrase for phrase in phrases) or state == "except" and any(re.search(word, "其余、其他、别的") for word in item.get("on", ())):
            continue
        mine = state == "except" or not [letter for letter in clause if letter not in known]
        found.append(((kind, state) in AGAINST and mine, f"{MOODS[state]}：{clause.strip()}"))
    return found


def _number(word: str) -> int | None:
    if word.isdigit():
        return int(word)
    if len(word) == 1:
        return DIGIT.get(word)
    tens, _, ones = word.partition("十")
    return (DIGIT.get(tens, 1) if tens else 1) * 10 + DIGIT.get(ones, 0) if "十" in word else None


def amounts(text: str) -> list[str]:
    """说到的数目，连方向和单位，写成“最多 1 张”“3 套”“2–3 套”。"""
    found = []
    for clause in _clauses(text):
        line = _cover(clause, NOTNUMBER)
        for match in SPAN.finditer(line):
            low, high, unit = (match[1], match[2], match[3]) if match[1] else (match[4], match[5], match[6])
            found.append(f"{_number(low)}–{_number(high)} {unit}")
        line = _cover(line, SPAN)
        last = 0
        for match in AMOUNT.finditer(line):
            ahead, unit = line[last:match.start()], "人" if match[2] in ("个人", "人") else match[2]
            last = match.end()
            way = next((name for name, words in BOUNDS if re.search(words, ahead)), {"以内": "最多", "以下": "最多", "以上": "至少", "左右": "大约"}.get(match[3], ""))
            if way in ("超过", "少于"):
                way = {"超过": "最多", "少于": "至少"}[way] if DENY.search(_cover(_cover(ahead, SHORT), PLAIN)) else way
            found.append(f"{way} {_number(match[1])} {unit}".strip())
    return found


def excepted(text: str, word: str) -> bool:
    """有没有把 word 排除在外。"""
    return any(re.search(rf"除(?!非)了?去?[^，。；]*?(?:{word})", clause) or re.search(rf"(?:{word})[^，。；]{{0,3}}(以外|之外|外)", clause) for clause in _clauses(text))


def _related(rule: str, text: str, others, on=()) -> tuple[bool, str] | None:
    """一项关系成不成立。成立为空，不成立返回（是不是确定的错，读出来是什么）。"""
    kind, word = rule[0], rule[2:]
    if kind == "定":
        if re.search(rf"(由|归|让|交给)\s*{OTHERS}[^，。；]*(决定|定|选|安排)", text) or re.search(rf"不(能|得|可以|许|要)?(由|归|让|交给)?\s*{CREATOR}[^，。；]*(决定|定|选|安排)", text):
            return True, "由别人定"
        if any(DENY.search(_cover(part["between"], PLAIN)) for part in re.finditer(rf"{CREATOR}(?P<between>[^，。；]*?)(决定|定|选|安排)", text)) or re.search(r"(决定|定|选|安排)不[了得]", text):
            return True, "创作者不能定"
        if said(text, OBLIGE):
            return True, "必须"
        heads = [match.end() for word in on for match in re.finditer(word, text)]
        if heads and (tail := re.search(rf"{CREATOR}|自行|自由|自主|可以|随意|不限|任选", text[max(heads):])) and DENY.search(_cover(text[max(heads):max(heads) + tail.start()], PLAIN)):
            return False, "中间另有否定，看不出定的是不是它"
        return None if re.search(rf"{CREATOR}[^，。；]*(决定|定|选|安排)|(自行|自由|自主)(决定|选择|定|安排|搭配)|可以|随意|不限|任选", text) else (False, "没有写由谁定")
    spots = stance(text, word, others)
    if not spots and kind == "须" and re.search(r"(?:均|各|都)需(?=\s*[一二三四五六七八九十两0-9])", text) and not DENY.search(text):
        return None
    if not spots:
        return False, "没有说到"
    states, clauses = {state for state, _, _ in spots}, [clause for _, _, clause in spots]
    seen = "、".join(STATES[state] for state in STATES if state in states)
    if kind == "除":
        return None if excepted(text, word) else (True, "没有除外")
    if kind == "当":
        if excepted(text, word) or states != {"yes"}:
            return True, "除它以外" if excepted(text, word) else seen
        # 条件要写在“时”前面、“如果”后面，或者后头接着“也、就”。倒过来写的，说的是另一回事。
        told = rf"(?:{word})[^，。；]*?(?:时|的话|情况|场合)|(?:如果|若|当|一旦|要是|只要)[^，。；]*(?:{word})|(?:{word})[^。；]*?[也就都仍还才]"
        return None if re.search(told, text) else (False, "没有写明是条件")
    if kind == "不":
        if states != {"no"}:
            return True, seen
        if any(re.search(r"[不没别][^，。；]{0,2}(只|仅|单|光|全)", ahead) for _, ahead, _ in spots):
            return False, "只是不许只有它"
        return (False, "看情况") if re.search(r"能[^，。；]*就", text) else None
    if states != {"yes"}:
        return True, seen
    if kind == "可":
        if any(said(clause, OBLIGE) for clause in clauses):
            return True, "必须"
        if re.search(r"(只有|仅|只)[^；。]*才", text):
            return True, "只在此时才允许"
        return None if any(ALLOW.search(clause) for clause in clauses) else (False, "没有写明允许")
    if kind == "只":
        return None if any(said(clause, ONLY) for clause in clauses) else (bool(re.search("不是?[只仅]|可以?|也|还|都|或|和|之一|其中|一定|最好", text)), "没有只限它")
    if kind == "才":
        return None if all("才" in ahead for _, ahead, _ in spots) else (True, "没有写要满足条件")
    if kind == "须" and (re.search(rf"(?:{word})[^，。；]{{0,3}}(可以不|可不|不必|不用|无需)", text) or any(SOFT.search(clause) or LATER.search(clause) or (free := re.search(r"(可以|可|允许)[^，。；]{0,4}$", ahead)) and not DENY.search(ahead[:free.start()]) for _, ahead, clause in spots)):
        return True, "不强求"
    return (False, "另加了条件") if kind == "是" and any("才" in ahead for _, ahead, _ in spots) else None


# ---- 谁对什么、在哪里 ----

LATER = re.compile(r"[也都](可以|可|行|成)的?$")  # 说完才放松的许可
ANY = r"(?:东西|物品|物件|物体|事物)"
SETTING = re.compile(r"^[^，。；]*?(?:时候?|的话|情况下|场合)(?=[^，。；])")  # 条件写在同一小句前头的那一段
LEADS = re.compile(r"必须|务必|只能|只许|只要|可以|不可以|不可|不能|不得|不许|不准|不要|不应|不该|不会|不必|不用|禁止|严禁|没有|允许|准许|最好|尽量|优先|最多|至多|至少|最少|起码|一律|应当|应该|需要|任何装法|[不没未别勿禁只仅才都也均要须需应能可会被让使再还就]")
EXTRA = re.compile(r"一[面条根块双把盆样]|任何一?[种个件]?|任意|随便|什么|这[只件张个种套款]?|那[只件张个种套款]?|该|此|的|各|一些|（.*?）|[“”\s、]")
UNITS = r"[张套份位名款件种组幅次个只]"
WHOLE_ONE = re.compile(rf"^(?:每|各|所有|全部)(?:\d+|[一二两三四五六七八九十]+)?{UNITS}(?:摆法|搭配方案|搭配|装法|做法|方案)?$")


def _noun(part: str) -> str:
    """去掉数量、指代和虚字，剩下说的是什么。说的是每一份成果的写成“每份”。"""
    part = LEADS.sub("", re.sub(rf"(?:最多|至多|至少|最少|起码|恰好|正好|大约)?{N}\s*{UNIT}", lambda match: "人" if match[2].endswith("人") else "", part)) if not WHOLE_ONE.match(part) else part
    return "每份" if WHOLE_ONE.match(part) else re.sub(r"(?<=.)[上里中内]$", "", re.sub(ANY, "东西", EXTRA.sub("", part)))


def roles(text: str, act: str) -> dict[str, str]:
    """动作对什么（what）、在哪里（where）。只认：把甲放在乙上、在乙上放甲、甲放在乙上、乙放甲、往乙放甲。认不出的不写。"""
    found: dict[str, str] = {}
    for clause in _clauses(text):
        line = SETTING.sub("", clause) if not re.search(rf"^[^，。；]*?(?:{act})[^，。；]*?时$", clause) else ""
        hits = list(re.finditer(rf"(?<!搭)(?:{act})+", line))
        if not hits or hits[-1].start() and line[:hits[-1].start()].endswith(("当", "作")):
            continue
        head, tail = line[:hits[-1].start()], re.sub(r"^(下来|出来|上去|进去|下|上|出|走|着|了)", "", line[hits[-1].end():])
        if spot := re.match(r"(?:在|到|于)(.+?)(?:之?[上里中内]面?)?$", tail):
            found["where"], tail = _noun(spot[1]), ""
        elif re.match(r"(?:当|作|让)", tail):
            tail = ""
        if part := re.search(r"(?:让|由)(.+)$", head):
            found["who"], head = _noun(re.sub(r"(单手|独自)$", "", part[1])), head[:part.start()]
        for name, pattern in (("what", r"(?:把|将)(.+?)(?=在|往|向|$)"), ("where", r"(?:在|往|向|给|为)(.+?)(?:[上里中内]面?)?(?=把|将|$)")):
            bare = LEADS.sub(" ", head).rstrip() if name == "where" else head.rstrip()
            if (part := re.search(pattern, bare)) and _noun(part[1]) and name not in found:
                found[name], head = _noun(part[1]), bare[:part.start()] + " " + bare[part.end():]
        if not tail and (whole := re.search(r"什么|任何" + ANY, head)):  # “瓶身上什么都不能贴”
            tail, head = "东西", head[:whole.start()]
        tail, front = _noun(tail), _noun(head) if not WHOLE_ONE.match(LEADS.sub("", head).strip()) else "每份"
        if tail:
            found.setdefault("what", tail)
        if front:
            found.setdefault("what" if "what" not in found else "where", front)
        break
    return found


ROLES = {"who": "谁来做", "what": "对什么", "where": "在哪里"}
VERBS = set("贴 放 摆 挂 垫 配 附 给 出 有 提供 加 添 增 拆 用 选 端 装 穿".split())  # 只有动作才问对什么、在哪里


def _miscast(item: dict, group: list[str], text: str, given: dict) -> list[tuple[bool, str, str]]:
    """说明里谁对什么、在哪里，和原话那一句读出来的一不一样。返回（是不是确定的错，应为，读出来是什么）。"""
    # 几份之间怎样算不同，说的不是一个动作。求同意是条件，动作取后面那一条。
    kind, act = next(((rule[0], rule[2:]) for rule in reversed(group) if rule[0] in "不须只可是"), ("", ""))
    if "differ" in item["force"] or not act or act != "参考" and not VERBS >= set(act.split("|")):
        return []
    act = r"[只仅][^，。；]{0,2}参考" if act == "参考" else act
    acted = [word for word in item.get("on", ()) if not re.fullmatch(act, word)]
    if (cast := re.search(r"(?:把|将)([^，。；]+?)(?:当作?|作为?)([^，。；]+)", text)) and any(re.search(word, cast[2]) and not re.search(word, cast[1]) for word in acted):
        return [(False, f"对什么：{acted[0]}", f"对什么：{_noun(cast[1])}")]
    source = next((clause for clause in _clauses(item["in"]) if re.search(act, clause) and any(re.search(word, clause) for word in acted)), None)
    if not source or any(rule[0] == "除" for rule in group):
        return []
    want, got, found = roles(source, act), roles(text, act), []
    if got.get("what") and got.get("what") == want.get("where") and not re.search(rf"[在到于往向把将]|(?:{act})\s*{N}", text):
        got = {"what": got.get("where", ""), "where": got["what"]}  # “贴瓶身、挂墙”动作后面直接写地点，省了“在”。带数量的（“挂一面墙”）是东西
    elsewhere = lambda noun: noun in given["text"] and not any(noun in fact for fact in given["facts"])
    for name, noun in got.items():
        due = want.get(name)
        if noun == due or due and due.endswith(noun) or noun in ("", "它", "每份") or name == "who":
            continue
        if name == "where" and want.get("who", "").startswith(noun):
            continue
        if other := next((role for role, one in want.items() if role != name and noun and (noun == one or role == "who" and one.startswith(noun))), None):
            sure, due = True, due or f"没有另说，{noun}是{ROLES[other]}"  # 同一样东西换了位置
        elif kind == "是":
            continue
        elif due is None and act.startswith("[") and noun in want.get("what", ""):
            sure = False  # 作参考的换成了它的一部分
        elif due is None:
            if not (sure := elsewhere(noun) and noun not in source.replace("的", "") if name == "where" else elsewhere(noun)):
                continue  # 原话没有写明，说明补的也不是委托里别的东西
        elif noun.endswith(due) and "或" not in noun:
            if not (sure := elsewhere(noun[:-len(due)])):
                continue  # 只多了修饰，是不是原话有的另由用字去核
        elif noun in due:
            sure = False  # 只剩修饰，说的那样东西没有了
        else:
            sure = due == "东西" and not re.match(r"别|其他", noun) or "或" in noun or elsewhere(noun)
        found.append((sure, f"{ROLES[name]}：{due or '没有另说'}", f"{ROLES[name]}：{noun}"))
    return found


FORCES = {"must": "必须", "forbid": "不许", "prefer": "偏好", "reference": "只作参考"}


def _tone(force: str | None, text: str) -> tuple[bool, str] | None:
    """说明的语气和强度那一栏合不合。"""
    if force in ("must", "forbid"):
        return (True, "不强求") if SOFT.search(text) else None
    if force == "prefer":
        return (True, "必须") if said(text, OBLIGE) else None if SOFT.search(text) or re.search(r"偏好|更|宜", text) else (False, "没有写出偏好")
    if force == "reference":
        return (True, "必须") if said(text, r"必须|务必|一定要|强制|照搬|照用") else None if "参考" in text else (False, "没有写明只作参考")
    return None


def assess(item: dict, row: dict, known: set[str], phrases=(), given=None) -> list[tuple[str, bool, str, object]]:
    """一条要求说得对不对。返回（哪一栏，是不是确定的错，应为，读出来是什么）。"""
    wrong, groups = [], item.get("means", [])
    groups = groups if groups and isinstance(groups[0], list) else [groups]
    for text in readings(row["text"]):
        tried = []
        for rules in groups:
            words = [rule[2:] for rule in rules if rule[0] != "定"]
            tried.append([(rule, bad) for rule in rules if (bad := _related(rule, text, [word for word in words if word != rule[2:]], item.get("on", ())))])
        # 先看说到的东西对得上的那一组，再比哪一组不符的少。没说到的不能盖过说反了的。
        order = lambda n: (any(read == "没有说到" for _, (_, read) in tried[n]), sum(sure for _, (sure, _) in tried[n]), len(tried[n]))
        best = tried[chosen := min(range(len(tried)), key=order)]
        kinds = {rule[0] for rules in groups for rule in rules}
        clear = not ROUND.search(text) and ("除" in kinds or not re.search(r"除(?!非)", text))
        # 有指定批准方的条件必须保住主体。仅出现该名称不能证明谁在批准。
        if "才" in kinds and re.search(OTHERS, item["in"]) and not re.search(CREATOR, item["in"]):
            if extra := re.search(CREATOR, text):
                wrong.append(("role", False, "原授权主体", f"另有{extra[0]}，须核对授权关系"))
            # 先说动作、再说条件超出这套有限规则能确认的语序。
            if len(groups[chosen]) == 2:
                first, last = (re.search(rule[2:], text) for rule in groups[chosen])
                if first and last and first.start() > last.start():
                    clear = False
        wrong += [("relation", clear and sure, f"{RELATIONS[rule[0]]}{'：' + rule[2:] if rule[2:] else ''}", read) for rule, (sure, read) in best]
        wrong += [("relation", sure and not ROUND.search(text), "只有原话这一层意思", read) for sure, read in _besides(item, groups[chosen], groups, text, known, phrases)]
        if IFS.search(text) and not IFS.search(item["in"]) and not kinds & set("当才"):
            wrong.append(("relation", False, "只有原话这一层意思", "另加了条件"))
        if given:
            wrong += [("role", sure and clear, one, two) for sure, one, two in _miscast(item, groups[chosen], text, given)]
        allowed = {rule[2:] for rules in groups for rule in rules if rule[0] in ("除", "不")}
        wrong += [("relation", clear, f"包括{word}", "除它以外") for word in item.get("on", ()) if word not in allowed and "除" not in kinds and excepted(text, word)]
        numbers, free = amounts(text), [each.lstrip("?").strip() for each in item.get("count", ()) if each.startswith("?")]
        due, left = [each for each in item.get("count", ()) if not each.startswith("?")], list(numbers)
        for each in due:
            hit = next((one for one in left if one in each.split("|")), None)
            if hit is None:
                # 数目对、只是没有读出方向，句里又有不认识的字的，多半是方向换了个说法，定不了错。
                bare = any(one in (part.split(" ", 1)[-1] for part in each.split("|")) for one in left) and any(letter not in known for letter in text)
                wrong.append(("count", clear and not bare, each, numbers))
            else:
                left.remove(hit)
        if [one for one in left if not any(one in each.split("|") for each in free)] and all(name != "count" for name, *_ in wrong):
            # 原话本来没有数目的，单凭多说了一个数目定不了错，要人看一眼。
            wrong.append(("count", clear and bool(item.get("count")), "、".join(due) or "没有数目", numbers))
        if "each" in item and (other := (SOME if item["each"] else WHOLE).search(text)):
            wrong.append(("scope", True, "每份都要" if item["each"] else "整批里有就行", other.group()))
        if tone := _tone(row.get("force"), text):
            wrong.append(("tone", tone[0], FORCES[row["force"]], tone[1]))
        if strange := "".join(letter for letter in re.sub("除非|是否", "", text) if letter not in known):
            wrong.append(("content", False, "只写原话和事实里有的", f"多出“{strange}”"))
    return wrong


def supports(item: dict, quote: str, source: str) -> bool:
    """短引允许省略共享谓语。定位到本版原句后，仍须能指向本项的对象和限定。
    例如并列两物共用“不算不同”，后半句的谓语不能替前一物作证。
    """
    span = item["in"]
    if not quote or quote not in source or not (quote in span or span in quote):
        return False
    if span in quote:
        return "。" not in quote.strip("。").replace(span, "")
    # 原句中的对象依独立预期给出。代词所指可由整句确定，不能要求原话也出现改写里的名词。
    anchors = [word for word in item.get("on", ()) if re.search(word, span)]
    numbers = amounts(span)
    if item.get("count") and numbers and any(not n.startswith("?") for n in item["count"]):
        if not amounts(quote) or any(n not in numbers for n in amounts(quote)):
            return False
        # 省去前置条件的小句只能为该句明确给出的数量关系作短引。
        if quote.strip("。") in _clauses(span) and amounts(quote) == numbers:
            return True
    return bool(anchors) and all(re.search(word, quote) for word in anchors)


def about(item: dict, row: dict) -> bool:
    """这条说明说的是不是这件事。只看说到的东西，不看说得对不对。"""
    near = row["quote"] in item["in"] or item["in"] in row["quote"]
    return near and all(all(re.search(word, text) for word in item.get("on", ())) and not any(re.search(word, text) for word in item.get("not", ())) for text in readings(row["text"]))


NUMBERS = ("goal", "distinct", "separate", "opportunities", "opportunity_limit", "max_outputs", "max_candidates", "discovery")
BLANK = (None, [], {}, "", 0, False, "PREPLAN")  # 没有写的栏，补成这些才算照样没有写


def same(given, made) -> bool:
    """给的每一栏都原样在，多出来的栏都是空的。"""
    if isinstance(given, dict) and isinstance(made, dict):
        return all(key in made and same(value, made[key]) for key, value in given.items()) and all(value in BLANK for key, value in made.items() if key not in given)
    if isinstance(given, (list, tuple)) and isinstance(made, (list, tuple)):
        return len(given) == len(made) and all(map(same, given, made))
    return given == made and type(given) is type(made)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def uncovered(want: dict) -> list[str]:
    """原话里哪几个小句，预期没有归给任何要求、背景或“没有归入”。分交那一句由此得出，此外还有剩，就是预期自己没有写全。"""
    text, taken = want["text"], bytearray(len(want["text"]))
    for part in (*(item["in"] for item in want["requirements"]), *want["loose"], *want.get("background", ()), *want.get("may", ())):
        at = text.find(part)
        while part and at >= 0:
            taken[at:at + len(part)] = b"\1" * len(part)
            at = text.find(part, at + 1)
    found, at = [], 0
    for part in (*CLAUSE.finditer(text), None):
        end = part.start() if part else len(text)
        if text[at:end].strip() and not any(taken[at:end]):
            found.append(text[at:end].strip())
        at = part.end() if part else end
    return found


def due(want: dict, given: dict) -> list[tuple[str, str]]:
    """应当回得到依据的，逐处列出（哪一栏，哪个对象）。只看预期和原件，不看交出了什么，所以少交一处也照样在里面。"""
    commission = given["commission"]
    found = [("requirement.quote", item["name"]) for item in want["requirements"]]
    found += [("goal.quote", "要几套")] if want["goal"] else []
    found += [("separate.quote", "能不能分开交")] if want["separate"] is not None and commission.get("separate") is None else []
    found += [("origins", name) for name in NUMBERS] + [("facts", f"事实 {item['id']}") for item in commission.get("facts", ())]
    found += [(f"commission.{name}", f"委托的 {name}") for name in commission if name not in ("text", "version", "facts")] + [("commission.text", "委托原文"), ("commission.version", "委托版本"), ("commission_ref", "委托摘要")]
    found += [("material", name) for name in ("name", "version", "ref")] + [("limits", name) for name in given["grant"]["limits"]]
    found += [("parent", "上一版")] + [("changes", part) for part, _ in want["changes"]] if given.get("former") is not None else []
    return found


def untraced(want: dict, given: dict, wrong: list[dict]) -> list[tuple[str, str]]:
    """应当回得到依据、实际回不去的。"""
    odd = {(item["field"], item["object"]) for item in wrong if item["sure"]}
    return [spot for spot in due(want, given) if spot in odd or spot[0] == "requirement.quote" and ("requirement", spot[1]) in odd]


def _changed(item: dict, former: dict, want: dict, commission: dict) -> list | None:
    """认出来的一处变化，前值和后值应当是什么。对得上，或者这一处的写法预期没有定，返回空。前值在上一版里找，后值在这一版里找。"""
    was, now, what = item.get("was"), item.get("now"), item["what"]
    old, prior, blank = former["commission"], former["want"], (item["kind"] == "added", item["kind"] == "removed")
    if what.startswith("事实 "):
        due_ = [next((f"text={fact['text']}" for fact in side.get("facts", ()) if f"事实 {fact['id']}" == what), None) for side in (old, commission)]
        return None if all((value is None) == (text is None) and (text is None or text in value.split("；")) for value, text in zip((was, now), due_)) else due_
    if "“" in what:
        quote = what.partition("“")[2].partition("”")[0]
        due_ = [None if blank[0] else quote, None if blank[1] else quote]
        return None if [was, now] == due_ and all(value is None or value in side["text"] for value, side in zip(due_, (old, commission))) else due_
    told = {"交付套数": lambda side: side["goal"] and f"{side['goal']['rule']} {side['goal']['count']}", "至少几个不同的": lambda side: _least(side) and str(_least(side)), "能不能分开交": lambda side: None if side["separate"] is None else str(side["separate"])}.get(what)
    if told:
        return None if [was, now] == [told(prior), told(want)] else [told(prior), told(want)]
    return ["有前值" if not blank[0] else None, "有后值" if not blank[1] else None] if (was is None, now is None) != blank else None


def _least(want: dict) -> int | None:
    """至少要做到的数。只说了一个数目的是近似目标，最多几套是上限，都不算。"""
    return want["goal"]["count"] if want["goal"] and want["goal"]["rule"] in ("exact", "least") else None


def finding(field: str, name: str, one, two, say: str = "", sure: bool = True) -> dict:
    """统一存类型化差异。说明只供阅读，不能作为命中依据。"""
    if not say:
        say = f"{name} · {field} 应为 {str(one)[:160]}，实际 {str(two)[:160]}"
    return {"field": field, "object": name, "want": one, "got": two, "sure": sure, "say": say}


def check(want: dict, got: dict, given: dict) -> list[dict]:
    """逐处对照。返回发现的不符，每处写明哪一栏（field）、哪个对象（object）、应为什么、实际什么。sure 为假是程序说不准，不是错。

    given 是原件：commission 委托（图片已换成摘要），grant 授权，material 资料的名称、版本和正文，run 运行名，former 上一版的委托、预期和委托摘要，没有就是空。
    """
    wrong: list[dict] = []

    def note(*args, **kwargs):
        wrong.append(finding(*args, **kwargs))

    for key in ("goal", "separate"):
        if got.get(key) is not None and not isinstance(got[key], dict):
            note(key, key, "对象或空", got[key], f"{key} 类型错误")
    for key in ("changes", "points", "requirements", "origins"):
        if not isinstance(got.get(key), list) or not all(isinstance(item, dict) for item in got[key]):
            note(key, key, "记录列表", got.get(key), f"{key} 不是记录列表")
    if wrong:
        return wrong
    commission, rows, source, former = got["commission"], got["requirements"], given["commission"], given.get("former")
    told = got["separate"]["apart"] if got["separate"] else commission.get("separate")
    spare = want.get("background", [])  # 背景句，引不引都行
    facts: dict[str, list[str]] = {}
    for item in commission["facts"]:
        facts.setdefault(item["id"], []).append(item["text"])
    goal = got["goal"] or {}
    aim = want["goal"] or {}
    stated = {**want["facts"], **want.get("prefilled", {})}
    for field, name, one, two in (
            ("commission.text", "委托原文", want["text"], commission["text"]), ("commission.version", "委托版本", want["version"], commission["version"]), ("structured", "要求是不是用户写成字段的", want["structured"], got["structured"]),
            ("goal.count", "要几套", aim.get("count"), goal.get("count")), ("goal.rule", "这个数怎么算", aim.get("rule"), goal.get("rule")), ("separate", "能不能分开交", want["separate"], told),
            *(("facts", f"事实 {key}", stated.get(key), facts.get(key)) for key in dict.fromkeys((*stated, *facts)))):
        if not same(one, two):
            note(field, name, one, two)

    # 原件一侧：委托每一栏原样，摘要、资料、授权上限、运行名和上一版都对得上。
    for name in dict.fromkeys((*source, *commission)):
        one, two = source.get(name), commission.get(name)
        if name not in ("text", "version") and not (same(one, two) if name in source else two in BLANK) and not any(item["field"] == "facts" for item in wrong if name == "facts"):
            note("facts" if name == "facts" else f"commission.{name}", f"委托的 {name}" if name != "facts" else "事实的写法", one, two, f"委托的 {name} 不是给的那一份：应为 {one}，实际 {two}")
    material = given["material"]
    for field, name, one, two in (
            ("schema", "格式", "intake/1", got["schema"]), ("run", "运行名", given["run"], got["run"]), ("commission_ref", "委托摘要", digest(commission), got["commission_ref"]), ("parent", "上一版", former and former["ref"], got["parent"]),
            ("distinct", "至少几个不同的", source.get("distinct") if source.get("distinct") is not None else _least(want), got["distinct"]),
            ("material", "name", material["name"], got["material"]["name"]), ("material", "version", material["version"], got["material"]["version"]),
            ("material", "ref", hashlib.sha256(material["text"].replace("\r\n", "\n").encode()).hexdigest(), got["material"]["ref"]), ("material", "adjustments", [], got["material"]["adjustments"]),
            *(("limits", name, given["grant"]["limits"].get(name), got["limits"].get(name)) for name in dict.fromkeys((*given["grant"]["limits"], *got["limits"])))):
        if not same(one, two):
            note(field, name, one, two)

    # 数目和分交引的，是不是说这件事的那一句。
    if want["goal"]:
        quote, places = goal.get("quote"), [item["in"] for item in want["requirements"] if item.get("distinct") == aim["count"]]
        right = quote == source["goal"].get("quote") if source.get("goal") else bool(quote) and quote in want["text"] and "。" not in quote.rstrip("。") and any(quote in place or place in quote for place in places) and any(amounts(quote) == amounts(place) and amounts(quote) for place in places if quote in place or place in quote)
        if not right:
            note("goal.quote", "要几套", source["goal"].get("quote") if source.get("goal") else places, quote, f"要几套引的不是说这个数的那一句，引的是“{quote}”")
    quote = got["separate"] and got["separate"]["quote"]
    if want["separate"] is not None and source.get("separate") is None:
        places = uncovered(want)
        if not quote or quote not in want["text"] or not any(quote.strip("。") == place.strip("。") for place in places):
            note("separate.quote", "能不能分开交", places, quote, f"能不能分开交引的不是说这件事的那一句，引的是“{quote}”")
    elif got["separate"] is not None:
        note("separate.quote", "能不能分开交", None, quote, "委托没有在原话里说，或已经写成字段，却另记了一句")
    by = {item["field"]: item for item in got["origins"]}
    if [item["field"] for item in got["origins"]] != list(NUMBERS):
        note("origins", "八项数目", list(NUMBERS), [item["field"] for item in got["origins"]], "八项数目没有各写明一次是谁给的")
    read = {"goal": bool(want["goal"]), "distinct": _least(want) is not None and not source.get("goal"), "separate": want["separate"] is not None}
    for name in NUMBERS:
        one = "user" if source.get(name) is not None else "words" if read.get(name) else "none"
        quotes = {"goal": [goal.get("quote")], "separate": [quote], "distinct": [None, goal.get("quote")]}.get(name, [None]) if one == "words" else [source["goal"].get("quote") if one == "user" and name == "goal" else None]
        two = by.get(name, {})
        if two.get("by") != one or two.get("quote") not in quotes:
            note("origins", name, {"by": one, "quote": quotes[-1]}, {"by": two.get("by"), "quote": two.get("quote")}, f"{name} 是谁给的：应为 {one}{f'，引“{quotes[-1]}”' if quotes[-1] else ''}，实际 {two.get('by')}，引“{two.get('quote')}”")
        if name in want["untold"] and commission.get(name) is not None:
            note("origins", name, "none", by.get(name), f"委托没有说 {name}，却记成有")

    # 每一条自己的编号和引文。写成字段的，一字不差。
    for n, row in enumerate(rows):
        ask = source["asks"][n] if want["structured"] and n < len(source.get("asks") or ()) else None
        if ask and any(row.get(name) != ask.get(name) for name in ("quote", "text", "force")):
            note("requirement.field", ask["text"], ask, row, f"用户写成字段的“{ask['text']}”没有照样收下")
        if odd := [name for name in ("fixed", "required", "wanted", "open", "why", "between", "minor") if row.get(name) not in BLANK]:
            note("requirement.fate", row["quote"], None, {name: row[name] for name in odd}, f"委托接收不定去向，{row['id']} 却写了 {'、'.join(odd)}")
        if want["structured"] and any(row.get(name) not in BLANK for name in ("each", "distinct", "rule")):
            note("requirement.field", row["text"], None, row.get("each"), f"用户没有写成字段的，{row['id']} 却替他填了")
        if bool(row.get("alone")) != any(item["kind"] == "once" and f"要求 {row['id']}“" in item["text"] for item in got["points"]):
            note("requirement.alone", row["quote"], None, row.get("alone"), f"{row['id']} 是不是只有一次列举列出，和提示对不上")

    # 每条要求先找说的是同一件事的，再核说得对不对。一条说明只要对上一条预期就算有着落。
    # 一条说明只该用它自己那句原话里的字，加上约定的同义说法。别的句子和事实里的字混进来，也要人看一眼。
    letters = {item["name"]: set("".join([item["in"], *want.get("words", ()), *item.get("on", ()), *(rule[2:] for rules in (item.get("means") or []) for rule in ([rules] if isinstance(rules, str) else rules))])) | GLUE for item in want["requirements"]}
    claimed, halves, mine = set(), [], {}
    context = {"text": source["text"], "facts": [fact["text"] for fact in source.get("facts", ())]}

    def report(item, row, field, sure, one, read):
        # 诊断保留实值。给人看的解释不参与值比较。
        value = row.get(field) if field in ("force", "each", "distinct", "rule") else {"text": row["text"], "read": read}
        note(f"requirement.{field}", item["name"], one, value, sure=sure)

    for item in want["requirements"]:
        near = [row for row in rows if about(item, row)]
        judged = {row["id"]: _rowwise(item, row, letters[item["name"]], got, want.get("words", ()), context) for row in near}
        good = [name for name, found in judged.items() if not any(sure for _, sure, *_ in found)]
        claimed |= set(good)
        mine[item["name"]] = [row for row in near if row["id"] in good] or near
        if good:
            for name in good:
                for field, sure, one, two in judged[name]:
                    report(item, next(row for row in near if row["id"] == name), field, sure, one, two)
        else:
            halves.append((item, near, judged))
    for item, near, judged in halves:
        near = [row for row in near if row["id"] not in claimed]
        if not near:
            note("requirement", item["name"], "有这一条", None, f"漏了或错绑了：{item['name']}（“{item['in']}”）")
            continue
        for row in near:
            claimed.add(row["id"])
            for field, sure, one, two in judged[row["id"]]:
                report(item, row, field, sure, one, two)
    for row in rows:
        if row["id"] not in claimed and any(row["quote"] in item for item in want.get("may", ())):  # may 是原文里有、列不列都行的。列了就不能改了意思。
            for text in readings(row["text"]):
                if row.get("force") not in (None, "must", "forbid", "prefer", "reference", "open", "differ") or amounts(text) != amounts(row["quote"]) or mood(text) != mood(row["quote"]):
                    note("requirement.may", row["quote"], row["quote"], [text, row.get("force")], f"“{row['quote']}”列成了别的意思：“{text}”")
                elif odd := "".join(letter for letter in text if letter not in set(want["text"]) | set("".join(want.get("words", ()))) | GLUE):
                    note("requirement.may", row["quote"], row["quote"], text, f"“{row['quote']}”多出“{odd}”这几个字，要人看一眼。写的是“{text}”", False)
            continue
        if row["id"] not in claimed:
            # 说的是同一件事的，挑最接近的那一条来指明它和哪条相反。
            odd, against = min(((_rowwise(item, row, letters[item["name"]], got, want.get("words", ()), context), item) for item in want["requirements"] if about(item, row)), key=lambda pair: len(pair[0]), default=([], None))
            note("requirement.extra", against["name"] if against else row["quote"], None, row["text"], f"多出一条：“{row['text']}”" + (f"，与“{against['name']}”相反：读出来是 {odd[0][3]}" if odd else ""))
        if row["quote"] not in want["text"]:
            note("requirement.quote", row["id"], "原话", row["quote"], f"引的不是原话：{row['id']}“{row['quote']}”")
    # 引的那几个字要真的说到这件事，也不能把别的句子一起引进来。
    for item in want["requirements"]:
        for row in mine[item["name"]]:
            if not supports(item, row["quote"], source["text"]):
                note("requirement.quote", item["name"], item["in"], row["quote"], f"{item['name']}：引的“{row['quote']}”没有说到这件事")
    for n, row in enumerate(rows):
        ask = source["asks"][n] if want["structured"] and n < len(source.get("asks") or ()) else None
        if row["id"] != (ask["id"] if ask else f"R{n + 1}"):
            note("requirement.id", row["quote"], ask["id"] if ask else f"R{n + 1}", row["id"], f"第 {n + 1} 条要求的编号不对：{row['id']}")
    text = "".join(row["text"] for row in rows)
    for word in want["absent"]:
        if word in text:
            note("requirement.absent", word, None, word, f"凭空多出“{word}”")

    loose = [item["quote"] for item in got["points"] if item["kind"] == "loose" and item["quote"] not in spare]
    if want["loose"] != loose:
        note("points.loose", "没有归入要求的原话", want["loose"], loose, f"没有归入要求的原话：应为 {want['loose']}，实际 {loose}")
    # 应当提示的写成“类别”或“类别:要点名的东西”，后一种要在提示里真的说到它。前面加 ? 的提不提示都行。
    asked = [each.partition(":")[::2] for each in want["points"] if each != "loose"]
    for kind, word in asked:
        if not kind.startswith("?") and not any(item["kind"] == kind and word in item["text"] for item in got["points"]):
            note(f"points.{kind}", word or kind, "提示", None, f"该提示没有提示：{kind}{f'，说的是{word}' if word else ''}")
    # 每一条提示都要有来由：引的是原话，正文说的就是它，类别和要点名的东西在预期里。
    texts = [want["text"], *(item["text"] for item in source.get("facts", ()))]
    for item in got["points"]:
        if item["kind"] != "loose" and not any(kind.lstrip("?") == item["kind"] and word in item["text"] for kind, word in asked):
            note(f"points.{item['kind']}", item["kind"], None, item["text"], f"不该提示却提示了：{item['kind']}，“{item['text']}”")
        elif item["kind"] in ("once", "force"):
            row = next((row for row in rows if f"要求 {row['id']}“{row['text']}”" in item["text"]), None)
            if not row or item["quote"] != row["quote"]:
                note("points.text", item["kind"], row and row["quote"], {"text": item["text"], "quote": item["quote"]}, f"提示说的和引的对不上：“{item['text']}”，引“{item['quote']}”")
        elif item["quote"] is not None and not (item["quote"] in want["text"] and item["quote"] in item["text"]) or item["quote"] is None and not any(part in item["text"] for text_ in texts for part in CLAUSE.split(text_) if len(part) > 3):
            note("points.text", item["kind"], None, {"text": item["text"], "quote": item["quote"]}, f"提示说的和引的对不上：“{item['text']}”，引“{item['quote']}”")
    for n, item in enumerate(got["points"]):
        if item in got["points"][:n]:
            note("points.repeat", item["kind"], None, item["text"], f"同一条提示写了两次：“{item['text']}”")
    for word in want.get("things", ()):  # 原话里说到的参考或限定的东西，应当成为一件东西，后面才分得清
        if not any(word in item["text"] for item in commission.get("things") or ()):
            note("things", word, "一件东西", None, f"原话说到的{word}没有成为一件东西，只留在要求的文字里")
    changes = [(item["what"], item["kind"]) for item in got.get("changes", [])]
    for part, kind in want["changes"]:
        if not (found := next((item for item in changes if part in item[0] and item[1] == kind), None)):
            note("changes", part, kind, None, f"没有认出变化：{part}（{kind}）")
        else:
            changes.remove(found)
    # 要求变没变只看原话：引的那几个字另一版没有，才算这一版加的或撤的。两版各列了哪几条是知道的，所以应有的变化逐条算得出来。
    if former:
        due_ = {(row["quote"], kind) for listed, text, kind in ((former["requirements"], want["text"], "removed"), (rows, former["commission"]["text"], "added")) for row in listed if row["quote"] not in text}
        told_ = [(item["what"].partition("“")[2].partition("”")[0], item["kind"]) for item in got["changes"] if item["what"].startswith("要求“")]
        for quote, kind in sorted(due_ - set(told_)):
            note("changes", f"要求“{quote}”", kind, None, f"没有认出变化：要求“{quote}”（{kind}）")
        every = [(item["what"], item["kind"]) for item in got["changes"]]
        changes = [item for item in changes if not item[0].startswith("要求“") or (item[0].partition("“")[2].partition("”")[0], item[1]) not in due_] + [item for n, item in enumerate(every) if item in every[:n]]
    for what, kind in changes:
        note("changes", what, None, kind, f"没有变的被算成变了：{what}（{kind}）")
    for item in got.get("changes", []) if former else ():
        if due_ := _changed(item, former, want, source):
            part = next((part for part, kind in want["changes"] if part in item["what"] and kind == item["kind"]), item["what"])
            note("changes", part, due_, [item.get("was"), item.get("now")], f"{item['what']} 的前后值不对：应为 {due_[0]} → {due_[1]}，实际 {item.get('was')} → {item.get('now')}")
    return wrong


def scope(item: dict, force: str | None) -> bool | None:
    """每份都要，还是整批里有就行。预期没有写的照读出的强度推：带交付数目和说几份之间的是整批，必须和不许是每份，其余不影响落到哪里，不核。"""
    if "each" in item:
        return item["each"]
    return False if force == "differ" or item.get("distinct") else True if force in ("must", "forbid") else None


def _rowwise(item: dict, row: dict, letters: set[str], got: dict, phrases=(), given=None) -> list[tuple[str, bool, object, object]]:
    """一条要求的说明和几栏字段合起来对不对。"""
    if item.get("verbatim"):  # 受控原返照引原话，异文另核，强度与作用范围仍逐字段比。
        found = [] if row.get("text") == item["in"] == row.get("quote") else [("content", False, item["in"], row)]
    else:
        found = assess(item, row, letters, phrases, given)
    forces = item["force"] if isinstance(item["force"], list) else [item["force"]]
    doubt = len(forces) > 1 and not row.get("force") and any(each["kind"] == "force" and f"要求 {row['id']}“" in each["text"] for each in got["points"])
    if row.get("force") not in forces and not doubt:  # 原文有合理歧义，程序没有硬定，列成了待澄清，这样是对的。
        found.append(("force", True, "或".join(forces), row.get("force")))
    if not got["structured"] and not doubt and (whole := scope(item, row.get("force"))) is not None and row.get("each") is not whole:
        found.append(("each", True, whole, row.get("each")))
    for name in ("distinct", "rule"):
        if not got["structured"] and item.get(name) != "?" and not same(row.get(name), item.get(name)):
            found.append((name, True, item.get(name), row.get(name)))
    return found


if __name__ == "__main__":
    if len(sys.argv) != 9:
        sys.exit(__doc__)
    want, got, commission, grant = (json.load(open(path, encoding="utf-8")) for path in sys.argv[1:5])
    result = check(want, got, {"commission": commission, "grant": grant, "material": {"name": sys.argv[6], "version": sys.argv[7], "text": open(sys.argv[5], encoding="utf-8").read()}, "run": sys.argv[8]})
    print("\n".join(f"{'' if item['sure'] else '说不准　'}{item['field']}　{item['say']}" for item in result) or "全部对上")
    sys.exit(1 if any(item["sure"] for item in result) else 2 if result else 0)
