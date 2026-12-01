"""An ACP agent in miniature, for the tests: "slow" waits for a steer or a cancel, "ask" asks a permission, "die"
exits, "env NAME" says a variable of its environment, "odd" sends an update in a shape of its own before its echo, "options" says the session's config options (the value "bad" is refused; a model, grouped, and its effort are
offered, the model's switch resetting the effort), a steer "late" finds its turn over; with --load-only it loads a session, replaying it, and cannot resume one; anything else is echoed, with a tool
call and the usage the adapter reports."""
import json, os, sys
def out(m): sys.stdout.write(json.dumps({"jsonrpc": "2.0", **m}) + "\n"); sys.stdout.flush()
def chunk(sid, text): out({"method": "session/update", "params": {"sessionId": sid, "update": {
    "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}}})
def end(rid, stop="end_turn"): out({"id": rid, "result": {"stopReason": stop, "usage": {"totalTokens": 7}}})
n, slow, asking, spent, options = 0, None, None, 0.0, {}
def offered(sid):
    cur = {"model": "auto", "effort": "medium", **options.get(sid, {})}
    return [{"id": "model", "name": "Model", "type": "select", "currentValue": cur["model"], "options": [{"value": "auto", "name": "Auto"},
             {"group": "more", "name": "More", "options": [{"value": "big", "name": "Big", "description": "slow"}, {"value": "small", "name": "Small"}]}]},
            {"id": "effort", "name": "Effort", "type": "select", "currentValue": cur["effort"], "options": [{"value": v, "name": v} for v in ("low", "medium", "high")]}]
LOAD_ONLY = "--load-only" in sys.argv  # an agent that cannot resume a session, only load it
for line in sys.stdin:
    m = json.loads(line); method, p = m.get("method"), m.get("params") or {}
    if method == "initialize": out({"id": m["id"], "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
    elif method == "session/new": n += 1; out({"id": m["id"], "result": {"sessionId": f"s{os.getpid()}-{n}", "configOptions": offered(f"s{os.getpid()}-{n}")}})
    elif method == "session/resume" and LOAD_ONLY: out({"id": m["id"], "error": {"code": -32601, "message": "Method not found"}})
    elif method == "session/load":
        out({"method": "session/update", "params": {"sessionId": p["sessionId"], "update": {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "old"}}}})
        chunk(p["sessionId"], "replayed")
        out({"method": "session/update", "params": {"sessionId": p["sessionId"], "update": {"sessionUpdate": "usage_update", "used": 9, "size": 100}}})
        out({"id": m["id"], "result": {}})
    elif method == "session/resume" and p.get("sessionId") == "lost": out({"id": m["id"], "error": {"code": -32603, "message": "no transcript"}})
    elif method in ("session/resume", "session/close"): out({"id": m["id"], "result": {}})
    elif method == "session/set_config_option":
        if p["value"] == "bad": out({"id": m["id"], "error": {"code": -32602, "message": "no such value"}})
        else:
            kept = {k: v for k, v in options.get(p["sessionId"], {}).items() if not (p["configId"] == "model" and k == "effort")}
            options[p["sessionId"]] = {**kept, p["configId"]: p["value"]}
            out({"id": m["id"], "result": {"configOptions": offered(p["sessionId"])}})
    elif method == "session/prompt":
        sid, text = p["sessionId"], p["prompt"][0]["text"]
        if text == "die": sys.exit(3)
        if text == "options": chunk(sid, json.dumps(options.get(sid, {}))); end(m["id"]); continue
        if text.startswith("env "): chunk(sid, os.environ.get(text[4:], "-")); end(m["id"]); continue
        if text == "odd": out({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": ["x"]}}})
        if text == "slow": slow = (m["id"], sid)
        elif text in ("ask", "ask twice"):
            pending = {1000, 1001} if text == "ask twice" else {1000}
            asking = (m["id"], sid, pending, text == "ask twice")
            for rid in sorted(pending):
                out({"id": rid, "method": "session/request_permission", "params": {"sessionId": sid,
                     "toolCall": {"toolCallId": f"t{rid-991}", "title": "Run x"},
                     "options": [{"optionId": "yes", "name": "Allow", "kind": "allow_once"}, {"optionId": "no", "name": "Deny", "kind": "reject_once"}]}})
        else:
            out({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Read a", "kind": "read", "status": "pending"}}})
            out({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}}})
            spent += 0.25  # the session's cost so far, as Claude's adapter reports it
            out({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "used": 5, "size": 100,
                 "cost": {"amount": spent, "currency": "USD"},
                 "_meta": {"_claude/rateLimit": {"rateLimitType": "five_hour", "status": "allowed"}}}}})
            chunk(sid, "echo:"); chunk(sid, text); end(m["id"])
    elif method == "_session/steering" and p["prompt"][0]["text"] == "late" and (p.get("_meta") or {}).get("steering", {}).get("idleBehavior") == "promptRequired":
        out({"id": m["id"], "result": {"outcome": "promptRequired", "reason": "noRunningTurn"}})
    elif method == "_session/steering":
        out({"id": m["id"], "result": {"outcome": "injected"}})
        if slow: chunk(slow[1], "steered:" + p["prompt"][0]["text"]); end(slow[0]); slow = None
    elif method == "_x.ai/interject" and p.get("text") == "late":
        out({"id": m["id"], "result": {"status": "notQueued", "reason": "noRunningTurn"}})
    elif method == "_x.ai/interject":
        out({"id": m["id"], "result": {"status": "queued"}})
        if slow: chunk(slow[1], "steered:" + p.get("text", "")); end(slow[0]); slow = None
    elif method == "session/cancel" and slow: end(slow[0], "cancelled"); slow = None
    elif asking and m.get("id") in asking[2]:
        asking[2].remove(m["id"])
        label = f"{m['id']}:" if asking[3] else "allowed:"
        chunk(asking[1], label + m["result"]["outcome"].get("optionId", "-"))
        if not asking[2]:
            end(asking[0])
            asking = None
