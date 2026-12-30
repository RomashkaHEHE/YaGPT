"""Prepare the persistent YaGPT owner's development area. Run as yagpt, not root."""
import os
from pathlib import Path
import subprocess
import sys
import venv

REPO = "https://github.com/RomashkaHEHE/YaGPT.git"
ROOT = Path("/var/lib/yagpt/work/dialog/workshop")


def prepare():
    if os.geteuid()==0:
        raise SystemExit("Run under the YaGPT service user.")
    os.umask(0o077)
    ROOT.mkdir(exist_ok=True,mode=0o700)
    for name in ("tools","projects","artifacts","cache","tmp"):
        (ROOT/name).mkdir(exist_ok=True)
    env=ROOT/".venv"
    if not (env/"bin/python").exists():
        venv.EnvBuilder(with_pip=True,symlinks=True).create(env)
    subprocess.run([env/"bin/python","-m","pip","--version"],check=True)
    source=ROOT/"YaGPT"
    if not source.exists():
        subprocess.run(["git","clone","--quiet",REPO,source],check=True,timeout=60)
    if not (source/".git").is_dir():
        raise SystemExit("YaGPT is not a git checkout, please check its contents.")
    subprocess.run(["git","-C",source,"rev-parse","HEAD"],check=True)
    tool_dir=ROOT/"tools"
    if not (tool_dir/".git").exists():
        subprocess.run(["git","init","-q","-b","main",tool_dir],check=True)
        for k,v in [("user.name","YaGPT"),("user.email","jarvis@localhost")]:
            subprocess.run(["git","-C",tool_dir,"config","--local",k,v],check=True)
        (tool_dir/".gitignore").write_text(".venv/\n__pycache__/\n*.pyc\n.env*\n*.key\n*.pem\n*.sqlite*\n")
    print("Workspace:",ROOT)


if __name__=="__main__":
    prepare()
