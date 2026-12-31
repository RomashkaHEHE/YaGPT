"""Refresh the owner's local index with the optional local embedding service."""
import hashlib
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import conversation as sessions
import knowledge as kb

WORKSHOP=Path('/var/lib/yagpt/work/dialog/workshop')
LOGS=Path('/var/lib/yagpt/.codex/sessions')


def backfill():
    """Only import the public user/answer pairs of registered, private sessions."""
    with sessions.database() as c:
        if c.execute("SELECT 1 FROM flags WHERE k='indexed_history_v1'").fetchone():return 0
        rows=c.execute("""SELECT ref FROM sessions WHERE channel IN ('telegram','voice')
                          AND ref NOT IN (SELECT ref FROM exchanges)""").fetchall()
        total=0
        for row in rows:
            ref=row['ref']
            if not re.fullmatch('[a-f0-9-]{36}',ref):continue
            log=next(LOGS.glob('*/*/*/rollout-*-'+ref+'.jsonl'),None)
            if not log or log.is_symlink():continue
            question=None
            with log.open('rb') as f:
                for line in f:
                    if b'response_item' not in line:continue
                    try:
                        event=json.loads(line)
                        msg=event['payload']
                        if event['type']!='response_item' or msg.get('type')!='message':continue
                        text=' '.join(part.get('text','') for part in msg['content'])
                    except (ValueError,TypeError,KeyError,AttributeError):continue
                    if msg.get('role')=='user':
                        question=None
                        if text.startswith(('[Источник: Telegram]\n','[Источник: Голосовое Telegram]\n')):
                            question=text.split('\n',1)[1].split('\n[Материалы для справки')[0]
                    elif msg.get('role')=='assistant' and msg.get('phase')=='final_answer' and question:
                        sessions.remember_exchange(c,ref,question,text)
                        total+=1
                        question=None
        c.execute("INSERT OR IGNORE INTO flags VALUES('indexed_history_v1','1')")
    return total


def sync_tools():
    """Track small README files only. The rest of the workshop is not personal memory."""
    root=WORKSHOP/'tools'
    if not root.is_dir() or root.is_symlink():return 0
    count=0
    with kb.database() as c:
        c.execute('BEGIN IMMEDIATE')
        present=set()
        for p in root.glob('*/README.md'):
            if p.is_symlink() or p.parent.is_symlink() or p.stat().st_size>12000:continue
            body=p.read_text(encoding='utf-8',errors='replace').strip()
            if not body or kb.SECRET.search(body):continue
            key='tool.'+hashlib.sha256(str(p).encode()).hexdigest()[:16]
            present.add(key)
            card=dict(id=key,title='Утилита '+p.parent.name,body=body,
                      summary=' '.join(body.split())[:220],aliases=[p.parent.name],related=[],
                      sources=[str(p)],status='tool',verified_at=time.strftime('%Y-%m-%d',time.gmtime(p.stat().st_mtime)))
            kb.put(c,'tool',card)
            count+=1
        kb.retire(c,'tool',present)
    return count


def main():
    if '--install' in sys.argv:
        cards=json.loads(kb.SEED.read_text(encoding='utf-8-sig'))
        print('Seed vectors',kb.install(cards),'of',len(cards))
        print('Archived exchanges',backfill())
    print('Tools',sync_tools(),'new vectors',kb.enrich(36))


if __name__=='__main__':main()
