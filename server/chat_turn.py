"""One private Codex conversation per local systemd socket connection."""
import json
import re
import subprocess
import sys
SLC_SOCKET = "/var/lib/yagpt/.local/share/slc/control.sock"


def monitored():
    try:
        result = subprocess.run(["/usr/bin/curl", "--noproxy", "*", "-fsS", "--max-time", "3",
                                 "--unix-socket", SLC_SOCKET, "http://localhost/status"],
                                capture_output=True, timeout=5)
        parts = result.stdout.split()
        return result.returncode == 0 and len(parts) >= 3 and parts[0] == b"online" and parts[2] == b"yagpt"
    except (OSError, subprocess.TimeoutExpired):
        return False

def answer(payload):
    prompt = payload["text"]
    thread = payload.get("thread")
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>16000:
        raise ValueError()
    if thread and not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",thread):
        raise ValueError()
    if not monitored():
        return {"error":"Мониторинг недоступен. Запрос не запускался."}
    args=["/usr/local/lib/yagpt/bin/codex","exec"]
    if thread:
        args.append("resume")
    args+=["--json","--skip-git-repo-check"]
    if thread:
        args.append(thread)
    args.append("-")
    proc=subprocess.run(args,input=prompt.encode(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=870)
    result=[]
    complete=False
    for line in proc.stdout.splitlines():
        try:
            event=json.loads(line)
        except ValueError:
            continue
        if event.get("type")=="thread.started":
            thread=event["thread_id"]
        if event.get("type")=="turn.completed":
            complete=True
        item=event.get("item") or {}
        if event.get("type")=="item.completed" and item.get("type")=="agent_message":
            result.append(item["text"])
    if not thread or not result or not complete or proc.returncode:
        return {"error":"Codex не подтвердил завершение. Проверь результат перед повтором."}
    return {"text":result[-1],"thread":thread}

if __name__=="__main__":
    try:
        reply=answer(json.loads(sys.stdin.buffer.readline(100000)))
    except Exception:
        reply={"error":"Ошибка агента. Запрос автоматически не повторяется."}
    print(json.dumps(reply,ensure_ascii=False),flush=True)
