"""Run one independent Codex job on the RU host. Read prompt from stdin only."""
from pathlib import Path
import contextlib
import fcntl
import json
import os
import secrets
import subprocess
import sys
import time

MIB=1024**2
SLOTS=3
RESERVE=768
BUDGET=420
SOFT=1100
ROOT=Path(__file__).resolve().parent
CG=Path('/sys/fs/cgroup/yagpt.slice')
SLC_SOCKET='/var/lib/yagpt/.local/share/slc/control.sock'


def available():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1])//1024
    return 0


def memory():
    try:
        return int((CG/'memory.current').read_text())//MIB
    except FileNotFoundError:
        return 0


def allowed(active,free,used):
    # Reserve for new starts that have not yet allocated their working set.
    room=max(0,(free+used-RESERVE)//BUDGET)
    return active<min(SLOTS,room) and (not active or used+BUDGET<=SOFT) and free>=RESERVE+BUDGET


@contextlib.contextmanager
def slot():
    folder=ROOT/'slots'
    folder.mkdir(mode=0o700,exist_ok=True)
    deadline=time.monotonic()+300
    selected=None
    while selected is None:
        with (folder/'admit').open('a') as gate:
            fcntl.flock(gate,fcntl.LOCK_EX)
            unused=[]
            for n in range(SLOTS):
                f=(folder/str(n)).open('a')
                try:
                    fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    unused.append(f)
                except BlockingIOError:
                    f.close()
            if unused and allowed(SLOTS-len(unused),available(),memory()):
                selected=unused.pop()
            for f in unused:
                f.close()
        if selected is None:
            if time.monotonic()>deadline:
                raise SystemExit('Queue timeout: server busy')
            time.sleep(2)
    with selected:
        yield


def monitored():
    result=subprocess.run(['sudo','-n','-u','yagpt','/usr/bin/curl','--noproxy','*',
                           '-fsS','--max-time','3','--unix-socket',SLC_SOCKET,'http://localhost/status'],
                          capture_output=True,timeout=6)
    parts=result.stdout.split()
    return result.returncode==0 and len(parts)>=3 and parts[0]==b'online' and parts[2]==b'yagpt'


def run(text):
    if not text.strip() or len(text.encode())>64000:
        raise SystemExit('Expected 1..64000 bytes on stdin')
    with slot():
        if not monitored():
            raise SystemExit('YaGPT SLC offline')
        job='job-'+secrets.token_hex(8)
        work='/var/lib/yagpt/work/'+job
        subprocess.run(['sudo','-n','-u','yagpt','mkdir','-m','0700',work],check=True)
        args=['sudo','-n','systemd-run','--unit=yagpt-'+job,'--slice=yagpt.slice',
              '--quiet','--wait','--collect','--pipe']
        for field in ['User=yagpt','Group=yagpt','WorkingDirectory='+work,
                      'EnvironmentFile=/etc/yagpt/provider.env','ProtectHome=yes',
                      'ProtectSystem=strict','NoNewPrivileges=yes','PrivateTmp=yes',
                      'ReadWritePaths=/var/lib/yagpt/.codex '+work,
                      'UMask=0077','RuntimeMaxSec=900','MemoryMax=900M','TasksMax=80',
                      'Environment=PATH=/usr/local/lib/yagpt/codex-resources:/usr/local/lib/yagpt/codex-path:/usr/local/lib/yagpt/bin:/usr/bin:/bin']:
            args+=['-p',field]
        args+=['/usr/local/lib/yagpt/bin/codex','exec','--json','--skip-git-repo-check','-']
        print(job, file=sys.stderr,flush=True)
        result=subprocess.run(args,input=text.encode(),stdout=subprocess.PIPE)
        for line in result.stdout.splitlines():
            try:
                event=json.loads(line)
            except ValueError:
                continue
            item=event.get('item') or {}
            if event.get('type')=='item.completed' and item.get('type')=='agent_message':
                print(item['text'])
            if event.get('type')=='turn.failed':
                print('Turn failed; check the session before retrying.',file=sys.stderr)
        return result.returncode


if __name__=='__main__':
    sys.exit(run(sys.stdin.read(64001)))
