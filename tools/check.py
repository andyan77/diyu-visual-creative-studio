"""统一检查入口，本地与 CI 共用。任一必要项失败返回非零并指出失败项。

先核依赖方向，再从源码构建四个可导入产物，用同一批产物分别验证独用和集成。
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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
result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover(tests, pattern, top_level_dir=tests))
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


def build() -> dict[str, str]:
    """每个包打成一个可直接导入的压缩包。时间戳固定，同一源码得到同一校验值。"""
    BUILD.mkdir(exist_ok=True)
    digests = {}
    for package in ALLOWED:
        target = BUILD / f"{package}.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(p for p in (SRC / package).rglob("*") if p.suffix in (".py", ".html")):
                info = zipfile.ZipInfo(path.relative_to(SRC).as_posix(), (2026, 1, 1, 0, 0, 0))
                archive.writestr(info, path.read_bytes(), zipfile.ZIP_DEFLATED)
        digests[package] = hashlib.sha256(target.read_bytes()).hexdigest()
    (BUILD / "manifest.json").write_text(json.dumps(digests, indent=2), encoding="utf-8")
    return digests


def run_tests(group: str, file: str) -> tuple[list[str], int]:
    """在独立进程中运行一个测试文件，返回失败明细和用例数。各文件互不依赖，由调用方并行启动。"""
    paths = [str(BUILD / f"{package}.zip") for package in GROUPS[group]]
    done = subprocess.run(
        [sys.executable, "-I", "-c", BOOT, json.dumps(paths), str(TESTS / group), file],
        cwd=BUILD, capture_output=True, text=True, timeout=300,
    )
    summary = done.stderr.strip().splitlines()
    ran = sum(int(line.split()[1]) for line in summary if re.match(r"Ran \d+ tests? in", line))
    return ([] if done.returncode == 0 else summary or [f"退出码 {done.returncode}"]), ran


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
    failed = []

    def report(name: str, problems: list[str]) -> None:
        print(f"{'失败' if problems else '通过'} {name}", flush=True)
        for line in problems:
            print("     " + line)
        if problems:
            failed.append(name)

    report("依赖方向", check_dependencies())
    digests = build()
    report("构建产物 " + "、".join(f"{name} {value[:12]}" for name, value in digests.items()), [])
    names = {"contracts": "契约", "cie": "CIE 独用", "harness": "Harness 独用（未装 CIE）", "studio": "集成"}
    with ThreadPoolExecutor(max_workers=8) as pool:
        running = {
            group: [pool.submit(run_tests, group, path.name) for path in sorted((TESTS / group).glob("test_*.py"))]
            for group in GROUPS
        }
        for group, files in running.items():
            done = [file.result() for file in files]
            problems = [line for lines, _ in done for line in lines] if done else ["没有测试"]
            report(f"{names[group]}：{sum(ran for _, ran in done)} 项", problems)
    report("公开仓库检查", check_public_files())
    print("全部通过" if not failed else "未通过：" + "、".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
