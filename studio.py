"""Loopback-only controller for one Yandex Station Midi."""
import argparse
import queue
import base64
import contextlib
import io
import json
import re
import secrets
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import station_status
import vault
from local_config import setting

ROOT = Path(__file__).resolve().parent
ADB = setting("YAGPT_ADB", str(ROOT / ".venv/tools/platform-tools/adb.exe") if (ROOT / ".venv/tools/platform-tools/adb.exe").exists() else "adb")
DEVICE = setting("YAGPT_DEVICE", "")
PARTS = [f"{c}{i}" for i in range(1,5) for c in "abcdefg"] + ["deg"] + [
    f"{c}{i}" for c in "hlmpq" for i in range(1, 6 if c in "pq" else 3)]
SCENES = {"candle", "inactive", "night", "lava_lamp"}
LOCK = threading.Lock()
KEY = secrets.token_urlsafe(24)


def adb(*args, timeout=6):
    res = subprocess.run([str(ADB), *args], capture_output=True, timeout=timeout,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    return res.stdout.decode(errors="replace").replace("\r", "").strip()


def shell(script, timeout=6):
    return adb("-s", DEVICE, "shell", script, timeout=timeout)


def probe():
    if not DEVICE:
        raise RuntimeError("Укажите YAGPT_DEVICE в .env")
    adb("connect", DEVICE)
    data = shell("""set -e
grep -q 'yandex,cucumber' /proc/device-tree/compatible
test "$(id -u)" = 0
cat /system/vendor/quasar/version_full
echo
cat /sys/class/graphics/fb0/virtual_size /sys/class/graphics/fb1/virtual_size
cat /sys/class/graphics/fb0/bits_per_pixel /sys/class/graphics/fb1/bits_per_pixel
for f in /sys/class/leds/cucumber:white:clock-*/brightness; do test -w "$f"; done
echo READY""").split()
    if len(data) != 6 or data[1:] != ["24,1", "6,1", "24", "24", "READY"]:
        raise RuntimeError("Нет доступа к дисплею Миди. Проверьте Wi-Fi и ADB.")
    return data[0]


def render(mode, values, seconds):
    if type(seconds) != int or seconds not in (2, 5, 10, 20):
        raise ValueError()
    if not isinstance(values, list):
        raise ValueError()
    if mode == "display":
        if len(values) != len(PARTS) or any(type(v) != int or not 0 <= v <= 160 for v in values):
            raise ValueError()
        # A device-side timer and trap restore the prior values even if the UI closes.
        script = """set -e
cd /sys/class/leds
parts='@parts'
new='@new'
old=''
for p in $parts; do
 f=cucumber:white:clock-$p/brightness
 test -w "$f"
 read v < "$f"
 old="$old $v"
done
paint() {
 for p in $parts; do
  echo "$1" > cucumber:white:clock-$p/brightness
  shift
 done
}
restore() {
 set +e
 paint $old
}
trap restore EXIT
trap 'exit 1' HUP INT TERM
paint $new
set -- $new
for p in $parts; do
 read v < cucumber:white:clock-$p/brightness
 test "$v" = "$1" || exit 1
 shift
done
""".replace("@parts"," ".join(PARTS)).replace("@new"," ".join(map(str,values)))
    elif mode in ("ring","logo"):
        num, size = (0,24) if mode == "ring" else (1,6)
        if len(values) != size or any(not isinstance(c,str) or not re.fullmatch("[0-9a-fA-F]{6}",c) for c in values):
            raise ValueError()
        frame = b"".join(bytes.fromhex(c)[::-1] for c in values)
        enc = base64.b64encode(frame).decode()
        script = f"""set -e
f=/dev/fb{num}
old=$(head -c {size*3} "$f" | base64 | tr -d '\\n')
test ${{#old}} = {len(enc)}
put() {{ echo "$1" | base64 -d > "$f"; }}
restore() {{ put "$old"; }}
trap restore EXIT
trap 'exit 1' HUP INT TERM
put '{enc}'
test "$(head -c {size*3} "$f" | base64 | tr -d '\\n')" = '{enc}'
"""
    else:
        raise ValueError()
    result = shell(script + f"""
sleep {seconds}
restore
trap - EXIT
echo RESTORED""", timeout=seconds+9)
    if not result.endswith("RESTORED"):
        raise RuntimeError("Не удалось подтвердить кадр. Возможно, Алиса обновила индикацию.")
    return "Показ завершён · исходные значения отправлены"



def encode_frame(mode, values):
    if not isinstance(values, list):
        raise ValueError()
    if mode == "display":
        if len(values) != len(PARTS) or any(type(v) != int or not 0 <= v <= 160 for v in values):
            raise ValueError()
        return " ".join(map(str, values))
    if mode not in ("ring","logo") or len(values) != (24 if mode=="ring" else 6):
        raise ValueError()
    if any(not isinstance(c,str) or not re.fullmatch("[0-9a-fA-F]{6}",c) for c in values):
        raise ValueError()
    return base64.b64encode(b"".join(bytes.fromhex(c)[::-1] for c in values)).decode()


def driver(mode):
    if mode == "display":
        start = """cd /sys/class/leds
parts='@parts'
old=''
for p in $parts; do
 f=cucumber:white:clock-$p/brightness
 test -w "$f"
 read v < "$f"
 old="$old $v"
done
put() {
 for p in $parts; do
  echo "$1" > cucumber:white:clock-$p/brightness
  shift
 done
}
""".replace("@parts"," ".join(PARTS))
    else:
        num, size = (0,72) if mode == "ring" else (1,18)
        start = f"""f=/dev/fb{num}
old=$(head -c {size} "$f" | base64 | tr -d '\\n')
test ${{#old}} = {size*4//3}
put() {{ echo "$1" | base64 -d > "$f"; }}
"""
    return "set -ef\nstty -echo\n" + start + """
trap 'put $old' EXIT
trap 'exit 1' HUP INT TERM
echo READY
while read -t 4 frame; do
 case "$frame" in
  stop) break ;;
  keep) ;;
  *) put $frame ;;
 esac
 echo OK
done
put $old
trap - EXIT
echo END
"""


class Stream:
    def __init__(self, mode):
        self.mode = mode
        self.key = secrets.token_hex(16)
        self.lines = queue.Queue()
        self.process = subprocess.Popen([str(ADB),"-s",DEVICE,"shell",driver(mode)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self.read,daemon=True).start()
        self.wait("READY")

    def read(self):
        for line in self.process.stdout:
            self.lines.put(line.strip())
        self.lines.put(None)

    def wait(self, expected):
        try:
            if self.lines.get(timeout=3) == expected.encode():
                return
        except queue.Empty:
            pass
        self.process.stdin.close()
        raise RuntimeError("Связь с Миди прервалась. Запустите показ заново.")

    def send(self, line):
        self.process.stdin.write((line+"\n").encode())
        self.process.stdin.flush()
        self.wait("END" if line=="stop" else "OK")
        if line=="stop":
            self.process.stdin.close()
            self.process.wait(timeout=3)


stream = None
def live(data):
    global stream
    if stream and stream.process.poll() is not None:
        stream = None
    if data.get("mode") == "start":
        if stream:
            raise RuntimeError("Уже идёт показ в другой вкладке.")
        target = data.get("target")
        first = encode_frame(target,data.get("values"))
        probe()
        stream = Stream(target)
        stream.send(first)
        return {"session":stream.key}
    if not stream or stream.key != data.get("session"):
        raise RuntimeError("Показ завершён. Можно запустить снова.")
    action = data["mode"]
    stream.send(encode_frame(stream.mode,data.get("values")) if action=="frame" else action)
    if action=="stop":
        stream = None
    return {"ok":True}


def execute(data):
    mode = data.get("mode")
    if mode in ("start","frame","stop","keep"):
        return live(data)
    if stream and stream.process.poll() is None and mode != "status":
        raise RuntimeError("Сначала завершите текущий показ.")
    if mode == "scene":
        scene = data.get("scene")
        if scene not in SCENES:
            raise ValueError()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                result = station_status.check(vault.load(), "scene", scene)
            if result == 0:
                return {"message":"Яндекс подтвердил переключение"}
        except (Exception, SystemExit):
            pass
        raise RuntimeError("Сцена не подтверждена. Проверьте подключение к Яндексу.")
    version = probe()
    if mode == "status":
        return {"version":version, "ip":DEVICE.split(":")[0]}
    return {"message":render(mode, data.get("values"), data.get("seconds"))}


class Handler(BaseHTTPRequestHandler):
    def send(self, code, payload):
        page = isinstance(payload,bytes)
        content = payload if page else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ("text/html" if page else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length",str(len(content)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path != "/":
            return self.send(404,{})
        self.send(200,(ROOT/"studio.html").read_bytes().replace(b"__KEY__",KEY.encode()))

    def do_POST(self):
        if (self.path != "/api" or self.headers.get("Host") != self.server.host or
            self.headers.get("Origin") != "http://"+self.server.host or
            self.headers.get("X-YaGPT") != KEY):
            return self.send(403,{})
        try:
            length = int(self.headers.get("Content-Length","0"))
            if not 0 < length < 2048:
                raise ValueError()
            data = json.loads(self.rfile.read(length))
            if not isinstance(data,dict):
                raise ValueError()
            if not LOCK.acquire(False):
                return self.send(409,{"error":"Дождитесь окончания показа"})
            try:
                reply = execute(data)
            finally:
                LOCK.release()
            self.send(200,reply)
        except (ValueError,TypeError):
            self.send(400,{"error":"Проверьте параметры кадра"})
        except RuntimeError as err:
            self.send(503,{"error":str(err)})
        except (OSError,subprocess.TimeoutExpired):
            self.send(503,{"error":"Нет ответа от ADB. Проверьте соединение."})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--open",action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",8765),Handler) as server:
        server.host = "127.0.0.1:8765"
        print("http://"+server.host+"/",flush=True)
        if args.open:
            webbrowser.open("http://"+server.host+"/")
        server.serve_forever()
