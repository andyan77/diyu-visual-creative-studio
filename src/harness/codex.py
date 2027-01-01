"""Codex 适配端：把一笔请求交给本机的 codex app-server，取回文字和图片。

每笔请求用一个独立进程，只经标准输入输出通信。标准输入一关它就退出，所以调用方中断时它也随之停止。
进程从启动起就持有 alive 文件的锁，由它启动的子进程一并持有。锁放开即证明这次执行已全部退出，不靠进程号判断。
结果一律由新进程按会话记录读取，正常结束、被要求停止和重启恢复走同一条路。

服务端正在处理的那一次请求是否随之停止、是否计费，Codex 没有说明，所以停止只返回 stopped，费用按预留上界计。
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import queue
import signal
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from contracts.codec import dump, parse, text_digest
from contracts.execution import Capabilities, ImageLimits, Outbound, Receipt, ReturnedImage

from harness.store import in_repository

# 与执行一项写定的任务无关的功能全部关掉：执行命令、读取其他文件、插件、联网、浏览器、派生代理、后台进程和跨任务记忆。
# 记忆默认就是关的，这里防的是专用目录里被打开过：那会把旧任务的内容带给专家，还会另发请求去写记忆。
OFF = (
    "shell_tool", "unified_exec", "shell_snapshot", "view_image", "sleep_tool", "apps", "plugins", "remote_plugin",
    "plugin_sharing", "tool_suggest", "hooks", "goals", "multi_agent", "browser_use", "browser_use_external",
    "browser_use_full_cdp_access", "in_app_browser", "computer_use", "skill_mcp_dependency_install",
    "workspace_dependencies", "daemon_auto_start", "memories",
)
SETTINGS = (
    "web_search=\"disabled\"", "agents.enabled=false", "skills.bundled.enabled=false", "skills.include_instructions=false",
    "include_environment_context=false", "include_permissions_instructions=false", "project_doc_max_bytes=0", "analytics.enabled=false",
)
# 只传运行和联网所需的环境变量。密钥类变量不传，以免改按 API 计费。
PASSED = ("PATH", "LANG", "LC_ALL", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
ANSWER_S, STOP_S = 20, 3


# app-server 收不下时的错误代码（Server overloaded; retry later），和 HTTP 的限流代码。
OVERLOADED = (-32001, 429)


class CodexError(Exception):
    """Codex 明确拒绝了一次调用。limited 是它报的错误代码属于过载或限流，不看文字。"""

    def __init__(self, error: dict):
        super().__init__(error.get("message"))
        self.limited = error.get("code") in OVERLOADED


class _Stopped(Exception):
    """发出之前已要求停止。"""


class CodexExecutor:
    name = "codex"
    # 长边 6000、一万个 32×32 小块以内才原样提交，再大会被缩小。面积上限按边缘不足一块的情形留了余量。
    # 要出图时最多 6 张：生图工具一次调用最多带 5 张参考图，由模型从中挑，6 张实测可行。
    capabilities = Capabilities(idempotent=False, lookup=True, cancel=True, images=ImageLimits(20, 6, 6000, 9_800_000))

    def __init__(self, folder: str | Path, codex_home: str | Path, model: str | None = None, command: tuple[str, ...] = ("codex",)):
        """folder 存放各请求的运行目录。codex_home 是专供本执行端使用、已由本人登录的 CODEX_HOME。都须在代码仓库外。"""
        self.folder, self.home = Path(folder).resolve(), Path(codex_home).resolve()
        self.model, self.command = model, command
        self.settings = {"model": model or "没有指定，由 Codex 决定"}

    # 执行

    def send(self, request: Outbound, timeout_s: float, accepting) -> Receipt:
        deadline = time.monotonic() + timeout_s
        spot = self.folder / request.request_id
        if self._record(spot).get("accepted"):
            found = self.lookup(request.request_id)
            if not found:
                raise ConnectionError("这个请求号已经受理过，结果还查不清，不再发送")
            return found
        problem = self._unfit()
        if not problem and not self._gone(spot, STOP_S):
            problem = "上一次启动的 Codex 还没有退出"
        if problem:
            return Receipt("not_accepted", reason=problem)
        (spot / "work").mkdir(parents=True, exist_ok=True)
        self._save(spot / "record.json", {"accepted": False})
        inputs = [{"type": "text", "text": request.text}]
        for number, image in enumerate(request.images, 1):
            copy = spot / f"image-{number}.{image.media_type.split('/')[1]}"
            copy.write_bytes(Path(image.path).read_bytes())
            inputs.append({"type": "localImage", "path": str(copy), "detail": "original"})
        with self._serve(spot, bool(request.returns.images), hold=True) as app:
            try:
                started = app.call("thread/start", {
                    "cwd": str(spot / "work"), "approvalPolicy": "never", "sandbox": "read-only",
                    "developerInstructions": instructions(request), **({"model": self.model} if self.model else {}),
                })
            except CodexError as error:
                return Receipt("not_accepted", reason=f"Codex 没有开始会话：{error}", limited=error.limited)
            if started.get("instructionSources"):
                return Receipt("not_accepted", reason="CODEX_HOME 里有额外的指令文件，请改用干净的目录")
            record = {
                "thread": started["thread"]["id"], "rollout": started["thread"].get("path"), "model": started.get("model"),
                "version": started["thread"].get("cliVersion"), "returns": dump(request.returns), "accepted": False,
            }
            self._save(spot / "record.json", record)
            try:
                with accepting():
                    if (spot / "stop").exists():
                        raise _Stopped
                    self._save(spot / "record.json", {**record, "accepted": True})
                    turn = app.post("turn/start", {
                        "threadId": record["thread"], "clientUserMessageId": request.request_id, "input": inputs,
                        "outputSchema": schema(request),
                    })
            except _Stopped:
                return Receipt("cancelled", reason="发出之前已要求停止")
            ended = app.wait(
                lambda m: m.get("method") == "turn/completed" or (m.get("id") == turn and "error" in m),
                lambda: (spot / "stop").exists() or time.monotonic() > deadline + 1,
            )
            if ended and "error" in ended and CodexError(ended["error"]).limited:
                # 明确说收不下，这一回合没有开始，也没有动过额度。退回没有受理，过一阵用原来的身份再发。
                self._save(spot / "record.json", {"accepted": False})
                return Receipt("not_accepted", reason=f"Codex 没有开始这一回合：{ended['error'].get('message')}", limited=True)
            if ended and "error" in ended:
                self._save(spot / "record.json", {**record, "accepted": True, "note": str(ended["error"].get("message"))})
        found = self.lookup(request.request_id)
        if not found:
            raise ConnectionError("Codex 进程还没有全部退出，结果不明")
        return found

    def lookup(self, request_id: str) -> Receipt | None:
        spot = self.folder / request_id
        record = self._record(spot)
        if not record or self._alive(spot):
            return None
        if not record["accepted"]:
            return Receipt("cancelled" if (spot / "stop").exists() else "not_accepted", reason="没有发出")
        if (spot / "receipt.json").exists():
            return parse(Receipt, json.loads((spot / "receipt.json").read_text(encoding="utf-8")))
        with self._serve(spot, False) as app:
            try:
                turns = app.call("thread/turns/list", {"threadId": record["thread"], "itemsView": "full"})["data"]
            except CodexError as error:
                turns, record = [], {"note": f"读不到会话记录：{error}", **record}
        mine = [turn for turn in turns if any(
            item["type"] == "userMessage" and item.get("clientId") == request_id for item in turn["items"])]
        receipt = self._report(record, mine[0] if mine else None)
        self._save(spot / "receipt.json", dump(receipt))
        return receipt

    def cancel(self, request_id: str) -> Receipt | None:
        """留下停止标记，由发送的一方关掉自己的进程。发送方已不在时，它的 Codex 进程也已随之退出。"""
        spot = self.folder / request_id
        if not self.folder.exists():
            return None
        spot.mkdir(exist_ok=True)
        (spot / "stop").touch()
        self._gone(spot, STOP_S + 1)
        found = self.lookup(request_id)
        return found if found and found.outcome in ("cancelled", "stopped") else None

    # 读取结果

    def _report(self, record: dict, turn: dict | None) -> Receipt:
        """把一个已经结束的回合写成回执。"""
        if not turn:
            return Receipt("stopped", reason=record.get("note") or "执行已停止，没有留下回合记录")
        contract, items = record["returns"], turn["items"]
        host = {name: record[name] for name in ("model", "version") if record.get(name)} or None
        said = [item for item in items if item["type"] == "agentMessage" and item.get("phase") != "commentary"]
        raw = said[-1]["text"] if said else None
        drawn = [item for item in items if item["type"] == "imageGeneration"]
        owner = owners(raw)
        # 只约定一项时，没写明归属的图都属于它。
        alone = 0 if contract["items"] == 1 and not owner else None
        images = tuple(
            ReturnedImage(item["savedPath"], owner.get(Path(item["savedPath"]).name, alone)) for item in drawn if item.get("savedPath"))
        received = self._received(record.get("rollout"))
        reasons = [(turn.get("error") or {}).get("message")] + [
            f"出图没有成功：{(item.get('failure') or {}).get('type') or item.get('status')}" for item in drawn if not item.get("savedPath")]
        outcome = {"completed": "completed", "failed": "failed"}.get(turn["status"], "stopped")
        # 没有出成图的次数单独计量，不算收到的图。
        failed = len(drawn) - len(images)
        metered = {**(received["metered"] or {}), **({"failed_images": failed} if failed else {})} or None
        return Receipt(
            outcome, raw, {"images": len(images)} if drawn or contract.get("images") else None, metered,
            received["text"], "。".join(filter(None, reasons)) or None, images, received["images"], host)

    def _received(self, rollout: str | None) -> dict:
        """从会话记录读出实际提交的文字、图片和用量。格式不是公开约定，读不出就留空，不影响取回结果。"""
        found = {"text": None, "images": None, "metered": None}
        try:
            for line in Path(rollout).read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                body = entry.get("payload") or {}
                if entry.get("type") == "response_item" and body.get("type") == "message" and body.get("role") == "user":
                    parts = body["content"]
                    found["text"] = text_digest(parts[0]["text"])
                    found["images"] = tuple(
                        hashlib.sha256(base64.b64decode(part["image_url"].split(",", 1)[1])).hexdigest()
                        for part in parts if part["type"] == "input_image")
                if body.get("type") == "token_count" and body.get("info"):
                    found["metered"] = {k: v for k, v in body["info"]["total_token_usage"].items() if isinstance(v, int)}
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
        return found

    # 进程与文件

    def _unfit(self) -> str | None:
        """发送前核运行环境，不合要求的返回原因。"""
        if self.home == (Path.home() / ".codex").resolve() or not self.home.is_dir():
            return "CODEX_HOME 须是专用的目录，先建好并登录，不能用日常使用的 ~/.codex"
        if in_repository(self.folder, self.home):
            return "CODEX_HOME 和运行目录都须在代码仓库外"
        try:
            state = subprocess.run(
                [*self.command, "login", "status"], env=self._env(self.home), capture_output=True, text=True, timeout=ANSWER_S)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"Codex 无法运行：{error}"
        if "ChatGPT" not in state.stdout + state.stderr:
            return "专用的 CODEX_HOME 没有用 ChatGPT 账号登录。用 API key 登录不提供出图，且另行计费，不使用"
        return None

    def _env(self, home: Path) -> dict[str, str]:
        names = {*PASSED, *(name.lower() for name in PASSED if name.endswith("PROXY"))}
        return {**{k: v for k, v in os.environ.items() if k in names}, "HOME": str(home), "CODEX_HOME": str(self.home)}

    @contextmanager
    def _serve(self, spot: Path, draws: bool, hold: bool = False):
        off = OFF if draws else (*OFF, "image_generation")
        command = [*self.command, "app-server", *(f"--disable={name}" for name in off), *(f"-c{line}" for line in SETTINGS)]
        with open(spot / "alive", "a") as lock, open(spot / "stderr.txt", "a") as errors:
            if hold:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8",
                env=self._env(spot), cwd=spot / "work", start_new_session=True, pass_fds=(lock.fileno(),) if hold else ())
        app = _App(process)
        try:
            app.call("initialize", {"clientInfo": {"name": "diyu_harness", "version": "1"}})
            app.write({"method": "initialized"})
            yield app
        finally:
            app.close()

    @staticmethod
    def _alive(spot: Path) -> bool:
        """执行进程或它的子进程是否还在。"""
        try:
            with open(spot / "alive") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except FileNotFoundError:
            return False
        except BlockingIOError:
            return True
        return False

    def _gone(self, spot: Path, wait_s: float) -> bool:
        """等执行进程全部退出，最多等 wait_s 秒。"""
        end = time.monotonic() + wait_s
        while self._alive(spot):
            if time.monotonic() >= end:
                return False
            time.sleep(0.05)
        return True

    @staticmethod
    def _record(spot: Path) -> dict:
        try:
            return json.loads((spot / "record.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    @staticmethod
    def _save(path: Path, value) -> None:
        draft = path.with_name(f".{uuid.uuid4().hex}")
        with open(draft, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=1)
            file.flush()
            os.fsync(file.fileno())
        os.replace(draft, path)


class _App:
    """与一个 app-server 进程逐行收发 JSON。"""

    def __init__(self, process: subprocess.Popen):
        self.process, self.inbox, self.last = process, queue.Queue(), 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stdout:
            try:
                self.inbox.put(json.loads(line))
            except ValueError:
                continue
        self.inbox.put(None)

    def write(self, message: dict) -> None:
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def post(self, method: str, params: dict) -> int:
        self.last += 1
        self.write({"id": self.last, "method": method, "params": params})
        return self.last

    def call(self, method: str, params: dict) -> dict:
        sent, end = self.post(method, params), time.monotonic() + ANSWER_S
        answer = self.wait(lambda m: m.get("id") == sent and "method" not in m, lambda: time.monotonic() > end)
        if answer is None:
            raise ConnectionError(f"Codex 没有回答 {method}")
        if "error" in answer:
            raise CodexError(answer["error"])
        return answer["result"]

    def wait(self, wanted, give_up) -> dict | None:
        """等到想要的消息。进程退出或 give_up 成立时返回 None。对方的反问一律答复不支持，以免互相等待。"""
        while not give_up():
            try:
                message = self.inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            if message is None:
                return None
            if wanted(message):
                return message
            if "method" in message and "id" in message:
                self.write({"id": message["id"], "error": {"code": -32601, "message": "不支持"}})
        return None

    def close(self) -> None:
        """关掉标准输入请它退出，到时不退就结束整个进程组。"""
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(STOP_S / 2)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait()


def instructions(request: Outbound) -> str:
    """任务全文原样放在用户消息里，这里只写怎样交回。"""
    items = request.returns.items
    lines = [
        "你在执行一项已经写定的任务。用户消息里的文字和图片是全部依据，图片按 [Image #1]、[Image #2] 的次序，就是任务所说的第几张。",
        "不要提问，不要读取其他文件，不要联网。",
        f"最终只返回给定结构的 JSON。items 就是任务要求返回的列表，恰好 {items} 项。",
    ]
    if request.returns.images:
        # 与真实实测时用的说明逐字相同，改动后须重新实测。
        lines += [
            f"每项用生图工具出 1 张图，一次调用出一张，合计 {items} 张，不多出。需要参考图时，传入用户消息里给出的本地路径。"
            "一次调用最多带 5 张参考图，照着改的那张必带。",
            "每项的 images 写它自己那几张图的文件名，取自生图工具返回的保存路径（output_hint）。某张没有出成就不写，不重试，也不用别的图代替。",
        ]
    else:
        # 真实试跑时，委托写“几个方案”，专家把三份写进了一项。
        lines.append(f"每项只写一份，不要把几份并进一项。任务全文提到更多份时，这次只交 {items} 份，其余的由别的任务交。")
    return "\n".join(lines)


def schema(request: Outbound) -> dict:
    """最终回答的结构。结构化输出要求最外层是对象，所以列表放在 items 里。"""
    texts = {"type": "array", "items": {"type": "string"}}
    fields = {name: {"anyOf": [{"type": "string"}, texts]} for name in request.returns.fields}
    if request.returns.images:
        fields["images"] = texts

    def closed(properties: dict) -> dict:
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    return closed({"items": {"type": "array", "items": closed(fields)}})


def owners(raw: str | None) -> dict[str, int | None]:
    """最终回答写明的归属：图片文件名 → 第几项。一项写了几张，或一张写给了几项，都说不清属于谁，记为空，不猜。"""
    try:
        claims = [{Path(name).name for name in item["images"]} for item in json.loads(raw)["items"]]
    except (ValueError, KeyError, TypeError):
        return {}
    named = [name for names in claims for name in names]
    return {
        name: index if len(names) == 1 and named.count(name) == 1 else None
        for index, names in enumerate(claims) for name in names}
