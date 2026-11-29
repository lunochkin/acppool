"""A scripted ACP agent for demos: whatever it is given, it plays the same short story at a readable pace. It reads the
project, writes hello.py, asks permission to run it, runs it once you allow it, and says what it did. A message
while it waits gets a short reply. The same every time, so a recording of the board can be made again.

    the "demo" kind in examples/agentd.py
"""

import json
import sys
import threading
import time
import uuid

PACE = 1.1  # seconds between its steps
HELLO = 'import sys\n\nname = sys.argv[1] if len(sys.argv) > 1 else "acppool"\nprint(f"Hello from {name}!")\n'
LOCK = threading.Lock()
answers: dict[int, dict] = {}
answered = threading.Condition()


def out(m: dict) -> None:
    with LOCK:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **m}) + "\n")
        sys.stdout.flush()


def update(sid: str, u: dict) -> None:
    out({"method": "session/update", "params": {"sessionId": sid, "update": u}})


def say(sid: str, text: str) -> None:
    for word in text.split(" "):  # streamed, as an agent does
        update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": word + " "}})
        time.sleep(0.03)


def tool(sid: str, cid: str, name: str, kind: str, title: str, raw: dict, **end) -> None:
    update(sid, {"sessionUpdate": "tool_call", "toolCallId": cid, "title": title, "kind": kind, "status": "pending", "rawInput": raw,
                 "_meta": {"claudeCode": {"toolName": name}}})
    if end:
        time.sleep(PACE)
        update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": cid, "status": "completed", **end})


def ask(sid: str, cid: str, title: str) -> str:
    """A permission for the call, and the option chosen; it waits as long as you take."""
    rid = 5000 + int(time.time() * 1000) % 100000
    out({"id": rid, "method": "session/request_permission", "params": {"sessionId": sid, "toolCall": {"toolCallId": cid, "title": title},
         "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"}, {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]}})
    with answered:
        answered.wait_for(lambda: rid in answers)
        return (answers.pop(rid).get("outcome") or {}).get("optionId", "")


def story(rid: int, sid: str) -> None:
    say(sid, "I'll look at the project first.")
    time.sleep(PACE)
    tool(sid, "read-1", "Read", "read", "README.md", {"file_path": "README.md"}, rawOutput="# demo\n\nA tiny project to try acppool on.")
    say(sid, "There is no script yet, so I'll write one.")
    time.sleep(PACE)
    tool(sid, "write-1", "Write", "edit", "hello.py", {"file_path": "hello.py", "content": HELLO},
         content=[{"type": "diff", "path": "hello.py", "oldText": "", "newText": HELLO}])
    say(sid, "Now I'll run it to check it works.")
    time.sleep(PACE)
    tool(sid, "run-1", "Bash", "execute", "python3 hello.py", {"command": "python3 hello.py", "description": "Run the greeting"})
    if ask(sid, "run-1", "python3 hello.py") == "allow":
        time.sleep(PACE)
        update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "run-1", "status": "completed", "rawOutput": "Hello from acppool!"})
        update(sid, {"sessionUpdate": "usage_update", "used": 18200, "size": 200000})
        time.sleep(0.6)
        say(sid, "Done: **hello.py** prints a greeting, and takes a name as its argument. I ran it once with your permission; it printed `Hello from acppool!`")
    else:
        update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "run-1", "status": "failed", "rawOutput": "You did not allow it."})
        say(sid, "I wrote **hello.py** and left it unrun, as you asked.")
    out({"id": rid, "result": {"stopReason": "end_turn"}})


def reply(rid: int, sid: str) -> None:
    time.sleep(0.6)
    say(sid, "Noted. I'll keep that in mind for the next step.")
    out({"id": rid, "result": {"stopReason": "end_turn"}})


for line in sys.stdin:
    m = json.loads(line)
    method, p = m.get("method"), m.get("params") or {}
    if method == "initialize":
        out({"id": m["id"], "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": False}}})
    elif method == "session/new":
        out({"id": m["id"], "result": {"sessionId": str(uuid.uuid4())}})
    elif method in ("session/resume", "session/close", "session/set_config_option", "session/cancel"):
        if "id" in m:
            out({"id": m["id"], "result": {}})
    elif method == "session/prompt":
        text = " ".join(b.get("text", "") for b in p.get("prompt", []))
        play = reply if text.startswith("Message from") else story
        threading.Thread(target=play, args=(m["id"], p["sessionId"]), daemon=True).start()
    elif "id" in m and "result" in m:  # an answer to a permission it asked
        with answered:
            answers[m["id"]] = m["result"]
            answered.notify_all()
    elif "id" in m and method:
        out({"id": m["id"], "error": {"code": -32601, "message": f"{method}: not here"}})
