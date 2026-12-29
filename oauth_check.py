"""One local OAuth PKCE session. Store the access token in Windows Credential Manager."""
import vault
from local_config import setting
import base64
import hashlib
import html
import json
import secrets
import time
import urllib.parse as url
import urllib.request as http
from http.server import BaseHTTPRequestHandler, HTTPServer
from station_status import NoRedirect, check

CLIENT = setting("YANDEX_CLIENT_ID")
verifier = secrets.token_urlsafe(48)
challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
auth = "https://oauth.yandex.ru/authorize?" + url.urlencode(dict(
    response_type="code", client_id=CLIENT, code_challenge=challenge,
    code_challenge_method="S256", scope="iot:view iot:control"))
nonce = secrets.token_urlsafe(24)


class Page(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def show(self, body):
        data = ("""<!doctype html><meta charset=utf-8><title>YaGPT · Проверка Миди</title>
        <style>body{background:#121829;color:#eff3ff;font:18px/1.5 system-ui;max-width:28em;margin:9vh auto;padding:24px}
        a{color:#86e5da}input,button{padding:12px;border-radius:8px;font:inherit;width:100%;box-sizing:border-box}
        button{margin-top:16px;background:#86e5da;border:none;cursor:pointer}</style>
        <h1>YaGPT · Станция Миди</h1>""" + body).encode()
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/" or self.headers.get("Host") != self.server.host:
            return self.send_error(404)
        self.show(f"""<p>1. <a href="{html.escape(auth)}" target="_blank" rel="noopener noreferrer">Открыть Яндекс ID</a> и разрешить доступ YaGPT.</p>
        <p>2. Вернись сюда и введи одноразовый код с экрана Яндекса.</p>
        <form method="post" autocomplete="off"><input type="hidden" name="state" value="{nonce}">
        <input aria-label="Одноразовый код" name="code" type="password" autocomplete="one-time-code" required placeholder="Код подтверждения целиком">
        <button>Сохранить доступ и проверить Миди</button></form><p>Токен для просмотра и управления умным домом сохранится в диспетчере учётных данных Windows на этом ПК. Проверка только читает состояние.</p>""")

    def do_POST(self):
        if (self.path != "/" or self.headers.get("Host") != self.server.host or
                self.headers.get("Origin") != "http://" + self.server.host):
            return self.send_error(403)
        size = self.headers.get("Content-Length","")
        if not size.isdigit() or not 0 < int(size) < 8192:
            return self.send_error(400)
        form = url.parse_qs(self.rfile.read(int(size)).decode(errors="replace"))
        if form.get("state") != [nonce]:
            return self.send_error(403)
        code = form.get("code",[""])[0].strip()
        if code.startswith('https://oauth.yandex.ru/'):
            code = url.parse_qs(url.urlsplit(code).query).get('code',[''])[0]
        if not code or not code.isascii() or not code.isprintable() or code.startswith(('http:', 'https:')):
            return self.show('Вставь только код, без текста страницы. <a href="/">Назад</a>')
        data = url.urlencode(dict(grant_type="authorization_code",code=code,
                                 client_id=CLIENT,code_verifier=verifier)).encode()
        stage = "OAuth"
        try:
            with http.build_opener(NoRedirect).open("https://oauth.yandex.ru/token",data,timeout=12) as res:
                token = json.load(res)["access_token"]
            stage = "Windows"
            vault.save(token)
            stage = "Smart Home"
            result = check(vault.load())
            self.server.done = True
            self.show("Проверка завершена. Колонка найдена." if not result else "Вход выполнен. API не показал колонок.")
        except Exception as exc:
            status = getattr(exc,"code",0)
            print(stage, type(exc).__name__,status,flush=True)
            self.show(f'Ошибка {stage} ({status}). <a href="/">Повторить вход</a>')


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1",0),Page) as server:
        server.host = "127.0.0.1:" + str(server.server_port)
        server.done = False
        server.timeout = 2
        print("http://" + server.host + "/",flush=True)
        end = time.monotonic() + 1200
        while not server.done and time.monotonic() < end:
            server.handle_request()
