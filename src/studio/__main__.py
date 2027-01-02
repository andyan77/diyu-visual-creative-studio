"""命令行入口。所有命令都把结果以 JSON 写到标准输出，未完成时返回非零。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from contracts.codec import parse
from contracts.execution import Grant
from harness import Harness, Refused, in_repository, owner_project
from harness.codex import CodexExecutor
from harness.controlled import FAULTS, ControlledExecutor
from studio import adapt
from studio.app import Studio
from studio.desk import Desk, serve
from studio.intake import attach


NOTICES = {ControlledExecutor.name: "方案由本地模拟执行端返回，不是模型或专家的创作"}


def fault(text: str) -> tuple[str, str]:
    fragment, _, kind = text.rpartition("=")
    if not fragment or kind not in FAULTS:
        raise argparse.ArgumentTypeError(f"应写成 片段=故障，故障可用 {'、'.join(FAULTS)}")
    return fragment, kind


def aim(text: str) -> dict[str, str]:
    relation, _, effect = text.partition("=")
    if not relation or not effect:
        raise argparse.ArgumentTypeError("应写成 关系=作用，例如 layer_boundary=hem_line")
    return {"relation": relation, "effect": effect}


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="studio", description=__doc__)
    parser.add_argument("--home", type=Path, help="运行数据目录，须在代码仓库外", default=Path(
        os.environ.get("DIYU_STUDIO_HOME") or Path.home() / ".local/state/diyu-studio"))
    parser.add_argument("--operator", default="local-user", help="操作者，须与授权一致")
    parser.add_argument("--fault", action="append", type=fault, default=[], metavar="片段=故障",
                        help="让包含该片段的请求出一次模拟故障：" + "、".join(FAULTS))
    parser.add_argument("--replies", type=Path, help="预设模拟返回：片段 → 返回的各项")
    parser.add_argument("--pictures", type=Path, help="预设模拟出图：片段 → 本机图片路径")
    parser.add_argument("--codex-home", type=Path, help="改用 Codex 执行，写明专用且已登录的 CODEX_HOME。会消耗订阅额度")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("plan", "只规划并保存，不派发"), ("run", "规划并派发，等到完成或超时")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--run", required=True)
        for item in ("commission", "matrix", "grant"):
            command.add_argument(f"--{item}", type=Path, required=True)
        command.add_argument("--judgments", type=Path, help="主责已作出的判断")
        command.add_argument("--rehearse", action="store_true", help="整次运行都是演练，之后的确认和选定都算替代数据。实际用量照常计入")
    command = commands.add_parser("prepare", help="读委托和一份专业资料，写出本次使用表、生效委托和矩阵，后两样直接交给 run。只出文字")
    command.add_argument("--run", required=True, help="这次适配自己的运行 ID，与之后 run 用的不同")
    for item, text in (("commission", "用户的原委托"), ("material", "专业资料，一份文本文件"), ("grant", f"授权，uses 须含 {adapt.USE}")):
        command.add_argument(f"--{item}", type=Path, required=True, help=text)
    command.add_argument("--expert", required=True, help="由哪位专家承担，例如 搭配专家。有专属展示规范的，由程序照抄进矩阵")
    command.add_argument("--out", type=Path, required=True, help="结果放哪个目录，须在代码仓库外")
    command.add_argument("--material-name", help="资料叫什么，不写就用文件名")
    command.add_argument("--material-version", default="未写明", help="资料是哪一版")
    command.add_argument("--inventory", type=Path, help="资料方自己给的条目清单，不写就请模型列一次")
    command.add_argument("--declared-sha256", help="获准那一份专业声明文件的校验值。写了就先核对，不是那一份就不用。原文和摘要一起换过的，只有这样认得出")
    command.add_argument("--declared", type=Path, help="这版资料的专业声明，由专业方确认。写了就由程序逐案求值，只有声明里没有的才请模型看")
    command.add_argument("--adjust", type=Path, help="只在本次有效的临时调整：增加、停用、改适用范围或先等确认。专业声明旁边的同名 .adjust.json 会自动带上，不用再写")
    command.add_argument("--before", type=Path, help="上一次的 usage.json 或 intake.json。写了就列出委托和资料各变了什么")
    command.add_argument("--intake", action="store_true", help="只做委托接收：列出每条要求和依据、数目、分交、还没有澄清的，写出 intake.json 就停。之后去掉它再执行一次，接着往下做，问过的不再问")
    command.add_argument("--confirm", metavar="依据", help="看过要求清单和委托原文，确认要求列全了，写一句依据")
    command.add_argument("--rehearse", action="store_true", help="这句确认是演练，不算用户的决定")
    command = commands.add_parser("extend", help="从一次已有的运行接续：开新运行，带来指定的方案和决定，只补获准的缺项")
    command.add_argument("--run", required=True, help="新运行的 ID")
    command.add_argument("--from", dest="parent", required=True, metavar="运行", help="从哪次运行接续，那次的记录不改")
    command.add_argument("--grant", type=Path, required=True, help="这次用的授权，可以是原来那份")
    command.add_argument("--candidate", action="append", help="从哪一版接着做，可写多次。不写就带来现在的全部方案")
    command.add_argument("--fill", action="append", type=aim, default=[], metavar="关系=作用", help="补一个这类作用的方案，占一次机会。要补几个就写几次")
    command.add_argument("--count", type=int, metavar="套数", help="连同带来的一共要几套，只新做还差的，以前派发过的不重做。与 --fill、--resume 分开用")
    command.add_argument("--resume", action="append", default=[], metavar="批次/机会", help="续做那次计划里还没有派发的一项，例如 b1/o3")
    command.add_argument("--view", action="append", default=[], metavar="方案/视图", help="准许给带来的方案补哪张图，写 all 表示缺的都补")
    command.add_argument("--matrix", type=Path, help="改用新版矩阵。不写就沿用原来的")
    command.add_argument("--judgments", type=Path, help="主责已作出的判断")
    command.add_argument("--plan-only", action="store_true", help="只核对和规划，不派发")
    command.add_argument("--basis", help="为什么先接着做这几版。留下来，以后在 shelf 里查得到选了谁、暂缓了谁")
    command = commands.add_parser("lock", help="锁定某一版在一项关系上的作用，例如保留人物只换场景。之后改出的新版都要在图里看得见它")
    command.add_argument("--run", required=True)
    command.add_argument("--candidate", required=True)
    command.add_argument("--relation", required=True)
    command.add_argument("--release", action="store_true", help="解除这项锁定")
    command.add_argument("--rehearse", action="store_true", help="演练。只有演练运行才收")
    command = commands.add_parser("shelf", help="找回已交未选、没有展示、草稿和没有派发的，连同成立条件。只读，不生成")
    command.add_argument("--run", required=True)
    command.add_argument("--rehearse", action="store_true", help="按演练中的选定和清单列出")
    command = commands.add_parser("trace", help="查这次运行当时实际用的矩阵、策略、程序版本和判断依据。没有留下的写未知")
    command.add_argument("--run", required=True)
    command = commands.add_parser("deliver", help="把取回的方案组织成候选清单，缺主责判断时列出要问的问题。不触发生成")
    command.add_argument("--run", required=True)
    command.add_argument("--reviews", type=Path, help="主责的观察、评价、互换判断和排序")
    command.add_argument("--level", default="L2", help="交付层级，默认 L2")
    command.add_argument("--top", type=int, help="每个方向最多几个。不写时，委托约定了要几套就照套数列，没有约定的每个方向 3 个；开放的单品搭配全部列出")
    command.add_argument("--total", type=int, help="整份清单最多几个，默认不限")
    command.add_argument("--renew", action="append", metavar="清单", help="换一批：写 all 不再列以前交过的，写清单编号只避开那一份的，可写多次")
    command.add_argument("--keep", action="append", default=[], metavar="方案", help="换一批时留下这一版，可写多次")
    command.add_argument("--direction", action="append", default=[], help="只看这些交付方向，按给出的次序")
    command.add_argument("--seed", type=int, default=0, help="同级展示次序的种子")
    command.add_argument("--rehearse", action="store_true", help="按演练中的确认和选定组织，不读也不改正式的。主责的判断两边共用")
    command.add_argument("--judge", action="store_true", help="缺的判断交给执行端的模型作，结果标明未经校准")
    command = commands.add_parser("across", help="横着看一批成果：哪里反复出现，两份之间是可互换、互补、冲突、有差别还是说不清。不派发，也不改派")
    command.add_argument("--run", required=True)
    command.add_argument("--reviews", type=Path, help="独立归纳、来源核对和能否同时采用的核对")
    command.add_argument("--judge", action="store_true", help="缺的归纳和核对交给执行端的模型作，会消耗调用次数，结果标明未经校准")
    command.add_argument("--earlier", action="store_true", help="再与同一项目以前各次的成果对照，看这一次新增了什么机制和有效选择")
    command = commands.add_parser("desk", help="在本机打开选稿网页。只读取和组织已有成果，不触发生成")
    command.add_argument("--run", required=True)
    command.add_argument("--port", type=int, default=0, help="默认自动选一个空闲端口")
    command.add_argument("--rehearse", action="store_true", help="演练：页面上的确认和选定都记为替代数据，不算用户决定")
    command = commands.add_parser("query", help="查看运行，单个请求的全文、原返和事件，或某条记录")
    command.add_argument("--run", required=True)
    command.add_argument("--request")
    command.add_argument("--record", help="种类/标识，例如 candidate/C-…、delivery/D-…")
    command = commands.add_parser("resume", help="对账并继续未完成部分，或提交用户决定")
    command.add_argument("--run", required=True)
    command.add_argument("--request")
    command.add_argument("--decide", choices=("abandon", "reexecute"), help="放弃，或接受可能重复扣费后再执行一次。原执行未核实停止前仍占并发")
    command.add_argument("--basis", help="决定依据")
    command.add_argument("--picture", action="append", default=[], metavar="方案/视图", help="另出一张必要视图之外的图，用来看清新关系，可写多次。只出这几张，照常占额度")
    command = commands.add_parser("redo", help="以某请求为前序再执行")
    command.add_argument("--run", required=True)
    command.add_argument("--request", required=True)
    command.add_argument("--reason", required=True, choices=("fill_gap", "packaging_error", "user_request"))
    command.add_argument("--issue", help="重出预览图时，写明原来的图有什么问题。不写就取看图时记下的")
    command.add_argument("--candidate", help="这张图被几版共用时，写明要改哪一版")
    command = commands.add_parser("revise", help="收下主责改出的新版，写明哪些图可以沿用。其余的图用 resume 补")
    command.add_argument("--run", required=True)
    command.add_argument("--revision", type=Path, required=True)
    command = commands.add_parser("raise", help="用户明确增加这份授权的额度")
    command.add_argument("--run", required=True)
    command.add_argument("--id", required=True, help="这次增额的标识，重复提交同一个只算一次")
    command.add_argument("--add", action="append", required=True, metavar="资源=数量", help="例如 images=1")
    command.add_argument("--basis", required=True)
    command = commands.add_parser("revoke", help="撤权并停止新派发")
    command.add_argument("--run", required=True)
    command.add_argument("--request")
    command.add_argument("--basis", required=True)
    return parser.parse_args()


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def adjusting(declared: Path | None, asked: Path | None) -> tuple[list, list[str]]:
    """这次用的临时调整，和要告诉人的话。专业声明旁边放了同名的 .adjust.json，就自动带上，不靠人记得写参数。

    它跟着那一版声明走，不写进声明。撤一条就删一条。--adjust 写了同一个条目的，以 --adjust 为准。
    """
    mine = load(asked) if asked else []
    beside = declared.with_suffix(".adjust.json") if declared else None
    if not beside or not beside.is_file() or asked and asked.resolve() == beside.resolve():
        return mine, []
    named = {item.get("item") for item in mine if isinstance(item, dict)} if isinstance(mine, list) else set()
    found = [item for item in parse(tuple[dict[str, object], ...], load(beside), beside.name) if item.get("item") not in named]
    return [*found, *mine], [f"自动带上了专业声明旁边的 {beside.name}：{'、'.join(str(item.get('item')) for item in found)}。撤掉哪一条就恢复哪一条"] if found else []


def adapted(studio: Studio, options: argparse.Namespace) -> dict:
    """执行 prepare 并把结果写进 --out。别的运行写在那里的不覆盖。"""
    out = options.out.expanduser().resolve()
    if in_repository(out):
        raise Refused("INVALID_INPUT", "结果目录在代码仓库内，请用 --out 指定仓库外的目录")
    mark = next((out / f"{name}.json" for name in ("usage", "intake") if (out / f"{name}.json").exists()), None)
    if any((out / f"{name}.json").exists() for name in ("usage", "commission", "matrix", "inventory", "intake")) and (
            not mark or load(mark).get("run") != options.run):
        raise Refused("CONFLICT", f"{out} 里已有别的运行写的文件，请换一个目录")
    if options.declared_sha256 and (not options.declared or hashlib.sha256(options.declared.read_bytes()).hexdigest() != options.declared_sha256.lower()):
        raise Refused("INVALID_INPUT", "专业声明不是获准的那一份：文件的校验值对不上")
    commission, paths = attach(load(options.commission), options.commission.resolve().parent)
    adjust, brought = adjusting(options.declared, options.adjust)
    result = studio.prepare(
        options.run, commission, {
            "name": options.material_name or options.material.stem, "version": options.material_version, "text": options.material.read_text(encoding="utf-8")},
        load(options.grant), options.expert, load(options.inventory) if options.inventory else None, adjust, load(options.before) if options.before else None,
        paths=paths, confirm=options.confirm, stand_in=options.rehearse,
        declared=load(options.declared) if options.declared else None, intake=options.intake)
    if brought:
        result["notices"] = [*brought, *result.get("notices", ())]
    files = result.pop("files", {})
    if files:
        # 图片仍只写本机路径，相对结果目录，所以这份委托可以直接交给 run。
        if "commission" in files:
            files["commission"]["images"] = [
                {**{name: image[name] for name in ("source", "version", "role")}, "path": os.path.relpath(paths[image["source"]].resolve(), out)}
                for image in files["commission"].get("images", ())]
        out.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            (out / f"{name}.json").write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["files"] = {name: str(out / f"{name}.json") for name in files}
    return result


def work(options: argparse.Namespace) -> dict:
    home = options.home.expanduser().resolve()
    if in_repository(home):
        return {"status": "INVALID_INPUT", "reasons": ["运行数据目录在代码仓库内，请用 --home 指定仓库外的目录"]}
    starting = options.command in ("plan", "run")
    if starting or options.command in ("extend", "prepare"):
        project = parse(Grant, load(options.grant)).project
    else:
        project = owner_project(home, options.operator, options.run)
        if project is None:
            reason = f"没有找到运行 {options.run}。如果它在登记完成前就中断了，请用原来的输入重新执行 run"
            return {"status": "NOT_FOUND", "reasons": [reason]}
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    replies = parse(dict[str, tuple[dict[str, object], ...]], load(options.replies), "预设返回") if options.replies else None
    pictures = parse(dict[str, tuple[str, ...]], load(options.pictures), "预设出图") if options.pictures else None
    if options.codex_home:
        executor = CodexExecutor(home / "codex", options.codex_home.expanduser())
    else:
        executor = ControlledExecutor(home / "controlled", dict(options.fault), replies=replies, pictures=pictures)
    harness = Harness(home, options.operator, project, executor)
    studio = Studio(harness, notices=NOTICES)
    if starting:
        judgments = load(options.judgments) if options.judgments else []
        commission, paths = attach(load(options.commission), options.commission.resolve().parent)
        return studio.run(options.run, commission, load(options.matrix), load(options.grant),
                          judgments, dispatch=options.command == "run", paths=paths, rehearse=options.rehearse)
    if options.command == "prepare":
        return adapted(studio, options)
    if options.command == "extend":
        return studio.extend(
            options.run, options.parent, load(options.grant), options.candidate, options.fill, options.resume,
            None if "all" in options.view else options.view, load(options.matrix) if options.matrix else None,
            load(options.judgments) if options.judgments else [], dispatch=not options.plan_only, basis=options.basis, count=options.count)
    if options.command == "lock":
        return studio.lock(options.run, options.candidate, options.relation, not options.release, options.rehearse)
    if options.command == "shelf":
        return studio.shelf(options.run, options.rehearse)
    if options.command == "trace":
        return studio.trace(options.run)
    if options.command == "query":
        return studio.query(options.run, options.request, options.record)
    if options.command == "deliver":
        policy = {name: getattr(options, name) for name in ("level", "top", "total", "seed")}
        reviews = load(options.reviews) if options.reviews else None
        return studio.deliver(options.run, {**policy, "directions": options.direction}, reviews, options.judge, options.rehearse,
                              "all" if options.renew and "all" in options.renew else options.renew, options.keep)
    if options.command == "across":
        return studio.across(options.run, load(options.reviews) if options.reviews else None, options.judge, options.earlier)
    if options.command == "desk":
        serve(Desk(studio, options.run, stand_in=options.rehearse), options.port)
        return {"status": "OK", "complete": True}
    if options.command == "redo":
        return studio.redo(options.run, options.request, options.reason, options.issue, options.candidate)
    if options.command == "revise":
        return studio.revise(options.run, load(options.revision))
    if options.command == "raise":
        add = {name: int(amount) for name, _, amount in (item.partition("=") for item in options.add)}
        return studio.raise_limits(options.run, options.id, add, options.operator, options.basis)
    if options.command == "revoke":
        return studio.revoke(options.run, options.operator, options.basis, options.request)
    decision = None
    if options.decide:
        decision = {"choice": options.decide, "by": options.operator, "basis": options.basis}
    return studio.resume(options.run, options.request, decision, options.picture)


def main() -> int:
    options = arguments()
    try:
        result = work(options)
    except Refused as refusal:
        result = {"status": refusal.status, "reasons": [refusal.reason]}
    except (OSError, ValueError, RuntimeError) as error:
        result = {"status": "INVALID_INPUT", "reasons": [str(error)]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    finished = result["status"] == "OK" and (options.command in ("plan", "query", "revoke", "revise", "raise", "lock", "shelf", "trace", "across")
                                             or getattr(options, "plan_only", False) or result["complete"])
    return 0 if finished else 1


if __name__ == "__main__":
    sys.exit(main())
