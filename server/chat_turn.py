"""One private Codex conversation per local systemd socket connection."""
import json
import re
import socket
import subprocess
import sys
from pathlib import Path
SLC_SOCKET = "/var/lib/yagpt/.local/share/slc/control.sock"
HOME_SOCKET = "/run/yagpt-home.sock"
CONFIG = Path("/var/lib/yagpt/.codex/config.toml")


def model_id():
    match=re.search(r'(?m)^model\s*=\s*"([a-zA-Z0-9._-]+)"',CONFIG.read_text())
    if not match:
        raise ValueError("No configured model")
    return match[1]


def home(action):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(19)
        sock.connect(HOME_SOCKET)
        sock.sendall(json.dumps({"action":action}).encode()+b'\n')
        return json.loads(sock.makefile("rb").readline(4096))


def quick(text,model):
    q=re.sub(r'[?!.,…]+$', '', ' '.join(text.lower().split()))
    q=re.sub(r'^(?:джарвис|jarvis)[, ]+', '', q)
    if q in ('/model','/модель','luna','луна','astra','астра','модель','какая модель','ты luna','ты луна') or (
        len(q)<86 and re.search(r'\b(?:какая|какую|какой|какой-то|на какой|что за|как называется)\b',q)
        and re.search(r'\bмодел(?:ь|и|ью)\b',q) and not re.search(r'телевиз|колонк|станци|микроф|лучше|выбрать|посовет|распозна|озвуч|tts|stt',q)):
        return {"text":"Для ответов Джарвиса выбран "+model+" · Codex CLI."}
    if q in ('/status','/station','статус станции','статус колонки','как там станция','статус миди','проверь станцию','проверь колонку','какая яркость дисплея'):
        info='Джарвис · '+model+'\nМониторинг: '+('на связи' if monitored() else 'недоступен')
        try:
            response=home('status')
            info+='\n'+(response.get('text') or response['error'])
        except (OSError,ValueError):
            info+='\nМиди: нет связи с контроллером.'
        return {"text":info}
    m=re.fullmatch(r'(?:/light |(?:включи|поставь|запусти) (?:на (?:колонке|станции|миди) )?(?:(?:сцену|режим|эффект) )?)(свеча|свечу|ночь|ночник|лава|лава[- ]лампу|лава[- ]лампа|выкл)(?: на (?:колонке|станции|миди))?',q)
    off=re.fullmatch(r'(?:выключи|отключи|погаси) (?:подсветку|сцену|ночник|свечу|подсветку колонки)(?: на (?:колонке|станции|миди))?',q)
    if m or off:
        action='выкл' if off else m[1]
        action='лава' if action.startswith('лава') else {'свечу':'свеча','ночник':'ночь'}.get(action,action)
        try:
            return home(action)
        except (OSError,ValueError):
            return {'error':'Нет подтверждения от контроллера Миди.'}


def instructions(model):
    return (f"Ты Джарвис, персональный помощник YaGPT для Яндекс Станции Миди. Сейчас владелец пишет через Telegram. "
            f"Текущая модель Codex: {model}. Это серверный сеанс, не интерфейс пользователя. "
            "Отвечай естественно, кратко и точно по-русски, без Markdown и навязанной роли. "
            "Можешь работать с файлами текущего проекта, терминалом и поиском. "
            "Прямого доступа к микрофонам и личным перепискам нет. Не выдумывай действия или состояние устройств. "
            "Команды /status и /light свеча, ночь, лава, выкл обрабатываются отдельно. "
            "Если спрашивают о возможностях, начни с полезного примера для Миди.")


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
    model=model_id()
    route=quick(prompt,model)
    if route:
        return route
    if not monitored():
        return {"error":"Мониторинг недоступен. Запрос не запускался."}
    args=["/usr/local/lib/yagpt/bin/codex","exec"]
    if thread:
        args.append("resume")
    args+=["--json","--skip-git-repo-check","--model",model,
           "-c","developer_instructions="+json.dumps(instructions(model),ensure_ascii=False)]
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
