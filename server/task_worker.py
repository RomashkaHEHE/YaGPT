"""Durable background jobs, isolated working directories and Codex threads."""
import os
import sys
import time
import subprocess
import threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import conversation as sessions
from chat_turn import generate,model_id,monitored


def worker():
    while True:
        time.sleep(2)
        with sessions.database() as c:
            if not c.execute("SELECT 1 FROM jobs WHERE state='queued'").fetchone():continue
        if not monitored():continue
        with sessions.database() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if not row:continue
            mem=int(next(l.split()[1] for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith('MemAvailable:')))//1024
            load=int(Path('/sys/fs/cgroup/yagpt.slice/memory.current').read_text())//1048576
            count=c.execute("SELECT count(*) FROM jobs WHERE state='running'").fetchone()[0]
            if mem<1188 or load>680 or (count and mem+load<1608):continue
            job=row['id']
            c.execute("UPDATE jobs SET state='running',touched=? WHERE id=?",(sessions.stamp(),job))
        try:
            path=Path('/var/lib/yagpt/work/background')/str(job)
            path.mkdir(mode=0o700,exist_ok=False)
            result=generate(row['prompt'],None,model_id(),'worker',directory=path,handoff=sessions.job_context(job))
        except Exception:
            result={'error':'Не удалось завершить. Перед повтором проверь результат.'}
        with sessions.database() as c:
            c.execute("UPDATE jobs SET state=?,result=?,ref=?,touched=? WHERE id=?",
                ('done' if result.get('text') else 'failed',result.get('text') or result['error'],result.get('thread'),sessions.stamp(),job))


if __name__=='__main__':
    os.umask(0o077)
    with sessions.database() as c:
        c.execute("UPDATE jobs SET state='interrupted',touched=? WHERE state='running'",(sessions.stamp(),))
    pool=[threading.Thread(target=worker,daemon=True) for _ in range(2)]
    for thread in pool:thread.start()
    while all(t.is_alive() for t in pool):time.sleep(3)
    sys.exit(1)
