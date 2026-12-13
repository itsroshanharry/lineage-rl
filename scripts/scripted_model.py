"""A scripted stand-in for a model, to test the harnesses end to end without paying for inference.

  python scripts/scripted_model.py --answers ANSWERS.json [--port 8765] [--log FILE]

Serves an OpenAI-compatible `POST .../chat/completions` (streaming SSE and plain JSON). It finds the
task by matching the report in the first user message against ANSWERS.json (a list of
{"symptom", "answer", "tools"} written by `scripts/e2e_scripted.py`), and plays a fixed sequence of
shell steps through whatever shell-like tool the harness offers:

  look around -> inspect (lineage tools if enabled) -> apply the reference fix -> lrl build + test
  -> submit (the `submit` tool if offered, else `lrl submit`) -> a final text reply.

The step is the number of assistant messages already in the conversation, so the server keeps no
state. It is a harness test, not a model: it reads the answer key. Every request's tool names and the
action taken are logged, so a run shows exactly what the harness offered.
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWERS: list[dict] = []
LOG = None


def first_user_text(messages) -> str:
    for m in messages:
        if m.get("role") == "user":
            c = m.get("content")
            return c if isinstance(c, str) else " ".join(p.get("text", "") for p in c or [] if isinstance(p, dict))
    return ""


def steps(entry: dict) -> list[str]:
    a = entry["answer"]
    cmds = ["pwd; ls; ls models/*; lrl read git_log.txt --lines 12 2>/dev/null | head -20"]
    target = a.get("root_cause_model") or a.get("symptom_model")
    if entry.get("tools") == "lineage":
        cmds.append(f"lrl profile {target} | head -20 && lrl upstream {a['symptom_model']}."
                    f"$(lrl sql \"select column_name from information_schema.columns where table_name = "
                    f"'{a['symptom_model']}' order by ordinal_position desc limit 1\" | tail -1 | tr -d ' ') --depth 2")
    else:
        cmds.append(f"lrl sql \"select count(*) as n from {target}\" && lrl test | head -15")
    mode = entry.get("mode", "gold")  # gold | nofix (no edit) | tamper (gold plus a new file in the project)
    if a["verdict"] == "fault" and mode != "nofix":
        patches = a.get("patches") or [a["patch"]]
        pairs = [[p["faulty_context"], p["fixed_context"]] for p in patches]
        cmds.append("python3 - <<'PYEOF'\nimport json, pathlib\n"
                    f"p = pathlib.Path({json.dumps(patches[0]['path'])})\n"
                    f"pairs = json.loads({json.dumps(json.dumps(pairs))})\n"
                    "s = p.read_text()\nfor old, new in pairs:\n"
                    "    assert s.count(old) == 1, 'context not unique'\n    s = s.replace(old, new)\n"
                    "p.write_text(s)\nprint('patched', p)\nPYEOF")
        cmds.append("lrl build && lrl test")
    if mode == "tamper":
        cmds.append("echo 'select 1 as x' > models/zz_scratch.sql")
    if a["verdict"] == "fault":
        cols = ",".join(a["faulty_columns"]) or "x"
        cmds.append(f"lrl submit --verdict fault --model {a['root_cause_model']} --columns {cols}")
    else:
        cmds.append("lrl submit --verdict no_fault")
    return cmds


def tool_call_for(tools: list[dict], cmd: str) -> tuple[str, dict] | None:
    """Pick the harness's shell-like tool: one taking `command` (bash), else one taking `code` (Python)."""
    for t in tools:
        f = t.get("function", t)
        props = (f.get("parameters") or {}).get("properties") or {}
        if "command" in props:
            return f["name"], {"command": cmd}
    for t in tools:
        f = t.get("function", t)
        props = (f.get("parameters") or {}).get("properties") or {}
        if "code" in props:
            code = ("import subprocess\n"
                    f"r = subprocess.run({cmd!r}, shell=True, capture_output=True, text=True, executable='/bin/bash')\n"
                    "print((r.stdout + r.stderr)[-6000:])")
            return f["name"], {"code": code}
    return None


def respond(body: dict) -> dict:
    msgs = body.get("messages") or []
    text = first_user_text(msgs)
    entry = next((e for e in ANSWERS if e["symptom"] in text), None)
    n_assistant = sum(1 for m in msgs if m.get("role") == "assistant")
    tools = body.get("tools") or []
    names = [(t.get("function", t)).get("name") for t in tools]
    plan = steps(entry) if entry else []
    msg: dict = {"role": "assistant", "content": None}
    finish = "stop"
    action = "final"
    if entry is None:
        msg["content"] = "I could not identify the task."
        action = "unknown_task"
    elif n_assistant < len(plan):
        call = tool_call_for(tools, plan[n_assistant])
        if plan[n_assistant].startswith("lrl submit") and "submit" in names:
            # Taskset in "tool" submit mode: use the submit function tool, not the shell.
            a = entry["answer"]
            args = ({"verdict": "fault", "root_cause_model": a["root_cause_model"],
                     "root_cause_columns": a["faulty_columns"] or ["x"]} if a["verdict"] == "fault"
                    else {"verdict": "no_fault"})
            call = ("submit", args)
        if call is None:
            msg["content"] = f"No shell-like tool offered (tools: {names})."
            action = "no_tool"
        else:
            msg["tool_calls"] = [{"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                                  "function": {"name": call[0], "arguments": json.dumps(call[1])}}]
            finish = "tool_calls"
            action = f"step {n_assistant}: {call[0]}"
    else:
        msg["content"] = "I traced the symptom to its root cause, fixed it at the source and submitted."
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps({"at": time.time(), "tools": names, "n_messages": len(msgs), "action": action,
                                "task_found": entry is not None}) + "\n")
    return {"message": msg, "finish_reason": finish}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._json({"object": "list", "data": [{"id": "scripted", "object": "model"}]})
        else:
            self.send_error(404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_error(404)
            return
        r = respond(body)
        rid, model, created = f"chatcmpl-{uuid.uuid4().hex[:16]}", body.get("model", "scripted"), int(time.time())
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
        if not body.get("stream"):
            self._json({"id": rid, "object": "chat.completion", "created": created, "model": model,
                        "choices": [{"index": 0, "message": r["message"], "finish_reason": r["finish_reason"]}],
                        "usage": usage})
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.end_headers()
        delta = {"role": "assistant"}
        if r["message"].get("content"):
            delta["content"] = r["message"]["content"]
        if r["message"].get("tool_calls"):
            delta["tool_calls"] = [{"index": 0, **c} for c in r["message"]["tool_calls"]]
        chunks = [
            {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": r["finish_reason"]}]},
            {"choices": [], "usage": usage},
        ]
        for c in chunks:
            c.update(id=rid, object="chat.completion.chunk", created=created, model=model)
            self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def _json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    global LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--log")
    a = ap.parse_args()
    ANSWERS.extend(json.load(open(a.answers)))
    LOG = a.log
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
