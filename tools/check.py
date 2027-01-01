"""统一检查入口，本地与 CI 共用。任一必要项失败返回非零并指出失败项。

先核依赖方向，再从源码构建四个可导入产物和一份交付包，用同一批产物分别验证独用、集成，和照使用说明从领取走到移除。
每条用例的结果连同所验文件的指纹另写一份 build/check.json，供查看用，不影响这里的判定。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import m1

ROOT = Path(__file__).resolve().parent.parent
SRC, BUILD, TESTS = ROOT / "src", ROOT / "build", ROOT / "tests"

# 每个包允许依赖的本仓库包。CIE 与 Harness 互不依赖。
ALLOWED = {
    "contracts": set(),
    "cie": {"contracts"},
    "harness": {"contracts"},
    "studio": {"contracts", "cie", "harness"},
}
# CIE 是纯计算，不碰文件、网络、数据库、进程和时钟。
CIE_FORBIDDEN = {"os", "io", "pathlib", "sqlite3", "socket", "subprocess", "urllib", "http", "time", "random", "threading"}
# 测试组 → 只放进导入路径的产物。
GROUPS = {
    "contracts": ["contracts"],
    "cie": ["contracts", "cie"],
    "harness": ["contracts", "harness"],
    "studio": ["contracts", "cie", "harness", "studio"],
    "delivery": [],
    "m1": [],
}
PRIVATE = {
    "本机路径": r"/(?:home|Users|mnt)/\w|[A-Z]:\\\\?Users",
    "邮箱": r"[\w.+-]+@(?!users\.noreply\.github\.com|anthropic\.com)[\w-]+\.(?:com|cn|net|org|io)\b",
    "密钥": r"\b(?:sk-|gh[pousr]_|AKIA)[A-Za-z0-9_-]{12,}|-{5}BEGIN [A-Z ]*PRIVATE KEY",
}
DATA_SUFFIXES = {".sqlite3", ".db", ".png", ".jpg", ".jpeg", ".webp", ".psd", ".env"}

BOOT = """
import json, sys, unittest
paths, tests, pattern = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3]
sys.dont_write_bytecode = True
sys.path[:0] = paths + [tests]
class Result(unittest.TextTestResult):
    def startTest(self, test):
        super().startTest(test)
        seen[test.id()] = ["pass", ""]
seen = {}
result = unittest.TextTestRunner(verbosity=1, resultclass=Result).run(unittest.defaultTestLoader.discover(tests, pattern, top_level_dir=tests))
for kind, found in (("skip", result.skipped), ("fail", result.failures), ("error", result.errors)):
    for test, detail in found:
        name = getattr(test, "test_case", test).id()
        seen[name] = [kind, "\\n".join(filter(None, (seen.get(name, ["", ""])[1], detail)))]
print(json.dumps(seen))
sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
"""


def check_dependencies() -> list[str]:
    problems = []
    for package, allowed in ALLOWED.items():
        for path in sorted((SRC / package).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module]
                else:
                    continue
                for name in {n.split(".")[0] for n in names} - {package} - allowed:
                    if name not in sys.stdlib_module_names or (package == "cie" and name in CIE_FORBIDDEN):
                        problems.append(f"{path.relative_to(ROOT)}:{node.lineno} 不得导入 {name}")
    return problems


DESCRIBE = """
import importlib, json, sys
sys.path[:0] = json.loads(sys.argv[1])
from contracts.versions import loaded
from cie.planning import ALGORITHM
from harness.codex import CodexExecutor
from harness.controlled import ControlledExecutor
from harness.store import SCHEMA_VERSION
from studio.receive import CEA
print(json.dumps({
    "packages": {name: {**loaded(name), "needs": getattr(importlib.import_module(name), "NEEDS", {})} for name in json.loads(sys.argv[2])},
    "python": "3.12", "data_format": SCHEMA_VERSION, "executors": [ControlledExecutor.name, CodexExecutor.name],
    "strategy": {"planning": ALGORITHM, "cea": CEA}}))
"""


def pack(target: Path, files: dict[str, bytes]) -> bytes:
    """固定次序和时间戳，不压缩：同一源码在任何机器上都得到同一校验值。"""
    with zipfile.ZipFile(target, "w") as archive:
        for name, content in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content)
    return target.read_bytes()


def build() -> tuple[Path, dict]:
    """每个包打成一个可直接导入的压缩包，再连同样例、说明和校验值合成一份交付包。返回交付包和版本清单。"""
    BUILD.mkdir(exist_ok=True)
    packages = {
        f"{package}.zip": pack(BUILD / f"{package}.zip", {
            path.relative_to(SRC).as_posix(): path.read_bytes() for path in (SRC / package).rglob("*") if path.suffix in (".py", ".html")})
        for package in ALLOWED}
    done = subprocess.run(
        [sys.executable, "-I", "-c", DESCRIBE, json.dumps([str(BUILD / name) for name in packages]), json.dumps(list(ALLOWED))],
        capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"构建出的包装不起来：{done.stderr}")
    manifest = json.loads(done.stdout)
    for name, item in manifest["packages"].items():
        item["sha256"] = hashlib.sha256(packages[f"{name}.zip"]).hexdigest()
    files = {**packages, "manifest.json": json.dumps(manifest, ensure_ascii=False, indent=2).encode()}
    (BUILD / "manifest.json").write_bytes(files["manifest.json"])
    files |= {name: (ROOT / name).read_bytes() for name in ("使用说明.md", "README.md")}
    files |= {path.relative_to(ROOT).as_posix(): path.read_bytes() for path in (TESTS / "cases").rglob("*") if path.suffix in (".py", ".json", ".md")}
    files["SHA256SUMS"] = "".join(f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in sorted(files.items())).encode()
    folder = f"diyu-studio-{manifest['packages']['studio']['version']}"
    for old in BUILD.glob("diyu-studio-*.zip"):
        old.unlink()
    target = BUILD / f"{folder}.zip"
    pack(target, {f"{folder}/{name}": content for name, content in files.items()})
    return target, manifest


# 一个测试文件最多跑多少秒，只用来防卡死，不是性能要求。最长的一个在本机约 140 秒，远端慢的机器要三四倍。
LONGEST = 900


def run_tests(group: str, file: str) -> tuple[list[str], int, dict[str, list[str]]]:
    """在独立进程中运行一个测试文件，返回失败明细、用例数和逐条结果。各文件互不依赖，由调用方并行启动。"""
    paths = [str(BUILD / f"{package}.zip") for package in GROUPS[group]]
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", BOOT, json.dumps(paths), str(TESTS / group), file],
            cwd=BUILD, capture_output=True, text=True, timeout=LONGEST,
        )
    except subprocess.TimeoutExpired as error:
        # 照样算失败，写明是哪个文件。别的文件的结果不跟着丢。
        said = error.stderr.decode("utf-8", "replace") if isinstance(error.stderr, bytes) else error.stderr or ""
        return [f"{file} 跑了 {LONGEST} 秒还没有完，已停下", *said.strip().splitlines()[-20:]], 0, {}
    summary = done.stderr.strip().splitlines()
    ran = sum(int(line.split()[1]) for line in summary if re.match(r"Ran \d+ tests? in", line))
    try:
        each = json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        each = {}  # 没跑到最后就断了，逐条结果留空，由退出码报失败。
    return ([] if done.returncode == 0 else summary or [f"退出码 {done.returncode}"]), ran, {f"{group}.{name}": kept for name, kept in each.items()}


def fingerprints() -> dict[str, str]:
    """所验文件 → 内容指纹，算法与 git 相同，所以能与任一提交逐个文件对照。"""
    files = [path for folder in ("src", "tests", "tools") for path in (ROOT / folder).rglob("*") if path.is_file() and "__pycache__" not in path.parts]
    return {path.relative_to(ROOT).as_posix(): hashlib.sha1(b"blob %d\0" % path.stat().st_size + path.read_bytes()).hexdigest() for path in sorted(files)}


def write_record(steps: list[dict], manifest: dict, each: dict, files: dict[str, str]) -> None:
    """写下这次验了什么、各条结果如何。只供查看，写不成也不改检查结论。"""
    def git(*words: str) -> str:
        return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True).stdout.strip()

    try:
        content = {
            "schema": "check/1", "at": time.time(), "commit": git("rev-parse", "HEAD"), "changed": git("diff", "--name-only", "HEAD").splitlines(),
            "packages": manifest["packages"], "steps": steps, "files": files, "tests": each}
        (BUILD / "check.json").write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    except OSError as error:
        print(f"逐条结果没有写成：{error}")


def check_public_files() -> list[str]:
    """仓库公开。已跟踪和已暂存的文件不得含本机路径、邮箱、密钥或数据文件。"""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    problems = []
    for name in filter(None, listed.decode("utf-8").split("\0")):
        path = ROOT / name
        if path.suffix.lower() in DATA_SUFFIXES or path.name.startswith(".env"):
            problems.append(f"{name} 属于数据或素材，不得入库")
        elif path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            for label, pattern in PRIVATE.items():
                for match in re.finditer(pattern, text):
                    problems.append(f"{name}:{text.count(chr(10), 0, match.start()) + 1} 含{label}")
    return problems


def main() -> int:
    failed, steps, each, files = [], [], {}, fingerprints()

    def report(name: str, problems: list[str]) -> None:
        steps.append({"name": name, "ok": not problems, "problems": problems})
        print(f"{'失败' if problems else '通过'} {name}", flush=True)
        for line in problems:
            print("     " + line)
        if problems:
            failed.append(name)

    report("依赖方向", check_dependencies())
    target, manifest = build()
    report("构建产物 " + "、".join(f"{name} {item['version']} {item['sha256'][:12]}" for name, item in manifest["packages"].items()), [])
    report(f"交付包 {target.name} {hashlib.sha256(target.read_bytes()).hexdigest()}", [])
    names = {"contracts": "契约", "cie": "CIE 独用", "harness": "Harness 独用（未装 CIE）", "studio": "集成", "delivery": "交付包，从领取到移除", "m1": "M1 验收程序自己"}
    with ThreadPoolExecutor(max_workers=max(8, os.cpu_count() or 8)) as pool:
        running = {
            group: [pool.submit(run_tests, group, path.name) for path in sorted((TESTS / group).glob("test_*.py"))]
            for group in GROUPS
        }
        for group, started in running.items():
            done = [file.result() for file in started]
            problems = [line for lines, _, _ in done for line in lines] if done else ["没有测试"]
            for _, _, kept in done:
                each |= kept
            report(f"{names[group]}：{sum(ran for _, ran, _ in done)} 项", problems)
    # M1 前置验收与终端是同一条命令、同一份清单。
    result = m1.accept()
    m1.save(result)
    report(f"M1 前置验收，{len(result['rows'])} 项", m1.reasons(result))
    report("公开仓库检查", check_public_files())
    write_record(steps, manifest, each, files)
    print("全部通过" if not failed else "未通过：" + "、".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
