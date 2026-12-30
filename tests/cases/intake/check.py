"""拿一份照委托原文手写的预期，核一份委托接收（intake.json）。只用标准库，不引用被测的程序。

用法：python3 check.py 预期.json intake.json
退出码：0 全部对上，1 有确定的错，2 没有确定的错、但有程序说不准的。

预期里每条要求写：
  in     在哪一句原话
  name   这一条叫什么，报错时用它指明对象
  on     说到哪些东西，都要有，竖线隔开的有一个就算。on 里的东西不能被排除在外
  not    不能扯上哪些东西，用来分清同一句里的另一条
  means  说的是什么关系，见 RELATIONS。写成几组的，满足其中一组就算，用来收合法的同义说法
  count  说到哪些数目，连方向和单位，如“最多 1 张”。没有写就是不该有数目，前面加 ? 的可有可无
  force  强度，原文有合理歧义的写成几种。说明的语气也要和强度相符
  each   每份都要，还是整批里有就行
  distinct、rule  这一条带的交付数目，写 ? 是带不带都行（数目和“要不同”可以列成一条，也可以拆成两条）
只核约定的这几种关系，不做通用推理。认不出关系、或多出原话没有的字，报“说不准”，不当成对，也不当成错。
"""

import json
import re
import sys

RELATIONS = {
    "是": "说到它而且没有否定", "不": "每次说到它都是否定的", "可": "允许它，没有禁止也没有强制", "须": "要求它，没有放松成可以",
    "才": "满足前面的条件才行", "只": "限定只有它", "当": "只在这种情况下", "除": "把它排除在外", "定": "由创作者决定"}
CLAUSE = re.compile(r"[，。；！？,;!?\n]+")
AGAIN = re.compile(r"（另一次列成：(.*)）$", re.S)
# 含“不”“别”“无”等字、却不是否定的说法。先盖住，再数否定词。
PLAIN = re.compile(r"(\w)[不没]\1|有没有|不同|不少于|不低于|不超过|不多于|不得超过|不能超过|不得少于|不能少于|不得多于|不能多于|差不多|不过|不仅|不论|不管|无论|不限|是否|别的|别人|区别|特别|分别|类别|级别|性别|无扣|非常")
LOOSE = re.compile(r"(可以|也可|可|也许)不|不一定|不必|不用|无需|无须|不需要|不需|不强求|不要求|不强制")
DENY = re.compile(r"不能|不得|不要|不可以|不可|不许|不准|不应|不该|不宜|不会|没有|除非|未经|未获|禁止|严禁|避免|杜绝|谢绝|拒绝|不|没|未|无|别|勿|禁|非")
AFTER = re.compile(r"^(不[上了得成到]|[^，。]{0,4}?(是|属于)?(不允许|不可以|不行|不许|不准|禁止|被禁止|不被允许)的?$)")
ALLOW = re.compile(r"可以|可|能|允许|准许|自行|自由|任选|随意|不限|由")
OBLIGE = re.compile(r"必须|务必|一定要|强制|必需|只能|只许|须")
SOFT = re.compile(r"最好|尽量|尽可能|优先|倾向|建议|希望|不强求|可有可无|可选|不必|不一定|随意")
# 这几种绕着说的句式，下面的规则理不清是在否定还是在限定。对不上的只报说不准，由人看，不判成错。
ROUND = re.compile(r"只要不|或者?不|别处|(别的|其他)地方|先经|须经|(光|单)[换改]")
WHEN = re.compile(r"时|如果|若|当|一旦|的话|情况|场合")
WHOLE, SOME = re.compile(r"每一?[套份个款]|各套|所有|全部|套套|一律"), re.compile(r"整批|总共|一共|合计|其中|部分|有的|某一?套")
ONLY = re.compile(r"(?<![不非])(?<!不是)(只|仅|唯一|限定)")
TURN = re.compile(r"可以|可|能|允许|必须|须|要|但|却|就|才|也|则|而")
CREATOR = r"(创作者|设计师|搭配师|专家|你们|你方|你)"
OTHERS = r"(委托人|用户|客户|甲方|买家|我们|我)"
AND = re.compile(r"\s*(和|与|或者?|及|以及|、)\s*")
SHORT = re.compile(r"不到|不足")  # 说的是少于，不是否定
DIGIT = {**{name: n for n, name in enumerate("零一二三四五六七八九")}, "两": 2, "十": 10}
N, UNIT = r"(\d+|[一二两三四五六七八九十]+)", r"(张|套|份|位|名|款|件|种|组|幅|次|个(?:人)?|人)"
SPAN = re.compile(rf"([一二两三四五六七八九])([二三四五六七八九十])\s*{UNIT}|{N}\s*(?:到|至|—|–|-|～|~)\s*{N}\s*{UNIT}")
AMOUNT = re.compile(rf"{N}\s*{UNIT}(以内|以下|以上|左右)?")
NOTNUMBER = re.compile(r"[一二两三四五六七八九]套之间|另一|每一|同一|这一|那一|任一|某一|唯一|统一|一律|一致|一样|一定|一直|一起|一些|之一|一共|一并|第[一二三四五六七八九十]+")
BOUNDS = (("最多", r"最多|至多|不超过|不多于|不得超过|不能超过|不得多于|不能多于|上限"), ("至少", r"至少|不少于|最少|起码|不低于|不得少于|不能少于|下限"), ("恰好", r"恰好|正好|刚好|整整|只能?|仅"), ("大约", r"大约|大概|左右|约"), ("超过", r"超过|多于"), ("少于", r"少于|不到|不足"))
# 说明里常见、又不带新内容的字，包括上面几种关系的用字和数目（数目另外核）。这些以外、那句原话里也没有的字，要人看一眼。
GLUE = set("0123456789唯更改变任何允许准至少多最足超过尽量优先几上下面后前非其他以者自由意随供参考必需务一定恰好约大小于低高此律起码希望这那了候")
GLUE |= set("的地得是都由要须需应必每套个份各共一二两三四五六七八九十只仅可以能够不没有未经无别勿禁止之间在和与或及并且则就才也还再为作做成给让被把将从到对于其中内外时如果若当适合进行使用提供设计展示出现使算作当成委托人创作者决定自行选择方案搭配摆法另区差异明显件张位名款种组（）()“”「」、：:；;，,。.！!？? ")


def readings(text: str) -> list[str]:
    """一条说明里的几种说法。两次列举说法不同的，程序把另一种写在括号里，两种都要各自成立。"""
    match = AGAIN.search(text)
    return [text[:match.start()], match[1]] if match else [text]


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
            if LOOSE.search(ahead):
                state = "free"
            elif last and last[1] == start and last[0] == "no" and not DENY.search(ahead) and not TURN.search(ahead):
                state = "no"  # “不能使用木桌摆放陶瓶”里，否定管到后面那个动作。
            else:
                state = "no" if (len(DENY.findall(ahead)) + bool(AFTER.match(clause[match.end():]))) % 2 else "yes"
            last = state, match.end()
            found.append((state, clause[start:match.start()], clause))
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


def _related(rule: str, text: str, others, on=()) -> str | None:
    """一项关系成不成立。成立为空。认不出来的以 ? 开头，说反了的直接写明。"""
    kind, word = rule[0], rule[2:]
    if kind == "定":
        if re.search(rf"(由|归|让|交给)\s*{OTHERS}[^，。；]*(决定|定|选|安排)", text) or re.search(rf"不(能|得|可以|许|要)?(由|归|让|交给)?\s*{CREATOR}[^，。；]*(决定|定|选|安排)", text):
            return "决定权给了别人"
        if OBLIGE.search(text):
            return "留给创作者定的写成了必须"
        heads = [match.end() for word in on for match in re.finditer(word, text)]
        if heads and (tail := re.search(rf"{CREATOR}|自行|自由|自主|可以|随意|不限|任选", text[max(heads):])) and DENY.search(_cover(text[max(heads):max(heads) + tail.start()], PLAIN)):
            return "?中间另有否定，看不出留给创作者定的是不是它"
        return None if re.search(rf"{CREATOR}[^，。；]*(决定|定|选|安排)|(自行|自由|自主)(决定|选择|定|安排|搭配)|可以|随意|不限|任选", text) else "?没有写明由谁决定"
    spots = [item for item in stance(text, word, others)]
    if not spots:
        return f"?没有说到“{word}”"
    states = {state for state, _, _ in spots}
    if kind == "除":
        return None if excepted(text, word) else f"没有把“{word}”排除在外"
    if kind == "当":
        if excepted(text, word) or states != {"yes"}:
            return f"“{word}”这个条件说反了"
        return None if WHEN.search(text) or re.search(word, "不够不足不到少于") else f"?没有写明“{word}”是条件"
    if kind == "不":
        if states == {"no"}:
            part = any(re.search(r"[不没别][^，。；]{0,2}(只|仅|单|光|全)", ahead) for _, ahead, _ in spots)
            return f"?不许的是“只”这样，还是一律不许“{word}”，看不出" if part else "?“能……就”是看情况，不是一律不许" if re.search(r"能[^，。；]*就", text) else None
        return f"“{word}”应当是否定的，写成了{'不强求' if 'free' in states else '肯定的'}{'，前后还自相矛盾' if len(states) > 1 else ''}"
    if kind == "可":
        if "no" in states or "yes" not in states:
            return f"“{word}”应当是允许的，写成了不许或不必"
        clauses = [clause for _, _, clause in spots]
        if any(OBLIGE.search(clause) for clause in clauses):
            return f"“{word}”应当是允许的，写成了必须"
        return None if any(ALLOW.search(clause) for clause in clauses) else f"?“{word}”是不是允许没有写明"
    if states != {"yes"}:
        return f"“{word}”应当成立，写成了{'不强求' if 'free' in states else '否定的'}"
    if kind == "只":
        if any(ONLY.search(clause) for _, _, clause in spots):
            return None
        return f"{'' if re.search('不是?[只仅]|可以?|也|还|都|或|和|之一|其中|一定|最好', text) else '?'}“{word}”没有写明只能这样"
    if kind == "才":
        return None if all(re.search(r"才", ahead) for _, ahead, _ in spots) else f"“{word}”没有写明满足条件才行"
    if kind == "须":
        return f"“{word}”应当是要求，写成了可以或最好" if any(SOFT.search(clause) or re.search(r"(可以|可|允许)[^，。；]{0,4}$", ahead) for _, ahead, clause in spots) else None
    if kind == "是" and any(re.search(r"才", ahead) for _, ahead, _ in spots):
        return f"?“{word}”前面多了“才”，像是另加了条件"
    return None


TONES = {
    "must": lambda text: "必须的写成了最好或随意" if SOFT.search(text) else None,
    "forbid": lambda text: "不许的写成了最好或随意" if SOFT.search(text) else None,
    "prefer": lambda text: "偏好写成了必须" if OBLIGE.search(text) else None if SOFT.search(text) or re.search(r"偏好|更|宜", text) else "?偏好的语气没有写出来",
    "reference": lambda text: "只作参考的写成了必须" if re.search(r"必须|务必|一定要|强制|照搬|照用", text) else None if "参考" in text else "?没有写明只作参考"}


def assess(item: dict, row: dict, known: set[str]) -> list[tuple[str, bool, str, str]]:
    """一条要求说得对不对。返回（哪一栏，是不是确定的错，应为，实际）。"""
    wrong, groups = [], item.get("means", [])
    groups = groups if groups and isinstance(groups[0], list) else [groups]
    for text in readings(row["text"]):
        tried = []
        for rules in groups:
            words = [rule[2:] for rule in rules if rule[0] != "定"]
            tried.append([(rule, said) for rule in rules if (said := _related(rule, text, [word for word in words if word != rule[2:]], item.get("on", ())))])
        # 先看说到的东西对得上的那一组，再比哪一组不符的少。没说到的不能盖过说反了的。
        best = min(tried, key=lambda found: (any(said.startswith("?没有说到") for _, said in found), sum(not said.startswith("?") for _, said in found), len(found)))
        clear = not ROUND.search(text) and ("除" in {rule[0] for rules in groups for rule in rules} or not re.search(r"除(?!非)", text))
        wrong += [("relation", clear and not said.startswith("?"), f"{RELATIONS[rule[0]]}{'：' + rule[2:] if rule[2:] else ''}", f"{said.lstrip('?')}。写的是“{text}”") for rule, said in best]
        allowed = {name for rules in groups for rule in rules if rule[0] in ("除", "不") for name in (rule[2:],)}
        wrong += [("relation", clear, f"包括{word}", f"把它排除在外了。写的是“{text}”") for word in item.get("on", ()) if word not in allowed and "除" not in {rule[0] for rules in groups for rule in rules} and excepted(text, word)]
        said, free = amounts(text), [each.lstrip("?").strip() for each in item.get("count", ()) if each.startswith("?")]
        due = [each for each in item.get("count", ()) if not each.startswith("?")]
        left = list(said)
        for each in due:
            hit = next((one for one in left if one in each.split("|")), None)
            left = [one for one in left if one != hit]
            if hit is None:
                wrong.append(("count", clear, each, f"{'、'.join(said) or '没有写数目'}。写的是“{text}”"))
        if odd := [one for one in left if not any(one in each.split("|") for each in free)]:
            if all(name != "count" for name, *_ in wrong):
                wrong.append(("count", clear, "、".join(due) or "没有数目", f"多出 {'、'.join(odd)}。写的是“{text}”"))
        if "each" in item and (other := (SOME if item["each"] else WHOLE).search(text)):
            wrong.append(("scope", True, "每份都要" if item["each"] else "整批里有就行", f"写成了“{other.group()}”。写的是“{text}”"))
        tone = TONES.get(row.get("force"))
        if tone and (told := tone(text)):
            wrong.append(("tone", not told.startswith("?"), f"语气和强度 {row.get('force')} 相符", f"{told.lstrip('?')}。写的是“{text}”"))
        if strange := "".join(letter for letter in re.sub("除非|是否", "", text) if letter not in known):
            wrong.append(("content", False, "只写原话和事实里有的", f"多出“{strange}”这几个字，要人看一眼。写的是“{text}”"))
    return wrong


def _about(item: dict, row: dict) -> bool:
    """这条说明说的是不是这件事。只看说到的东西，不看说得对不对。"""
    near = row["quote"] in item["in"] or item["in"] in row["quote"]
    return near and all(all(re.search(word, text) for word in item.get("on", ())) and not any(re.search(word, text) for word in item.get("not", ())) for text in readings(row["text"]))


def check(want: dict, got: dict) -> list[dict]:
    """逐处对照。返回发现的不符，每处写明哪一栏（field）、哪个对象（object）、应为什么、实际什么。sure 为假是程序说不准，不是错。"""
    wrong: list[dict] = []

    def note(field: str, name: str, one, two, say: str, sure: bool = True) -> None:
        wrong.append({"field": field, "object": name, "want": one, "got": two, "sure": sure, "say": say})

    commission, rows = got["commission"], got["requirements"]
    said = got["separate"]["apart"] if got["separate"] else commission.get("separate")
    spare = want.get("background", [])  # 背景句，引不引都行
    facts: dict[str, list[str]] = {}
    for item in commission["facts"]:
        facts.setdefault(item["id"], []).append(item["text"])
    goal = got["goal"] or {}
    aim = want["goal"] or {}
    given = {**want["facts"], **want.get("prefilled", {})}
    for field, name, one, two in (
            ("commission.text", "委托原文", want["text"], commission["text"]), ("commission.version", "委托版本", want["version"], commission["version"]), ("structured", "要求是不是用户写成字段的", want["structured"], got["structured"]),
            ("goal.count", "要几套", aim.get("count"), goal.get("count")), ("goal.rule", "这个数怎么算", aim.get("rule"), goal.get("rule")), ("separate", "能不能分开交", want["separate"], said),
            *(("facts", f"事实 {key}", given.get(key), facts.get(key)) for key in dict.fromkeys((*given, *facts)))):
        if one != two:
            note(field, name, one, two, f"{name}：应为 {one}，实际 {two}")

    # 每条要求先找说的是同一件事的，再核说得对不对。一条说明只要对上一条预期就算有着落。
    # 一条说明只该用它自己那句原话里的字，加上约定的同义说法。别的句子和事实里的字混进来，也要人看一眼。
    letters = {item["name"]: set("".join([item["in"], *want.get("words", ()), *item.get("on", ()), *(rule[2:] for rules in (item.get("means") or []) for rule in ([rules] if isinstance(rules, str) else rules))])) | GLUE for item in want["requirements"]}
    claimed, halves = set(), []
    for item in want["requirements"]:
        near = [row for row in rows if _about(item, row)]
        judged = {row["id"]: _rowwise(item, row, letters[item["name"]], got) for row in near}
        good = [name for name, found in judged.items() if not any(sure for _, sure, *_ in found)]
        claimed |= set(good)
        if good:
            for name in good:
                for field, sure, one, two in judged[name]:
                    note(f"requirement.{field}", item["name"], one, two, f"{item['name']}：{two}", sure)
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
                note(f"requirement.{field}", item["name"], one, two, f"{item['name']}：应为 {one}，{two}", sure)
    for row in rows:
        if row["id"] not in claimed and not any(row["quote"] in item for item in want.get("may", ())):  # may 是原文里有、列不列都行的
            # 说的是同一件事的，挑最接近的那一条来指明它和哪条相反。
            odd, against = min(((_rowwise(item, row, letters[item["name"]], got), item) for item in want["requirements"] if _about(item, row)), key=lambda pair: len(pair[0]), default=([], None))
            note("requirement.extra", against["name"] if against else row["quote"], None, row["text"], f"多出一条：“{row['text']}”" + (f"，与“{against['name']}”相反：{odd[0][3]}" if odd else ""))
        if row["quote"] not in want["text"]:
            note("requirement.quote", row["id"], "原话", row["quote"], f"引的不是原话：{row['id']}“{row['quote']}”")
    text = "".join(row["text"] for row in rows)
    for word in want["absent"]:
        if word in text:
            note("requirement.absent", word, None, word, f"凭空多出“{word}”")

    loose = [item["quote"] for item in got["points"] if item["kind"] == "loose" and item["quote"] not in spare]
    kinds = sorted({item["kind"] for item in got["points"]})
    if want["loose"] != loose:
        note("points.loose", "没有归入要求的原话", want["loose"], loose, f"没有归入要求的原话：应为 {want['loose']}，实际 {loose}")
    # 应当提示的写成“类别”或“类别:要点名的东西”，后一种要在提示里真的说到它。前面加 ? 的提不提示都行。
    asked = [each.partition(":")[::2] for each in want["points"] if each != "loose"]
    for kind, word in asked:
        if not kind.startswith("?") and not any(item["kind"] == kind and word in item["text"] for item in got["points"]):
            note(f"points.{kind}", word or kind, "提示", None, f"该提示没有提示：{kind}{f'，说的是{word}' if word else ''}")
    for kind in kinds:
        if kind != "loose" and kind not in {each.lstrip("?") for each, _ in asked}:
            note(f"points.{kind}", kind, None, "提示", f"不该提示却提示了：{kind}")
    for word in want.get("things", ()):  # 原话里说到的参考或限定的东西，应当成为一件东西，后面才分得清
        if not any(word in item["text"] for item in commission.get("things") or ()):
            note("things", word, "一件东西", None, f"原话说到的{word}没有成为一件东西，只留在要求的文字里")
    by = {item["field"]: item["by"] for item in got["origins"]}
    for name in want["untold"]:
        if by.get(name) != "none" or commission.get(name) is not None:
            note("origins", name, "none", by.get(name), f"委托没有说 {name}，却记成有")
    changes = [(item["what"], item["kind"]) for item in got.get("changes", [])]
    for part, kind in want["changes"]:
        if not (found := next((item for item in changes if part in item[0] and item[1] == kind), None)):
            note("changes", part, kind, None, f"没有认出变化：{part}（{kind}）")
        else:
            changes.remove(found)
    if "was" in want:
        # 换了问法各引各的，算不出每一处。只要求真改的都认出来，两版都有的原句不能算成变了。
        changes = [item for item in changes if "“" not in item[0] or (quote := item[0].partition("“")[2].partition("”")[0]) in want["text"] and quote in want["was"]]
    for what, kind in changes:
        note("changes", what, None, kind, f"没有变的被算成变了：{what}（{kind}）")
    return wrong


def _rowwise(item: dict, row: dict, letters: set[str], got: dict) -> list[tuple[str, bool, str, str]]:
    """一条要求的说明和几栏字段合起来对不对。"""
    found, forces = assess(item, row, letters), item["force"] if isinstance(item["force"], list) else [item["force"]]
    doubt = len(forces) > 1 and not row.get("force") and any(each["kind"] == "force" and f"要求 {row['id']}“" in each["text"] for each in got["points"])
    if row.get("force") not in forces and not doubt:  # 原文有合理歧义，程序没有硬定，列成了待澄清，这样是对的。
        found.append(("force", True, "或".join(forces), f"强度写成 {row.get('force')}"))
    if not got["structured"] and "each" in item and not doubt and row.get("each") != item["each"]:
        found.append(("each", True, "每份都要" if item["each"] else "整批里有就行", f"范围写成 {row.get('each')}"))
    for name in ("distinct", "rule"):
        if not got["structured"] and item.get(name) != "?" and row.get(name) != item.get(name):
            found.append((name, True, str(item.get(name)), f"交付数目的 {name} 写成 {row.get(name)}"))
    return found


if __name__ == "__main__":
    result = check(*(json.load(open(path, encoding="utf-8")) for path in sys.argv[1:3]))
    print("\n".join(f"{'' if item['sure'] else '说不准　'}{item['field']}　{item['say']}" for item in result) or "全部对上")
    sys.exit(1 if any(item["sure"] for item in result) else 2 if result else 0)
