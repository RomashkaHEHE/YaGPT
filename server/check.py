"""HTTP integration smoke test with its own local port, token and temporary database."""
import contextlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import quote
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError


@contextlib.contextmanager
def temporary_server(folder):
    child = subprocess.Popen([sys.executable, "-I", "-S", str(Path(__file__).with_name("memory.py")),
                              "--data", folder, "--port", "0"], stdout=subprocess.PIPE, text=True)
    try:
        port = int(child.stdout.readline())
        auth = "Bearer " + (Path(folder) / "token").read_text().strip()
        def call(path, body=None, *, status=200, token=auth):
            req = Request(f"http://127.0.0.1:{port}/{path}",
                          data=None if body is None else json.dumps(body).encode(),
                          headers={"Authorization": token, "Content-Type": "application/json"})
            try:
                response = build_opener(ProxyHandler({})).open(req, timeout=5)
            except HTTPError as exc:
                response = exc
            with response:
                assert response.status == status, (path, response.status, status)
                return json.load(response)
        yield call, auth
    finally:
        child.terminate()
        child.wait(timeout=5)


with tempfile.TemporaryDirectory() as testdir:
    first = {"name":"Сырный суп","ingredients":["два сырка"],"request_id":"test-1"}
    second = {"name":"сырный  суп","ingredients":["свёкла"],"request_id":"test-2"}
    with temporary_server(testdir) as (call, auth):
        assert call("health",token="")["status"] == "ok"
        call("recipes",token="",status=401)
        call("recipes",first,token="bad",status=401)
        call("recipes",{},status=400)
        rid = call("recipes",first,status=201)["id"]
        assert call("recipes",second,status=201)["id"] == rid
    with temporary_server(testdir) as (call, _):
        assert call("recipes",second,token=auth)["added"] is False
        call("recipes",dict(second,ingredients=["перец"]),status=409)
        for search in ["свекла", "СЫРНЫЙ"]:
            assert call("recipes?q="+quote(search))["recipes"] == [{"name":first["name"],"id":rid}]
        assert call(f"recipes/{rid}")["ingredients"] == ["два сырка","свёкла"]
        print("OK: health, auth, append, restart, duplicate, conflict, Cyrillic lookup, read")
