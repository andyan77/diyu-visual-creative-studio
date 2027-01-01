"""按 codex 0.177.4 的真实报文写的替身，供没有安装 Codex 的环境测试适配端。不联网，不含模型。

CODEX_HOME 下的 plan.json 规定这一回合怎样进行，turns.jsonl 记下实际收到的每个回合。
"""

import base64
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HOME = Path(os.environ["CODEX_HOME"])
PLAN = {"text": "", "images": [], "delay": 0, "status": "completed", "error": None, "shrink": False, "linger": 0, "reject": None, "code": -32600, "log": True,
        **(json.loads((HOME / "plan.json").read_text()) if (HOME / "plan.json").exists() else {})}
LOCK = threading.Lock()


def say(message):
    with LOCK:
        print(json.dumps(message), flush=True)


def keep(session, done):
    """整份换上。主线程随时可能因标准输入关闭而退出，直接改写会留下半份记录。"""
    draft = session.with_suffix(".draft")
    draft.write_text(json.dumps(done))
    os.replace(draft, session)


def turn(params, thread):
    session = HOME / "sessions" / f"{thread}.json"
    done = {"id": "turn-1", "status": "interrupted", "error": None, "items": [
        {"type": "userMessage", "id": "u", "clientId": params["clientUserMessageId"], "content": params["input"]}]}
    keep(session, done)
    parts = [{"type": "input_text", "text": params["input"][0]["text"]}]
    for number, item in enumerate(params["input"][1:], 1):
        data = Path(item["path"]).read_bytes()[: -1 if PLAN["shrink"] else None]
        parts += [{"type": "input_text", "text": f"<image name=[Image #{number}] path=\"{item['path']}\">"},
                  {"type": "input_image", "image_url": "data:image/png;base64," + base64.b64encode(data).decode(), "detail": item["detail"]},
                  {"type": "input_text", "text": "</image>"}]
    lines = [{"type": "response_item", "payload": {"type": "message", "role": "user", "content": parts}},
             {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 8}}}}]
    if PLAN["log"]:
        (HOME / "sessions" / f"{thread}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    for number, data in enumerate(PLAN["images"], 1):
        folder = HOME / "generated_images" / thread
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"call_{number}.png").write_bytes(base64.b64decode(data))
        done["items"].append({"type": "imageGeneration", "id": f"call_{number}", "status": "completed", "savedPath": str(folder / f"call_{number}.png")})
        keep(session, done)
    if PLAN["linger"]:
        subprocess.Popen(["sleep", str(PLAN["linger"])], close_fds=False)
    time.sleep(PLAN["delay"])
    if PLAN["error"] == "image":
        done["items"].append({"type": "imageGeneration", "id": "x", "status": "failed", "savedPath": None, "failure": {"type": "usageLimitExceeded"}})
    elif PLAN["error"]:
        done["error"] = {"message": PLAN["error"]}
    done["items"] += [{"type": "agentMessage", "id": "c", "phase": "commentary", "text": "开始"},
                      {"type": "agentMessage", "id": "a", "phase": "final_answer", "text": PLAN["text"]}]
    done["status"] = PLAN["status"]
    keep(session, done)
    say({"method": "turn/completed", "params": {"threadId": thread, "turn": {**done, "items": []}}})


def main():
    if sys.argv[1:] == ["login", "status"]:
        auth = (HOME / "auth.json").read_text() if (HOME / "auth.json").exists() else ""
        print({"chatgpt": "Logged in using ChatGPT", "api": "Logged in using an API key"}.get(auth, "Not logged in"), file=sys.stderr)
        return 0 if auth else 1
    (HOME / "sessions").mkdir(exist_ok=True)
    for line in sys.stdin:
        asked = json.loads(line)
        method, params = asked["method"], asked.get("params", {})
        if method == "initialize":
            say({"id": asked["id"], "result": {"userAgent": "fake"}})
        if method == "thread/start":
            say({"id": 900, "method": "item/tool/call", "params": {}})
            assert json.loads(sys.stdin.readline())["error"], "反问须答复不支持"
            thread = uuid.uuid4().hex
            say({"id": asked["id"], "result": {
                "thread": {"id": thread, "path": str(HOME / "sessions" / f"{thread}.jsonl"), "cliVersion": "0.177.4"},
                "model": "fake", "instructionSources": [str(p) for p in HOME.glob("AGENTS.md")]}})
        if method == "turn/start":
            with open(HOME / "turns.jsonl", "a") as log:
                log.write(json.dumps({"params": params, "argv": sys.argv[1:], "env": sorted(os.environ)}) + "\n")
            if PLAN["reject"]:
                say({"id": asked["id"], "error": {"code": PLAN["code"], "message": PLAN["reject"]}})
                continue
            say({"id": asked["id"], "result": {"turn": {"id": "turn-1", "status": "inProgress", "items": []}}})
            threading.Thread(target=turn, args=(params, params["threadId"]), daemon=True).start()
        if method == "thread/turns/list":
            session = HOME / "sessions" / f"{params['threadId']}.json"
            say({"id": asked["id"], "result": {"data": [json.loads(session.read_text())]}} if session.exists() else
                {"id": asked["id"], "error": {"code": -32600, "message": "thread not found"}})
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
