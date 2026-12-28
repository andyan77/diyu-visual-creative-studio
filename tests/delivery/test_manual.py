"""只用交付包，在一个空的主目录里逐条执行使用说明里的命令，从领取走到移除。说明写错一条，这里就过不去。

每条命令都新开一个终端，相当于每次都重启。主目录是临时的，看不到代码仓库，也看不到使用者平常的数据。
每条命令都接着再执行一遍：要么结果不变，要么明确报错，不能悄悄做成别的样子。
"""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path

BUILD = Path.cwd()
(PACKAGE,) = BUILD.glob("diyu-studio-*.zip")
MANUAL = (BUILD.parent / "使用说明.md").read_text(encoding="utf-8")
# 要联网下载 Python，检查时已经有了。
SKIPPED = "uv python install"
BLOCKS = [block for block in re.findall(r"```bash\n(.*?)\n```", MANUAL, re.S) if SKIPPED not in block]
# 东西已经挪走、删掉或放好了，再执行一遍就该报错。
ONCE = ("mv ", "mkdir ", "rm ", "cd ~ && rm ")


def block(part: str) -> str:
    """说明书里含有这几个字的第一条命令。"""
    return next(command for command in BLOCKS if part in command)


SETUP, UNPACK = block("studio()"), block("zipfile -e")
CHECK = next(command for command in BLOCKS if command.startswith("grep") and "PYTHONPATH" not in command)
BACKUP, ASIDE, RESTORE = block("cp -a"), block("mv "), block("$(ls ")


# 使用者自己写的程序，只用 Harness：带 new 时登记一次运行，否则查它。
OWN = """
import sys
from pathlib import Path
from harness import Harness
from harness.controlled import ControlledExecutor
data = Path(sys.argv[1])
harness = Harness(data, "me", "p", ControlledExecutor(data / "controlled"))
if "new" in sys.argv:
    harness.open_run("r2", "standalone", {
        "schema": "grant/1", "id": "g2", "operator": "me", "project": "p", "uses": ["image_task"],
        "limits": {"calls": 1, "images": 1}, "concurrency": 1, "request_timeout_s": 60, "reconcile_s": 600, "valid_s": 86400})
print(harness.query("r2")["status"])
"""


def contents(folder: Path) -> dict[str, str]:
    """每个文件的摘要。不直接比内容：不一样时，测试框架会把整份图片和数据库逐字比出来，要等很久。"""
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.rglob("*") if path.is_file()}


class ManualTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        (self.home / PACKAGE.name).write_bytes(PACKAGE.read_bytes())
        self.env = {
            "HOME": str(self.home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8", "TMPDIR": str(self.home), "TZ": "EAST-9",
            "UV_PYTHON_INSTALL_DIR": os.environ.get("UV_PYTHON_INSTALL_DIR") or str(Path(sys.base_prefix).parent)}

    @property
    def program(self):
        return self.home / PACKAGE.stem

    @property
    def data(self):
        return self.home / ".local/state/diyu-studio"

    def shell(self, command, setup=""):
        done = subprocess.run(["bash", "-c", f"{setup}\n{command}"], cwd=self.home, env=self.env, capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout, done.stderr

    def choose(self, command, setup):
        """打开网页，选定第一版，按 Ctrl+C 关掉。"""
        page = subprocess.Popen(
            ["bash", "-c", f"{setup}\n{command}"], cwd=self.home, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            url = page.stderr.readline().rsplit("：", 1)[1].strip()
            with urllib.request.urlopen(url + "state", timeout=20) as answer:
                state = json.load(answer)
            body = json.dumps({"delivery": state["delivery"], "candidate": state["listed"][0], "chosen": True}).encode()
            urllib.request.urlopen(urllib.request.Request(url + "choose", body, {"Content-Type": "application/json"}), timeout=20).close()
        finally:
            os.killpg(page.pid, signal.SIGINT)
            page.communicate(timeout=20)
        return state["listed"][0]

    def test_every_command_in_order(self):
        out, chosen = {}, None
        for command in BLOCKS:
            if command.startswith("studio desk"):
                chosen = self.choose(command, SETUP)
                self.assertEqual(self.choose(command, SETUP), chosen)
                continue
            before = SETUP if self.program.exists() else ""
            code, told, wrong = self.shell(command, before)
            if "--fault" in command:
                self.assertNotEqual(code, 0, command)
            else:
                self.assertEqual(code, 0, f"{command}\n{told[-2000:]}\n{wrong[-2000:]}")
            out.setdefault(command, []).append(told)
            if command.startswith("rm -r") or "&& rm -r" in command:
                gone = self.data if "local/state" in command else self.program
                self.assertFalse(gone.exists())
                self.assertEqual(self.data.exists(), gone != self.data, "移除程序不能碰运行数据")
            again, retold, wrong = self.shell(command, SETUP if self.program.exists() else "")
            if command.startswith(ONCE):
                self.assertTrue(again and wrong, command)
            elif "--fault" not in command:
                self.assertEqual((again, retold), (0, told), command)

        def said(part):
            return next(told for command, told in out.items() if part in command)
        listed = json.loads(out["studio deliver --run first"][0])
        self.assertEqual([item["candidate"] for item in listed["choices"]], [chosen])
        restored = json.loads(out["studio deliver --run first"][1])
        self.assertEqual([item["candidate"] for item in restored["choices"]], [chosen], "恢复之后，选定还在")
        self.assertEqual(restored["delivery"], listed["delivery"])
        self.assertTrue(json.loads(said("resume --run second")[0])["complete"])
        self.assertIn("装了 Harness：否", said("cie_alone.py")[0])
        self.assertIn("装了 CIE：否", said("harness_alone.py")[0])
        self.assertIn("执行端一共收到 1 次", said("harness_alone.py")[0])
        self.assertEqual(json.loads(said("studio query --run first")[0])["complete"], True, "同版重装之后，原来的运行照常打开")
        self.assertEqual(
            {re.sub(r"-\d{8}-\d{6}$", "", item.name) for item in self.home.iterdir()} - {".local", ".cache", ".config"},
            {PACKAGE.name, PACKAGE.stem, "diyu-demo", "diyu-backup", "diyu-harness-backup", "diyu-before-restore"}, "没有在别处留下东西")

    def ok(self, command):
        code, told, wrong = self.shell(command, SETUP)
        self.assertEqual(code, 0, f"{command}\n{told[-2000:]}\n{wrong[-2000:]}")
        return told

    def asked(self, command):
        return json.loads(self.ok(command))

    def test_a_backup_is_always_the_latest_of_what_is_in_use(self):
        """备份、恢复、恢复后再备份，照抄同样的命令，取回的都是当时正在用的那份。换一台电脑也一样。"""
        self.shell(UNPACK)
        case = "tests/cases/two-branches"
        self.ok(f"studio plan --run second --commission {case}/commission.json --matrix {case}/matrix.json --grant {case}/grant-one-by-one.json")
        self.ok(BACKUP)
        self.ok("studio resume --run second")
        self.ok("studio revoke --run second --basis 停")
        self.wait()
        self.ok(BACKUP)
        kept, now = contents(self.data), self.asked("studio query --run second")
        self.assertTrue(now["complete"] and now["revoked"])

        code, _, wrong = self.shell(RESTORE, SETUP)
        self.assertTrue(code and "File exists" in wrong, "没有先挪开，不能盖上去")
        self.assertEqual(contents(self.data), kept)
        for _ in range(2):
            self.ok(ASIDE)
            self.ok(RESTORE)
            self.assertEqual(contents(self.data), kept)
            self.assertEqual(self.asked("studio query --run second"), now, "做完的、撤权和余量都在")
            self.wait()

        case = "tests/cases/two-chances"
        self.ok(f"studio run --run third --commission {case}/commission.json --matrix {case}/matrix.json --grant {case}/grant.json")
        kept, now = contents(self.data), self.asked("studio query --run third")
        for command in (BACKUP, ASIDE, RESTORE):
            self.ok(command)
        self.assertEqual(contents(self.data), kept, "恢复之后新做的，也在下一次备份里")
        self.assertEqual(self.asked("studio query --run third"), now)

        # 换一台电脑，本机钟点比原来那台慢 17 小时：只有交付包和最近一次的备份。
        latest = max(self.home.glob("diyu-backup-*"))
        with tempfile.TemporaryDirectory() as folder:
            self.home, self.env = Path(folder).resolve(), {**self.env, "HOME": folder, "TMPDIR": folder, "TZ": "WEST8"}
            (self.home / PACKAGE.name).write_bytes(PACKAGE.read_bytes())
            shutil.copytree(latest, self.home / latest.name)
            self.shell(UNPACK)
            self.ok(RESTORE)
            self.assertEqual(self.asked("studio query --run third"), now)
            self.ok("studio revoke --run third --basis 停")
            self.wait()
            kept = contents(self.data)
            for command in (BACKUP, ASIDE, RESTORE):
                self.ok(command)
            self.assertEqual(contents(self.data), kept, "换电脑之后新做的，也在下一次备份里")

    def wait(self):
        """备份和挪开的目录名精确到秒，等到下一秒再存下一份。"""
        time.sleep(1.1)

    def test_backing_up_what_harness_alone_made(self):
        """单独用 Harness 的数据在自己给的目录里。照说明书换掉目录和名字，同样的命令就能备份和恢复。"""
        self.shell(UNPACK)
        made = self.home / "diyu-demo/harness"
        aside, restore = (
            command.replace("~/.local/state/diyu-studio", "~/diyu-demo/harness").replace("diyu-backup", "diyu-harness-backup") for command in (ASIDE, RESTORE))
        backup = block("~/diyu-harness-backup")
        self.ok(block("harness_alone.py"))
        self.ok(backup)
        # 备份之后又登记了一次运行，才是最新的。
        program = self.home / "own.py"
        program.write_text(OWN, encoding="utf-8")
        own = f"{CHECK} && PYTHONPATH=contracts.zip:harness.zip uv run --no-cache --offline --no-project --python 3.12 python ~/own.py ~/diyu-demo/harness/data"
        self.assertEqual(self.ok(f"{own} new").strip(), "OK")
        self.wait()
        kept = contents(made)
        for command in (backup, aside, restore):
            self.ok(command)
        self.assertEqual(contents(made), kept)
        self.assertEqual(self.ok(own).strip(), "OK", "备份之后新做的也在")
        self.assertFalse(self.data.exists(), "没有碰缺省位置")

    def test_doing_again_what_was_cut_off(self):
        """断在途中没有结果的，照说明书写的那条命令再做，再执行 resume 就补齐。"""
        setup, run, resume = SETUP, block("--fault"), block("studio resume")
        (redo,) = re.findall(r"```text\n(studio redo .*?)\n```", MANUAL, re.S)
        self.shell(UNPACK)
        self.shell(run.replace("=crash", "=dead"), setup)
        code, told, _ = self.shell(resume, setup)
        self.assertEqual((code, json.loads(told)["complete"]), (1, False))
        (left,) = (item["next"] for item in json.loads(told)["positions"] if item["state"] != "received")
        named = re.fullmatch(r"可以 (R-\w+) 为前序再执行（user_request）", left)
        self.assertTrue(named, left)
        self.assertEqual(self.shell(redo.replace("R-…", named[1]), setup)[0], 0)
        code, told, _ = self.shell(resume, setup)
        self.assertEqual((code, json.loads(told)["complete"]), (0, True))

    def test_a_package_from_another_version_is_refused(self):
        """换掉其中一个包，用到它的每个包都在做任何事之前拒绝，写明该换哪个。"""
        manifest = json.loads((BUILD / "manifest.json").read_text(encoding="utf-8"))["packages"]
        self.assertEqual({name: set(item["needs"]) for name, item in manifest.items()}, {
            "contracts": set(), "cie": {"contracts"}, "harness": {"contracts"}, "studio": {"contracts", "cie", "harness"}})
        other = self.home / "other"
        for name, item in manifest.items():
            (other / name).mkdir(parents=True)
            (other / name / "__init__.py").write_text('VERSION = "0.9.0"\n', encoding="utf-8")
            for user in (key for key, found in manifest.items() if name in found["needs"]):
                paths = [str(other)] + [str(BUILD / f"{key}.zip") for key in manifest if key != name]
                done = subprocess.run(
                    [sys.executable, "-I", "-B", "-c", f"import sys; sys.path[:0] = {paths!r}; import {user}"], capture_output=True, text=True, timeout=30)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(f"只和 {name} {item['version']} 一起验过，现在装的是 0.9.0", done.stderr)
            (other / name / "__init__.py").unlink()
            (other / name).rmdir()

    def test_no_way_of_starting_takes_an_old_package(self):
        """三种用法照说明书启动，换掉任何一个包都在做事之前停下，写出是哪个文件。旧包自己不会核对版本，其余照常能用。"""
        self.shell(UNPACK)
        case = "tests/cases/two-chances"
        run = f"studio run --run r1 --commission {case}/commission.json --matrix {case}/matrix.json --grant {case}/grant.json"
        ways = {
            block("cie_alone.py"): ("contracts", "cie"), block("harness_alone.py"): ("contracts", "harness"),
            run: ("contracts", "cie", "harness", "studio")}
        for command, needed in ways.items():
            for name in {"contracts", "cie", "harness", "studio"} - set(needed):
                (self.program / f"{name}.zip").rename(self.home / f"{name}.zip")
            for name in needed:
                package = self.program / f"{name}.zip"
                good = package.read_bytes()
                with zipfile.ZipFile(package) as archive:
                    files = {item: archive.read(item).decode() for item in archive.namelist()}
                head = f"{name}/__init__.py"
                files[head] = re.sub(r"NEEDS = .*?(?=\nfrom )", "", re.sub(r'VERSION = ".*?"', 'VERSION = "0.2.0"', files[head], count=1), flags=re.S)
                self.assertNotIn("raise ImportError", files[head])
                with zipfile.ZipFile(package, "w") as archive:
                    for item, content in files.items():
                        archive.writestr(item, content)
                code, told, wrong = self.shell(command, SETUP)
                self.assertNotEqual(code, 0, f"{name}\n{command}")
                self.assertEqual(re.findall(r"^(\w+)\.zip: ", told, re.M), [name])
                self.assertNotIn("Traceback", wrong, "在启动程序之前就停下")
                self.assertFalse(self.data.exists() or (self.home / "diyu-demo").exists(), "什么都还没有做")
                package.write_bytes(good)
            self.ok(command)
            shutil.rmtree(self.home / "diyu-demo", ignore_errors=True)
            for package in self.home.glob("[chs]*.zip"):
                package.rename(self.program / package.name)

    def test_what_a_run_records_is_what_was_delivered(self):
        """运行记录里的版本和源文件摘要，与交付包的版本清单一致。"""
        self.shell(UNPACK)
        setup = SETUP
        case = "tests/cases/two-chances"
        code, _, wrong = self.shell(f"studio run --run r1 --commission {case}/commission.json --matrix {case}/matrix.json --grant {case}/grant.json", setup)
        self.assertEqual(code, 0, wrong)
        (runtime,) = json.loads(self.shell("studio trace --run r1", setup)[1])["runtimes"].values()
        manifest = json.loads((self.program / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(runtime["packages"], {
            name: {key: item[key] for key in ("version", "digest")} for name, item in manifest["packages"].items()})
        self.assertEqual({name: runtime["strategy"][name] for name in manifest["strategy"]}, manifest["strategy"])
        self.assertIn(runtime["executor"]["name"], manifest["executors"])


if __name__ == "__main__":
    unittest.main()
