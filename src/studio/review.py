"""响应与决定：把 Harness 的进展换算成搜索事件，把 CIE 的结论和原件整理成使用者看的结果。"""

from __future__ import annotations

from dataclasses import dataclass, replace

import cie
from contracts.codec import digest, dump, parse
from contracts.review import ABSENT, UNKNOWN, AdvanceResult, CandidateVersion, DeliveryList, Event, Preview, Progress, SearchStart
from contracts.search import LOCK
from studio import apart
from studio.express import NOTE

# Harness 的请求状态 → 搜索看到的进展。
STATES = {
    "reserved": "unsent", "not_accepted": "unsent", "sent": "unclear", "unknown": "unclear", "unresolved": "unclear",
    "partial": "incomplete", "failed": "failed", "received": "returned", "cancelled": "stopped", "abandoned": "abandoned",
}


def joined(*texts: str | None) -> str | None:
    """几处写下的问题合成一句，重复的只留一次。"""
    parts = (part.strip() for text in texts if text for part in text.strip().rstrip("。").split("；"))
    return "；".join(dict.fromkeys(part for part in parts if part)) or None


class Places:
    """图位：每一版方案的每个视图现在是什么情况。补图、重出、看图提问、缺口、CEA 和选定都只从这里取。

    用哪张图、来自哪一版、能否打开，由 Harness 给出。还有哪些问题没有复验、再出要接续哪一笔，在这里算。
    问题记在“哪一版看哪张图”上（looks），图以出它的请求为准，同案别的图换了不受影响。
    这一版没有看过的图，沿用上一版对它的结论。都没有看过，就是出图时要求改正的问题（asked）。
    对照图不占图位，能不能用也由 Harness 一并给出（contrasts），打不开的不在其中。
    接续带来的图（brought）从带来时的结论起头，不再追到父运行里的上一版。
    别的运行为同一张图出的（rows 里写明 run_id），这里还没有看过之前，沿用那边看过的结论（elsewhere），原来的问题因此一起带来。
    """

    def __init__(self, previews, positions, revisions: dict, candidates, looks: dict, asked, contrasts=None, brought=(), run_id=None, elsewhere=None):
        self.contrasts = contrasts or {}
        self.now = {(item["candidate"], item["view"]): item for item in previews}
        self.rows = {place["position"]: place["requests"] for place in positions if place["use"] == "preview"}
        self.kept = {(name, view): image["request_id"] for name, item in revisions.items() for view, image in item["previews"].items()}
        self.follow = {place["position"]: place["follow"] for place in positions if place["use"] == "preview"}
        given = [image for item in brought for image in item["previews"]]
        self.given = {(image["candidate"], image["request_id"]): image["issue"] for image in given}
        self.kept |= {
            (image["candidate"], image["view"]): image["request_id"] for image in given
            if image["request_id"] not in {row["request_id"] for row in self.rows.get(f"{image['candidate']}/{image['view']}", ())}}
        fixed = {item["candidate"] for item in brought}
        self.parents = {item.id: item.parent for item in candidates if item.id not in fixed}
        self.asked, self.abroad = asked, {
            f"{position.partition('/')[0]}/{row['request_id']}" for position, rows in self.rows.items() for row in rows if row["run_id"] != run_id}
        # 几次运行都看过的，有问题的优先，其次取最近的。
        found = elsewhere(self.abroad - set(looks)) if self.abroad and elsewhere else {}
        self.looks = {**{key: next((look for look in reversed(seen) if look["flaw"]), seen[-1]) for key, seen in found.items()}, **looks}

    def pictures(self) -> tuple[Preview, ...]:
        return tuple(
            parse(Preview, {**item, "issue": self._before(name, item["request_id"]), "flaw": self.unsettled(name, item["request_id"])})
            for (name, _), item in self.now.items())

    def usable(self) -> list[Preview]:
        return [item for item in self.pictures() if not item.lost]

    def _before(self, name: str, request_id: str) -> str | None:
        """这一版看这张图之前就要复验的问题。"""
        if (name, request_id) in self.given:
            return self.given[name, request_id]
        if (key := f"{name}/{request_id}") in self.abroad and key in self.looks:
            return self.looks[key]["issue"]
        parent = self.parents.get(name)
        return self.unsettled(parent, request_id) if parent else self.asked(request_id)

    def unsettled(self, name: str, request_id: str) -> str | None:
        """这一版在这张图上还没有复验的问题。看过之后上一版又记下新问题的，要再看一次。"""
        before, look = self._before(name, request_id), self.looks.get(f"{name}/{request_id}")
        return look["flaw"] if look and look["issue"] == before else joined(before, look and look["flaw"])

    def learn(self, features) -> bool:
        """记下这次看图的结论，有变化返回真。"""
        asked = {(item.candidate, item.view): item for item in self.pictures()}
        found = {
            f"{item.candidate}/{asked[item.candidate, seen.view].request_id}": {"issue": asked[item.candidate, seen.view].issue, "flaw": seen.flaw}
            for item in features for seen in item.evidence}
        changed = any(self.looks.get(key) != look for key, look in found.items())
        self.looks = {**self.looks, **found}
        return changed

    def chain(self, name: str, view: str) -> list[str]:
        """这个图位先后用过的请求，从沿用的那一笔开始。再出这一张须接续最后一笔。"""
        kept = [self.kept[name, view]] if (name, view) in self.kept else []
        return kept + [row["request_id"] for row in self.rows.get(f"{name}/{view}", ())]

    def sharing(self, owner: str, request_id: str) -> list[str]:
        """除了 owner，还有哪几版正在用这一笔出的图。"""
        return sorted(name for (name, _), item in self.now.items() if item["request_id"] == request_id and name != owner)

    def _made(self) -> dict[str, tuple[str, dict]]:
        """得到了图的各笔 → 图位和那一笔。"""
        return {row["request_id"]: (position, row) for position, rows in self.rows.items() for row in rows
                if row["visibility"] != "mismatch" and (row["result"] or {}).get("complete")}

    def last(self, name: str, view: str, request_id: str) -> tuple[str, dict] | None:
        """接续这一笔时，它自己或它之前最近得到的一张图：出在哪个图位、是哪一笔。都没有得到过就为空。"""
        made, chain = self._made(), self.chain(name, view)
        return next((made[known] for known in reversed(chain[:chain.index(request_id) + 1]) if known in made), None)

    def wanted(self, name: str, view: str, request_id: str, issue: str | None) -> str | None:
        """接续这一笔重出时要改正的全部问题。这一笔没有得到图的，它和它之前那张图的问题都还在。"""
        made = self._made()
        found, chain, now = [issue], self.chain(name, view), self.now.get((name, view), {}).get("request_id")
        past = chain[:chain.index(request_id) + 1]
        for known in reversed(past):
            found.insert(0, self.unsettled(name, known))
            # 别的运行后来重出的那张，这里没有看过，要一直追到这里正用着的那张。
            if known in made and (now not in past or known == now):
                break
        return joined(*found)


def taken(requests) -> bool:
    """有没有真的交出去过：执行端收下过，或说不清收没收下。能证明从未收下的不算，试过几次都一样。做没做过，各处都只问这里。"""
    return any(row["taken"] is not False for row in requests)


def progress(plan, pool: dict, barred) -> list[Progress]:
    """计划中每个输出位置的进展。barred(任务, 位置) 说明还没有请求的位置现在为什么不能派发。"""
    found = {place["position"]: place for place in pool["positions"]}
    tasks, revised = {task.id: task for task in plan.tasks}, {item["id"] for item in pool["candidates"] if item.get("parent")}
    result, declined = [], {item["position"]: item for item in pool.get("declined", ())}
    for row in plan.carried:
        item, mine = pool["carried"][row.position], tuple(pool["placed"][row.position])
        result.append(Progress(
            row.position, row.task_id, "returned", sent=True, visible=item["visible"], candidates=mine, request_id=item["request_id"],
            note=f"由运行 {item['run']} 带来", revised=tuple(name for name in mine if name in revised)))
    for row in plan.rows:
        for number in range(1, tasks[row.task_id].outputs + 1):
            position = f"{row.batch}/{row.opportunity}/s{number}"
            place = found.get(position)
            if not place:
                reason = barred(tasks[row.task_id], f"s{number}")
                result.append(Progress(position, row.task_id, "unsent", note=reason, barred=reason))
                continue
            last, mine = place["requests"][-1], tuple(pool["placed"][position])
            # 方案沿用前一笔时，看的是那一笔有没有核实送达。
            source = next((r for r in place["requests"] if place["items"] and r["request_id"] == place["items"][0]["request_id"]), last)
            state = STATES[last["state"]]
            if last["visibility"] == "mismatch" and state in ("returned", "incomplete"):
                state = "misdelivered"
            result.append(Progress(
                position, row.task_id, state, sent=taken(place["requests"]),
                visible=source["visibility"] == "confirmed", candidates=mine, request_id=last["request_id"],
                note="。".join(filter(None, [last["note"], place["next"]])) or None, barred=place["barred"],
                revised=tuple(name for name in mine if name in revised), declined=declined[position]["why"] if position in declined and state == "returned" else None,
            ))
    return result


def binding(spec, matrix, item: CandidateVersion, task, seen):
    """这一版现在要守的固定项：所属任务的，加上现在有效、它又要守的锁定。派发时带着、后来解除的锁定不再算。"""
    held = [cie.holding(matrix, lock) for lock in seen.locks if not lock.recheck and lock.id in seen.held.get(item.id, ())]
    own = spec.bound([key for key in task.constraints if not key.startswith(LOCK)])
    return replace(own, fixed=(*own.fixed, *held))


def follow(plan, matrix, places, features, verdicts, gaps=(), doubts=()) -> AdvanceResult:
    """从计划开始逐个收下事件，得到当前搜索状态和建议。"""
    return cie.advance(None, [
        Event(start=SearchStart(plan, matrix)), *(Event(progress=item) for item in places), *(Event(feature=item) for item in features),
        *(Event(verdict=item) for item in verdicts), *(Event(gap=item) for item in gaps), *(Event(doubt=item) for item in doubts)])


def unsaid(item: CandidateVersion, positions) -> str | None:
    """条件栏空着的，判断之前先说明：空着只说明这一栏没有列，不等于确认没有条件。

    说明栏另有文字的提一句，原文不转，备注不当成要求。主责改出的那一版是他定的，不再提。
    """
    if item.conditions or item.parent:
        return None
    notes = [found["item"].get(NOTE) for place in positions for found in place["items"] if (found["request_id"], found["index"]) == (item.request_id, item.index)]
    noted = any(str(note).strip().rstrip("。") not in ("", "无") for note in notes if note)
    return ("条件栏是空的，作者没有列出成立条件" + ("，原返的说明栏另有文字，没有进方案" if noted else "")
            + "。方案要靠没有写明的条件才成立的，在依据里写明是哪一条，并按现有依据判。确实没有别的条件的，照常判")


# 方案不多于这个数才逐对写出同异，更多的按作用归类，一样查得出任意两份同在哪、异在哪。
MOST_PAIRED = 64


def compared(features) -> dict:
    """清单里各份方案之间的同异。份数多时逐对写会随份数的平方增长，改为每项关系下各类作用有哪几份。"""
    if len(features) <= MOST_PAIRED:
        return {"comparisons": dump(cie.compare(features).assessments)}
    found: dict[str, dict] = {}
    for item in features:
        for relation, trait in item.traits.items():
            found.setdefault(relation, {}).setdefault((trait.effect, trait.level), []).append(item.candidate)
    return {"comparisons": [], "kinds": {
        relation: [{"effect": effect, "level": level, "candidates": sorted(names)} for (effect, level), names in sorted(mine.items())]
        for relation, mine in sorted(found.items())}}


def candidate_view(item: CandidateVersion, places, tasks, features, verdicts, check: str | None = None) -> dict:
    """一个候选的方案、来源、实际作用和评价。check 是看它之前要知道的事。"""
    feature, verdict = features.get(item.id), verdicts.get(item.id)
    return {
        **{name: value for name, value in dump(item).items() if name != "task_ref"}, "task": tasks[item.task_id].text,
        "positions": [place.position for place in places if item.id in place.candidates],
        "observed": feature and {
            "response": feature.response, "effects": {key: dump(trait) for key, trait in feature.traits.items()},
            "basis": feature.basis, "by": feature.by, "stand_in": feature.stand_in,
            **({"viewing": feature.viewing} if feature.viewing else {}), **({"model": feature.model} if feature.model else {}),
            **({"discovery": dump(feature.discovery)} if feature.discovery else {}),
        },
        "verdict": verdict and {key: value for key, value in dump(verdict).items() if key not in ("candidate", "premise")},
        **({"check": [check]} if check else {}),
    }


def waiting(matrix, gaps, doubts=()) -> dict[str, list[str]]:
    """候选 → 还缺哪些图、哪些图有问题、哪项锁定待复核。"""
    labels, found = {view.id: view.label or view.id for view in matrix.views}, {}
    for gap in gaps:
        lines = found.setdefault(gap.candidate, [])
        if gap.lost or not gap.flaw:
            lines.append(f"待补图：{labels[gap.view]}图的原件打不开" if gap.lost else f"待补图：缺{labels[gap.view]}图")
        if gap.flaw:
            lines.append(f"待复验：{labels[gap.view]}图有问题，{gap.flaw}")
    for item in doubts:
        found.setdefault(item.candidate, []).append(f"待复核：{item.reason}")
    return found


def arrange(delivery: DeliveryList, views: dict[str, dict], lacking: dict[str, list[str]]) -> dict:
    """清单、各方向归属，以及每个未展示候选的原因。每个候选恰好出现在 list 或 not_listed 之一。lacking 是还在等图的候选。"""
    shown = {entry.candidate for entry in delivery.entries}
    why: dict[str, list[str]] = {name: list(lines) for name, lines in lacking.items()}
    for direction in delivery.directions:
        for item in direction.held:
            why.setdefault(item.candidate, []).append(f"{direction.direction}：{item.reason}")
    for item in delivery.unplaced:
        why.setdefault(item.candidate, []).append(item.reason)
    return {
        "policy": dump(delivery.policy),
        "list": [{**views[entry.candidate], "placements": dump(entry.placements)} for entry in delivery.entries],
        "not_listed": [{**views[name], "reasons": why[name]} for name in sorted(set(views) - shown)],
        "directions": dump(delivery.directions),
    }


def notices(features, judgments, places, pictures=(), gaps=()) -> list[str]:
    """使用者必须知道的限制：证据只有文字、判断含替代数据或出自模型、还有没收齐的位置和图。"""
    lines = []
    if any(trait.level == "claimed" and trait.text for item in features for trait in item.traits.values()):
        lines.append(("有的作用" if pictures else "凭画面才能确证的作用") + "目前只有文字主张，没有看图核实")
    stand_in = sum(item.stand_in for item in judgments)
    if stand_in:
        lines.append(f"{len(judgments)} 条判断中有 {stand_in} 条是替代数据，不代表专业质量")
    model = sum(bool(getattr(item, "model", None)) for item in judgments)
    if model:
        lines.append(f"{len(judgments)} 条判断中有 {model} 条是模型判断，未经校准，不代表专业质量")
        if pictures:
            lines.append("商品细节以你本人对照商品原图为准，模型判相符的也可能看漏")
    unseen = sum(item.visibility != "confirmed" for item in pictures)
    if unseen:
        lines.append(f"有 {unseen} 张图不能证明出图前收到了全部文字和商品原图")
    if gaps:
        lines.append(f"还缺 {len(gaps)} 张合格的图，涉及的方案先列为待核。怎样补，执行命令 deliver，看输出里的 actions")
    missing = sum(place.state != "returned" for place in places)
    if missing:
        lines.append(f"还有 {missing} 个位置没有收齐。怎样接着做，执行命令 deliver，看输出里的 actions")
    return lines


def owed(account: dict) -> list[str]:
    """约定需要、或这次答应补而还交不出的，写进清单的说明。约定里已经写了的不重复。"""
    due = {(item["relation"], item["effect"]): item for item in account.get("due", []) if item.get("owed", item["short"])}
    more = [item for item in account.get("promised", []) if item.get("owed", item["short"]) and (item["relation"], item["effect"]) not in due]
    group = account.get("group", {"apart": True})
    doubt = [] if group["apart"] else [
        f"约定的各类作用由 {'、'.join(group['candidates'])} 来抵。交出的这几份之间是不是实质不同，还没有核实：{'，'.join(' 与 '.join(pair) for pair in group['unclear'])}。"
        "约定的“至少几个实质不同”数的是全部合格方案，不替这几份作证"]
    return [
        *doubt, *(f"{' 与 '.join(item['pair'])} 不能同时采用：{item['why']}" for item in account.get("clash", ())),
        *(f"{word}要 {item['count']} 个“{item['text']}”，现在合格{'且实质不同' if 'same' in item else ''}的有 {len(item['have'])} 个{_there(item)}，还缺 {item.get('owed', item['short'])} 个"
          for word, items in (("约定", due.values()), ("这次接续答应", more)) for item in items),
        *(f"约定要{item['what']}，{item['why']}" for item in account.get("lacking", ()) if item.get("kind") == "distinct" or "count" in item and "short" not in item)]


def unlisted_proof(account: dict, listed) -> list[str]:
    """结论照全部合格方案算，清单只列一部分。作证的那几份有不在清单里的，要点明，不然照清单看不出凭什么。"""
    proofs = [(f"{item['what']}，由 {' 与 '.join(item['pair'])} 证明", item["pair"]) for item in account.get("compared", ())]
    return [f"{told}。其中 {'、'.join(gone)} 不在这份清单里，没有列的原因见各方向，方案和图都还在"
            for told, names in proofs if (gone := [name for name in names if name not in listed])]


def reassigned(item: dict) -> str:
    """换过任务的机会，写进清单的说明。"""
    line = f"机会 {item['opportunity'].rpartition('/')[2].lstrip('o')} 按反馈换过任务，改为“{item['text']}”"
    if item["stand_in"]:
        line += "。换的依据里有替代数据，不是用户的决定"
    if item["stale"]:
        line += "。依据后来变了，" + ("已经派发的结果照常保留" if item["sent"] else "下次 resume 会换回原来的任务")
    return line


NOTHING_AGREED, UNKNOWN_AGREED, UNMADE, REFUSED = "没有约定", "未知", "还没有完整方案", "创作者答复这一项做不成立"


def _either(state, key: tuple[str, str], first) -> str:
    """补别的哪一类也行：那一类本身不缺，但补了它，已有的方案就能改抵这一项。有锁定挡着的不推荐。"""
    others = [want for want in cie.fillable(state)
              if (want.relation, want.effect) != key and not cie.owing(state, (want,))[0].short and not first(want.relation, want.effect)]
    return f"，或改补{'、'.join(f' --fill {want.relation}={want.effect}' for want in others)}（补了它，已有的方案就能抵这一项）" if others else ""


def _ready(matrix, state) -> dict[str, str | None]:
    """任务 → 它的方案现在为什么还不能算有了，能算就为空。必保任务只看自己这几份，别的任务做没做完不相干。

    每个位置都要收到，必要的图都在、都看过、没有问题，也没有待复核的。改过几版的，有一版已判合格就够。没有要求判合格：必保管的是必须做出来，必须交得出的另写约定作用。
    """
    blocked, good, found = waiting(matrix, state.gaps.values(), state.doubts.values()), {name for name, item in state.verdicts.items() if item.verdict == "qualified"}, {}
    made = set()
    # 一项几份是上限，不必填满：有一份完整、看过能用就算做成。都没有的，写第一份的原因。
    for place in state.progress.values():
        if place.task_id in made:
            continue
        before, found[place.task_id] = found.get(place.task_id), None
        if place.state != "returned":
            found[place.task_id] = UNMADE
        elif place.declined:
            found[place.task_id] = f"{REFUSED}：{place.declined}"
        elif good.isdisjoint(place.candidates):
            unseen = [name for name in place.candidates if name not in state.features] if cie.needed(matrix, state.tasks[place.task_id]) else []
            if stuck := [f"{name} {'，'.join(blocked[name])}" for name in place.candidates if name in blocked]:
                found[place.task_id] = f"方案收到了，还不能用：{'。'.join(stuck)}"
            elif unseen:
                found[place.task_id] = f"方案和图收到了，{'、'.join(unseen)} 的图还没有看过，能不能用还不知道"
        if found[place.task_id] is None:
            made.add(place.task_id)
        else:
            found[place.task_id] = before or found[place.task_id]
    return found


def fulfilled(commission, matrix, plan, found, account: dict, counted: apart.Apart | None = None, first=lambda *key: (), resumed=(), afar: Afar | None = None, handed=frozenset(), elsewhere=((), {}), stuck=frozenset(), going=None) -> dict:
    """用户约定要的，现在都有了没有。与这次运行做没做完（complete）分开回答：额外探索没做完不算欠交，做完了也不等于都有了。

    约定有四种：必保任务，要有完整方案，必要的图看过能用；约定作用（连同接续答应补的），要有够数的合格方案；约定几套的，要真正列出并交过够数（handed）；至少几个实质不同的合格方案；几份之间要一起变的，要有同一对合格方案都变了。
    每一种只看自己要的证据，证据没有到就还欠着。重出没有得到结果时，用的还是前一版，照现在采用的那一版算。
    这里只回答，不停下、不取消、不派发，接着做什么仍由各位置的 next 和 actions 写明。
    都没有就是没有约定，不写成已交齐。程序自己写成必保的几项（pinned）只保证排得上，不算约定。resumed 是接续时续做的机会，没有答应补哪一项的只是接着探索，不算约定。
    委托里提了、这次没有安排的要求，不论别的交齐没有，都算还缺。
    found 是现在的搜索状态。counted 是实质不同的怎样数，只在约定了数目时才有。first 给出补某一类之前先要解除的锁定。
    lacking 逐条写明缺什么、为什么、怎样补。
    """
    if commission is None:
        return {"fulfilled": UNKNOWN_AGREED, "lacking": [{"what": "没有留下当时的委托，说不清约定了什么"}]}
    state, done, lacking = found.state, account["complete"], []
    musts = tuple(item for item in commission.required if not commission.prepared or item not in commission.prepared.pinned)
    ready, planned = _ready(matrix, state), [*state.tasks.values(), *(item.task for item in resumed if item.task.id not in state.tasks)]
    whole = [*(task for name, task in state.tasks.items() if name in ready and not ready[name]), *elsewhere[0]]
    for item, ok, coming in zip(musts, cie.met(matrix, musts, whole), cie.met(matrix, musts, planned)):
        if ok:
            continue
        name = item.direction + (f" 的 {item.operator}" if item.operator else "") + "".join(f"，{c.dimension}={c.state}" for c in item.states)
        mine = f"必保任务 {item.direction}" + (f" 的 {item.operator}" if item.operator else "")
        lost = next((line for line in plan.unplanned if line.startswith((f"{mine} 做不了", f"{mine} 这次没有排上"))), None)
        # 没有找到不等于做不成，资料没有坏，不叫人去修资料。
        again = lost and lost.startswith(f"{mine} 这次没有排上")
        why = next((ready[task.id] for task in planned if ready.get(task.id) and cie.met(matrix, (item,), [task])[0]), UNMADE) if coming else "这次没有它的方案"
        mine_open = any(place.state not in ("stopped", "abandoned") and cie.met(matrix, (item,), [state.tasks[place.task_id]])[0] for key, place in state.progress.items() if going is None or key in going)
        if not mine_open and (waits := [run for run, tasks in elsewhere[1].items() if cie.met(matrix, (item,), tasks)[0]]):
            lacking.append({"kind": "required", "what": f"必保任务 {name}", "short": 1, "why": f"运行 {'、'.join(waits)} 排着或正在做，还没有完整方案", "next": f"先对运行 {'、'.join(waits)} 执行 resume 和 deliver，不用另外补"})
            continue
        lacking.append({
            "kind": "required", "what": f"必保任务 {name}", "short": 1, "why": lost or why,
            "next": "把委托的 seed 换一个数，另开运行再找。仍找不到，就把一起变的变量减少几个。再执行 resume 补不回来" if again else
                    "资料修好以后另开运行补它，再执行 resume 补不回来" if lost else "另开运行补它" if not coming else
                    "执行 resume 接着做。做不成的，照它所在位置的 next 再做" if why == UNMADE and (mine_open or going is None) else
                    "恢复不会再做它，照它所在位置的 next 处理。试满次数的，执行 resume --request 那一笔 --decide reexecute --basis 依据。撤了权的不能原样续做，又要它就另开运行" if why == UNMADE else
                    "执行 deliver，看 declined 里他写的原因和替代。要放宽条件、换掉这一项还是照旧再请一次，由你定，另开运行" if why.startswith(REFUSED) else
                    "执行 deliver 看图，还有问题的照 actions 里这一版写明的接着做" if "待补图" not in why or going is None else
                    "执行 resume 补图，不重做构思，再执行 deliver 看图" if mine_open else
                    "这张图不会自动再补，原因看 actions 里这一版。试满次数的，执行 resume --request 那一笔 --decide reexecute --basis 依据。撤了权又要它的，另开接续，用 --candidate 和 --view 点名补"})
    gone = {item.part.removeprefix("关系 "): item.reason for item in plan.isolated}
    known, seen = {item.id for item in cie.usable(matrix).relations}, set()
    blind = {item.id for item in matrix.relations if item.confirmed_by == "preview" and not item.views}
    # 机会不够时，约定的作用可能一项任务也没排上，派发之前就要看得到。
    aimed = {(aim.relation, aim.effect) for place in state.progress.values() for aim in state.tasks[place.task_id].fills}
    # 专做它的那一项还在路上，先做完再说，不另占一次机会。
    underway = {(aim.relation, aim.effect) for place in state.progress.values() if place.state not in ("returned", "stopped", "abandoned") for aim in state.tasks[place.task_id].fills}
    for item, beside in ((item, account[name]) for name in ("due", "promised") for item in account.get(name, ())):
        # short 是连同别处补到的还缺几个。
        key, short = (item["relation"], item["effect"]), item.get("owed", item["short"])
        if not (short or item.get("unclear")) or key in seen:
            continue
        seen.add(key)
        usable = item["relation"] in known
        if usable and short and item.get("waiting"):
            runs = "、".join(item["waiting"])
            lacking.append({
                "kind": "wanted", "what": f"“{item['text']}”（{item['relation']}={item['effect']}）", "count": item["count"], "short": short,
                "why": f"现在合格的有 {len(item['have'])} 个{_there(item)}。运行 {runs} 已经补到还没有出清单，或正在补",
                "next": f"先对运行 {runs} 执行 resume 和 deliver，等它有结果、出了清单，再看还差不差，不用另外补。那边没有做到的，从那次运行接续再补"})
            continue
        if not short:
            lacking.append({"kind": "wanted", "what": f"“{item['text']}”（{item['relation']}={item['effect']}）", "count": item["count"],
                            **apart.unsettled(matrix, state, counted, found.due, musts, item["unclear"], key)})
            continue
        if usable and "same" in item:
            lacking.append({
                "kind": "wanted", "what": f"“{item['text']}”（{item['relation']}={item['effect']}）", "count": item["count"], "short": short,
                "why": f"现在合格且实质不同的有 {len(item['have'])} 个{_there(item)}：{'，'.join('、'.join(group) + ' 已确认可以互换，只算一个' for group in item['same'])}",
                "next": apart.refill(matrix, state, counted, found.due, musts, short, key)})
            continue
        if usable and item["relation"] in blind:
            said = [name for name, feature in sorted(state.features.items()) if (trait := feature.traits.get(item["relation"])) and trait.effect == item["effect"] and trait.level == "claimed"]
            lacking.append({
                "kind": "wanted", "what": f"“{item['text']}”（{item['relation']}={item['effect']}）", "count": item["count"], "short": short,
                "why": f"这项要看图才能确证，这次没有安排出图。{f'{len(said)} 份的文字写明做到了（' + '、'.join(said) + '），先记为待证' if said else '还没有哪一份的文字写明做到'}",
                "next": "再补文字方案也核不清。要核清，请在委托里附上商品图、写明要出图，重新执行 prepare，另开运行"})
            continue
        steps, elsewhere = first(*key), _elsewhere(state, item, beside) if usable else ""
        lacking.append({
            "kind": "wanted", "what": f"“{item['text']}”（{item['relation']}={item['effect']}）", "count": item["count"], "short": short,
            "why": f"现在合格的有 {len(item['have'])} 个{_there(item)}{'' if key in aimed else '，这次的计划里没有排到专做它的任务'}{elsewhere}{_unasked(state, item)}" if usable else f"要用的关系这次用不了：{gone.get(item['relation'], '已不在矩阵里')}",
            "next": f"{'先照各位置的 next 把专做它的那一项做完，不够再接续。接续时' * (key in underway)}{'先' * bool(steps)}{'，'.join(steps)}{'，再' * bool(steps)}用 extend --fill {item['relation']}={item['effect']} 补{_either(state, key, first)}，每补一个占一次机会，仍在授权和余额之内" if usable else "先修好资料，再补这一项"})
    if late := [name for name in state.unplanned if name not in {item.origin for item in resumed if not item.fills}]:
        lacking.append({"kind": "required", "what": f"答应补的 {'、'.join(late)}", "why": "还没有排进计划", "next": "执行 resume"})
    if (ideas := commission.ideas) and (gap := apart.lacking(ideas, matrix, state, counted, found.due, musts, done, afar, stuck)):
        lacking.append(gap)
    if commission.suits and (gap := apart.fewer(commission.goal, state, counted, done, afar, handed, stuck)):
        lacking.append(gap)
    left, (compared, unlike) = unplaced(commission), between(commission, matrix, state, done, first)
    lacking += unlike
    if not (left or musts or compared or unlike or ideas or commission.suits or account.get("due") or account.get("promised") or late or plan.unplanned):
        return {"fulfilled": NOTHING_AGREED}
    lacking += left
    return {"fulfilled": not lacking, **({"compared": compared} if compared else {}), **({"lacking": lacking} if lacking else {})}


def _there(item: dict) -> str:
    """同一份委托在别的运行里补到、那边清单里写着的。"""
    return "".join(f"，另有 {len(names)} 个在运行 {run} 的清单里" for run, names in item.get("elsewhere", {}).items())


def _elsewhere(state, item: dict, due) -> str:
    """也做到了这一类、却已经抵了同一张单子上别的约定，而两项里有一项要独占的，写明是哪几份、抵了什么。不写，看着像明明有却说缺。"""
    told = []
    for other in due:
        if other is not item and not (item.get("shared") and other.get("shared")):
            told += [f"{name} 也做到了这一类，但已经抵了“{other['text']}”，要单独占一份的不能再抵别的" for name in other["have"] if name not in item["have"] and (
                trait := state.features[name].traits.get(item["relation"])) and (trait.effect, trait.level) == (item["effect"], "confirmed")]
    return "".join(f"。{line}" for line in dict.fromkeys(told))


def _unasked(state, item: dict) -> str:
    """准许兼证的一类，矩阵却把几类放在同一项关系上：一份只记得下一类，记成别的那几份有没有也做到，没有核过，不说它们没有做到。"""
    others = sorted(name for name, verdict in state.verdicts.items() if verdict.verdict == "qualified" and (
        trait := state.features[name].traits.get(item["relation"])) and trait.effect not in (item["effect"], ABSENT, UNKNOWN)) if item.get("shared") else []
    return f"。{'、'.join(others)} 在这项关系上记的是别的作用，一份只记一类，有没有也做到这一类没有核过" if others else ""


def between(commission, matrix, state, done: bool, first=lambda *key: ()) -> tuple[list[dict], list[dict]]:
    """委托要几份之间一起变的，有没有同一对合格方案真的都变了。返回（做到的，和是哪一对；还没有的，和差在哪里）。

    只看成果里确证的作用，不看任务名和计划的目标。几条要求共用一项关系的说的是同一件事，须由同一对同时做到，不拿两对各做到一半的拼。
    一方看不清、没有图证或不涉及这项关系的没法比，写明待核，不当成变了，也不当成没有变。
    """
    names, groups = {item.id: item.same_as or item.id for item in matrix.relations}, []
    for item in commission.prepared.requirements if commission.prepared else ():
        if item.between:
            quotes, keys = [item.quote], {names.get(key, key) for key in item.between}
            for other in [other for other in groups if other[1] & keys]:
                groups.remove(other)
                quotes, keys = [*other[0], *quotes], keys | other[1]
            groups.append((quotes, keys))
    if not groups:
        return [], []
    good = {name: state.features[name] for name, item in sorted(state.verdicts.items()) if item.verdict == "qualified" and name in state.features}
    usable, compared, lacking = {item.id: item for item in cie.usable(matrix).relations}, [], []
    for quotes, keys in groups:
        told = {"kind": "between", "what": f"几份之间要变的“{'”“'.join(dict.fromkeys(quotes))}”"}
        if gone := sorted(keys - set(usable)):
            lacking.append({**told, "why": f"要看的关系 {'、'.join(gone)} 这次用不了，没法比", "next": "先修好资料，换一个运行 ID 重新来"})
            continue
        found = []
        for item in cie.compare(list(good.values())).assessments:
            if item.relation in keys:
                traits = [good[name].traits[item.relation] for name in item.pair]
                fair = item.level == "confirmed" and item.result in ("same", "different") and all(trait.effect != ABSENT for trait in traits)
                found.append((item.pair, item.relation, item.result if fair else "unknown", item.reason))
        pairs = {pair: {relation: (result, reason) for mine, relation, result, reason in found if mine == pair} for pair, *_ in found}
        label = {key: usable[key].label or key for key in keys}

        def count(pair, *results) -> int:
            return sum(result in results for result, _ in pairs[pair].values())
        if right := next((pair for pair in pairs if count(pair, "different") == len(keys)), None):
            compared.append({"what": told["what"], "pair": list(right), "changed": {label[key]: pairs[right][key][1] for key in sorted(keys)}})
            continue
        # 没有确证不变的那几对里，先看差得最少的。都有确证没变的，就是没有做到。
        open_ = [pair for pair in pairs if not count(pair, "same")]
        if near := max(open_ or pairs, key=lambda pair: count(pair, "different"), default=None):
            changed = [label[key] for key in sorted(keys) if pairs[near][key][0] == "different"]
            rest = {key: reason for key, (result, reason) in sorted(pairs[near].items()) if result == ("unknown" if open_ else "same")}
            why = f"{near[0]} 与 {near[1]} {'之间 ' + '、'.join(changed) + ' 变了，' if changed else '之间，'}{'、'.join(label[key] for key in rest)}" + (
                " 还没有双方都看清、都有图证，待核" if open_ else f" 没有变（{'；'.join(dict.fromkeys(rest.values()))}）")
        else:
            why = "现在合格的方案不到两份，还没得比"
        aims = [] if open_ else _other(matrix, good, near, sorted(rest) if near else sorted(keys))
        steps = first(*aims[0]) if aims else ()
        if not done:
            step = "先照各位置的 next 把这次运行做完，再看"
        elif near and open_:
            step = "执行 deliver，照 actions 核这几份的作用。核不清的，用 redo 重出看不清的那张"
        elif aims:
            step = f"{'先' * bool(steps)}{'，'.join(steps)}{'，再' * bool(steps)}用 extend --fill {aims[0][0]}={aims[0][1]} 补一份，补回来再与现有的一起核。占一次机会，不保证一次就成"
        else:
            step = "矩阵里没有操作能把它变成别的，补一个这样的操作，换一个运行 ID 重新来"
        lacking.append({**told, "why": why, "next": step})
    return compared, lacking


def _other(matrix, good: dict, near, keys: list[str]) -> list[tuple[str, str]]:
    """没有变的那几项，哪些操作能做出与现有两份都不同的一类。"""
    has = {key: {good[name].traits[key].effect for name in near or ()} for key in keys}
    rules = {item.id: item.same_as or item.id for item in matrix.relations}
    ways = sorted((bool(use.opens), way.priority, rules.get(aim.relation, aim.relation), aim.effect)
                  for way in cie.usable(matrix).search_directions for use in way.operators for aim in use.fills)
    return [(key, effect) for _, _, key, effect in ways if key in has and effect not in has[key]]


def agreed(commission) -> bool:
    """委托里有没有约定过什么要交的。"""
    return bool(commission.required or commission.wanted or commission.ideas or commission.suits or (
        commission.prepared and any(item.between for item in commission.prepared.requirements)))


def unstarted(commission) -> dict:
    """还没有计划时，约定交齐没有。"""
    left = unplaced(commission)
    if not (left or agreed(commission)):
        return {"fulfilled": NOTHING_AGREED}
    return {"fulfilled": False, "lacking": [{"kind": "run", "what": "还没有计划，什么都还没有派出", "next": "照返回的原因和问题处理，再执行 run 或 resume"}, *left]}


def untold(item) -> str:
    """一条要求没有安排的地方。另有去向的，写明只是一部分。"""
    return f"{'有一部分' if item.fixed or item.required or item.wanted or item.between or item.minor is not None or item.open else ''}这次没有安排：{item.why}"


def unplaced(commission) -> list[dict]:
    """委托里提了、适配时写明这次不安排或做不到的要求。这次运行补不了它，只能改了输入重新适配。"""
    return [{
        "kind": "requirement", "what": f"委托要求“{item.quote}”", "why": untold(item),
        "next": "这次运行补不了。要做它，补好资料或改好委托，换一个运行 ID 重新执行 prepare 和 run。不要它了，从委托里去掉这句再重新来"}
        for item in (commission.prepared.requirements if commission.prepared else ()) if item.why]


def unlisted(commission) -> list[str]:
    """生效委托里的要求有没有列全，由人说了算。没有确认过，或确认只是演练的，写明。没有安排的要求也写明原因。"""
    found = commission.prepared
    if not found:
        return []
    sure = found.confirmed
    lines = [UNCONFIRMED] if not sure else ["要求已列全这一条是演练确认的，不是用户的决定"] if sure.stand_in else []
    return lines + [f"要求“{item.text}”{untold(item)}" for item in found.requirements if item.why]


UNCONFIRMED = "要求是否列全未确认，不能当成需求已经全部覆盖"


def isolated(plan) -> list[str]:
    """矩阵里这次用不了的部分，写进清单的说明。"""
    return [f"{item.part} 这次用不了：{item.reason}" for item in plan.isolated]


@dataclass(frozen=True)
class Afar:
    """同一份委托在别的运行里补出来的。ready 是合格的，每次运行分成（交过的，还没有交的）。held 是还没有结果或待核的份数，unsure 是照旧版专业资料判的、要求已经变了的。

    group 是这一次的连同别处交过的一起，哪些彼此确实不同。alike 是分在两次运行里、作用完全相同又没法核的几对，不算两种。count 是一共要几套。
    """

    ready: dict[str, tuple[list[str], list[str]]]
    held: dict[str, int]
    unsure: dict[str, list[str]]
    group: apart.Apart
    alike: list[tuple[str, str]]
    count: int

    @property
    def grounds(self) -> tuple:
        """这份账读了别处的什么。存清单的那一刻照它核还作不作数。"""
        return self.ready, self.held, self.unsure, self.alike, self.group.least(), self.group.most()

    @property
    def handed(self) -> int:
        return sum(len(gave) for gave, _ in self.ready.values())

    @property
    def waiting(self) -> dict[str, list[str]]:
        return {run: wait for run, (_, wait) in self.ready.items() if wait}

    def step(self, short: int, unit: str) -> str | None:
        """别处已经做好或正在做的先等先交，不叫人新做。short 是只算交过的还差几个。"""
        if wait := self.waiting:
            more = short - sum(map(len, wait.values()))
            return f"先补交已经做好的：对运行 {'、'.join(wait)} 执行 deliver，列全那几套（缺省只列一部分的，用 --top 写大），不用新做" + (f"。还差的 {more} {unit}再接续" if more > 0 else "")
        return f"先对运行 {'、'.join(self.held)} 执行 resume 和 deliver，等它有结果，待核的判完，再看还差不差" if self.held else None

    @property
    def told(self) -> str:
        return "，".join([
            *(f"另有 {len(gave)} 套在运行 {run} 里交过" for run, (gave, _) in self.ready.items() if gave), *(f"有 {len(wait)} 套在运行 {run} 里已经合格、还没有交" for run, wait in self.waiting.items()),
            *(f"运行 {run} 还有 {count} 份没有结果或待核" for run, count in self.held.items()), *(f"运行 {run} 有 {len(found)} 套是照旧版专业资料判的，待核，没有算" for run, found in self.unsure.items())])


def tally(plan, positions, pool: dict, run_id: str, counted=None, delivered: int | None = None, goal: dict | None = None) -> dict:
    """各种数量分开列。还没有证据的写 None，就是未知。没有轮到的状态按原因归在一起。goal 是约定要交几套、这份清单交齐了几套。
    distinct 是实得几种，证不清的未知，distinct_range 写至少几种、最多几种。有没有约定要几套都写。"""
    space = plan and plan.amounts
    waiting: dict[str, list[str]] = {}
    for item in space.untried if space else ():
        waiting.setdefault(item.reason, []).append(f"{item.dimension}={item.state}")
    return {
        **{name: getattr(space, name) if space else None for name in ("variables", "states", "combinations", "counted", "opportunities", "arranged")},
        "calls": sum(row["attempts"] for place in positions for row in place["requests"] if row["run_id"] == run_id),
        "candidates": len(pool["candidates"]), "distinct": counted and counted.exact(), "distinct_range": counted and [len(counted.least()), counted.most()], "delivered": delivered, **({"goal": goal} if goal else {}),
        "untried": [{"reason": reason, "states": states} for reason, states in waiting.items()]}


def behind(commission, arranged: dict) -> list[str]:
    """与列出的可以互换、收在它下面的几份。它们各有方案和图，照样各算一套，有几种实质不同另外数；恰好、最多几套的只算到约定的数，其余是备选。"""
    goal, listed = commission.goal, {item["id"] for item in arranged["list"]}
    if not goal:
        return []
    found = [name for name in dict.fromkeys(name for item in arranged["list"] for place in item["placements"] for name in place["members"]) if name not in listed]
    return found[:max(goal.count - len(listed), 0)] if goal.rule in ("exact", "most") else found


def handed(content: dict) -> list[str]:
    """一份存下的清单交了哪几版：列出的，和收在代表下面、当时也算了套数的。"""
    listed, beside = [item["id"] for item in content["list"]], (content.get("goal") or {}).get("beside", 0)
    under = dict.fromkeys(name for item in content["list"] for place in item["placements"] for name in place["members"] if name not in listed)
    return [*listed, *list(under)[:beside]]


def against(goal, qualified: int, listed: int, beside: int, delivered: int, afar: Afar | None = None) -> dict:
    """约定的套数对这份清单。合格几套、列出几套、收在列出的下面几套（beside）、接收端核过打得开的几套，分开写。short 是这份清单比约定的少几套，最多几套的不算少。
    整份委托交齐没有看 fulfilled，那里连同以前各份清单交过的一起算。
    elsewhere 是别的运行里的：交过的抵实交，合格而没有交的只写明在哪里，不抵。"""
    return {
        "count": goal.count, "rule": goal.rule, "qualified": qualified, "listed": listed, **({"beside": beside} if beside else {}), "delivered": delivered,
        **({"elsewhere": [{"run": run, "delivered": gave, "waiting": wait} for run, (gave, wait) in afar.ready.items()]} if afar and afar.ready else {}),
        "short": 0 if goal.rule == "most" else max(0, goal.count - delivered - (afar.handed if afar else 0))}


def unmet(goal, qualified: int, listed: int, beside: int = 0, afar: Afar | None = None) -> list[str]:
    """清单列的套数与约定的对不上，写进说明。合格的够不够与列没列出是两回事。"""
    told = f"委托要{cie.RULES[goal.rule]} {goal.count} 套，这份清单列了 {listed} 套" + (f"，另有 {beside} 套与它们可以互换，收在各自的代表下面，一共 {listed + beside} 套" if beside else "")
    if afar:
        told += f"。{afar.told}"
        if listed + beside < goal.count <= listed + beside + afar.handed:
            return [f"{told}，合起来够了"]
    if goal.rule != "most" and (given := listed + beside + (afar.handed if afar else 0)) < goal.count:
        return [f"{told}，比约定的少 {goal.count - given} 套。" + (
            f"合格的有 {qualified} 套，没有列的各写了原因" if qualified > given else f"合格的一共只有 {qualified} 套")]
    if beside:
        return [f"{told}。套数够不够，与有几种实质不同的创意是两回事，后者另看 distinct"]
    return [f"{told}，多出 {listed - goal.count} 套"] if goal.rule in ("exact", "most") and listed > goal.count else []


def snapshot_id(content: dict) -> str:
    return "D-" + digest(content)[:16]
