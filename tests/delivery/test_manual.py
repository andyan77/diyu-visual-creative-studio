"""只用交付包，在一个空的主目录里逐条执行使用说明里的命令，从领取走到移除。说明写错一条，这里就过不去。

每条命令都新开一个终端，相当于每次都重启。主目录是临时的，看不到代码仓库，也看不到使用者平常的数据。
"""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

BUILD = Path.cwd()
(PACKAGE,) = BUILD.glob("diyu-studio-*.zip")
MANUAL = (BUILD.parent / "使用说明.md").read_text(encoding="utf-8")
# 要联网下载 Python，检查时已经有了。
SKIPPED = "uv python install"


class ManualTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        (self.home / PACKAGE.name).write_bytes(PACKAGE.read_bytes())
        self.env = {
            "HOME": str(self.home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8", "TMPDIR": str(self.home),
            "UV_PYTHON_INSTALL_DIR": os.environ.get("UV_PYTHON_INSTALL_DIR") or str(Path(sys.base_prefix).parent)}
        self.program = self.home / PACKAGE.stem
        self.data = self.home / ".local/state/diyu-studio"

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
        commands = [block for block in re.findall(r"```bash\n(.*?)\n```", MANUAL, re.S) if SKIPPED not in block]
        (setup,) = (block for block in commands if "studio()" in block)
        out, chosen = {}, None
        for command in commands:
            if command.startswith("studio desk"):
                chosen = self.choose(command, setup)
                continue
            before = setup if self.program.exists() else ""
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

        def said(part):
            return next(told for command, told in out.items() if part in command)
        listed = json.loads(out["studio deliver --run first"][0])
        self.assertEqual([item["candidate"] for item in listed["choices"]], [chosen])
        restored = json.loads(said("--home ~/diyu-restored")[0])
        self.assertEqual([item["candidate"] for item in restored["choices"]], [chosen], "在别处恢复，选定还在")
        self.assertEqual(restored["delivery"], listed["delivery"])
        self.assertTrue(json.loads(said("resume --run second")[0])["complete"])
        self.assertIn("装了 Harness：否", said("cie_alone.py")[0])
        self.assertIn("装了 CIE：否", said("harness_alone.py")[0])
        self.assertIn("执行端一共收到 1 次", said("harness_alone.py")[0])
        self.assertEqual(json.loads(said("studio query --run first")[0])["complete"], True, "同版重装之后，原来的运行照常打开")
        self.assertEqual(
            {item.name for item in self.home.iterdir()} - {".local", ".cache", ".config"},
            {PACKAGE.name, PACKAGE.stem, "diyu-demo", "diyu-backup", "diyu-restored"}, "没有在别处留下东西")

    def test_doing_again_what_was_cut_off(self):
        """断在途中没有结果的，照说明书写的那条命令再做，再执行 resume 就补齐。"""
        blocks = re.findall(r"```(?:bash|text)\n(.*?)\n```", MANUAL, re.S)
        setup, run, resume, redo = (next(block for block in blocks if part in block) for part in ("studio()", "--fault", "studio resume", "studio redo"))
        self.shell(next(block for block in blocks if "zipfile -e" in block))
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

    def test_what_a_run_records_is_what_was_delivered(self):
        """运行记录里的版本和源文件摘要，与交付包的版本清单一致。"""
        for command in re.findall(r"```bash\n(.*?)\n```", MANUAL, re.S):
            if "zipfile -e" in command:
                self.shell(command)
                break
        (setup,) = (block for block in re.findall(r"```bash\n(.*?)\n```", MANUAL, re.S) if "studio()" in block)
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
