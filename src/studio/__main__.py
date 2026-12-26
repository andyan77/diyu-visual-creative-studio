"""命令行入口。所有命令都把结果以 JSON 写到标准输出，未完成时返回非零。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from contracts.codec import parse
from contracts.execution import Grant
from harness import Harness, owner_project
from harness.controlled import FAULTS, ControlledExecutor
from studio.app import Studio


def fault(text: str) -> tuple[str, str]:
    fragment, _, kind = text.rpartition("=")
    if not fragment or kind not in FAULTS:
        raise argparse.ArgumentTypeError(f"应写成 片段=故障，故障可用 {'、'.join(FAULTS)}")
    return fragment, kind


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="studio", description=__doc__)
    parser.add_argument("--home", type=Path, help="运行数据目录，须在代码仓库外", default=Path(
        os.environ.get("DIYU_STUDIO_HOME") or Path.home() / ".local/state/diyu-studio"))
    parser.add_argument("--operator", default="local-user", help="操作者，须与授权一致")
    parser.add_argument("--fault", action="append", type=fault, default=[], metavar="片段=故障",
                        help="让包含该片段的请求出一次模拟故障：" + "、".join(FAULTS))
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("plan", "只规划并保存，不派发"), ("run", "规划并派发，等到完成或超时")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--run", required=True)
        for item in ("commission", "matrix", "grant"):
            command.add_argument(f"--{item}", type=Path, required=True)
        command.add_argument("--judgments", type=Path, help="主责已作出的判断")
    command = commands.add_parser("query", help="查看运行，或单个请求的全文、原返和事件")
    command.add_argument("--run", required=True)
    command.add_argument("--request")
    command = commands.add_parser("resume", help="对账并继续未完成部分，或提交用户决定")
    command.add_argument("--run", required=True)
    command.add_argument("--request")
    command.add_argument("--decide", choices=("abandon", "reexecute"), help="放弃，或接受可能重复扣费后再执行一次。原执行此时可能仍在运行")
    command.add_argument("--basis", help="决定依据")
    command = commands.add_parser("redo", help="以某请求为前序再执行")
    command.add_argument("--run", required=True)
    command.add_argument("--request", required=True)
    command.add_argument("--reason", required=True, choices=("fill_gap", "packaging_error", "user_request"))
    command = commands.add_parser("revoke", help="撤权并停止新派发")
    command.add_argument("--run", required=True)
    command.add_argument("--request")
    command.add_argument("--basis", required=True)
    return parser.parse_args()


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def work(options: argparse.Namespace) -> dict:
    home = options.home.expanduser().resolve()
    if any((folder / ".git").exists() for folder in (home, *home.parents)):
        return {"status": "INVALID_INPUT", "reasons": ["运行数据目录在代码仓库内，请用 --home 指定仓库外的目录"]}
    starting = options.command in ("plan", "run")
    if starting:
        project = parse(Grant, load(options.grant)).project
    else:
        project = owner_project(home, options.operator, options.run)
        if project is None:
            return {"status": "NOT_FOUND", "reasons": [f"没有找到运行 {options.run}"]}
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    harness = Harness(home, options.operator, project, ControlledExecutor(home / "controlled", dict(options.fault)))
    try:
        studio = Studio(harness)
        if starting:
            judgments = load(options.judgments) if options.judgments else []
            return studio.run(options.run, load(options.commission), load(options.matrix), load(options.grant),
                              judgments, dispatch=options.command == "run")
        if options.command == "query":
            return studio.query(options.run, options.request)
        if options.command == "redo":
            return studio.redo(options.run, options.request, options.reason)
        if options.command == "revoke":
            return studio.revoke(options.run, options.operator, options.basis, options.request)
        decision = None
        if options.decide:
            decision = {"choice": options.decide, "by": options.operator, "basis": options.basis}
        return studio.resume(options.run, options.request, decision)
    finally:
        harness.close()


def main() -> int:
    options = arguments()
    try:
        result = work(options)
    except (OSError, ValueError, RuntimeError) as error:
        result = {"status": "INVALID_INPUT", "reasons": [str(error)]}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    finished = result["status"] == "OK" and (options.command in ("plan", "query", "revoke") or result["complete"])
    return 0 if finished else 1


if __name__ == "__main__":
    sys.exit(main())
