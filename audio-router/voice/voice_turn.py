#!/usr/bin/python3 -IS
"""One authenticated utterance, JSON event then PCM S16LE 24 kHz. No speech logs."""
import base64, fcntl, io, json, os, re, socket, struct, subprocess, sys
import time, urllib.request, wave
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE if (HERE/'dialog_control.py').is_file() else HERE.parents[1]/'server'))
from dialog_control import new_dialog
import local_clock

ROOT = Path('/var/lib/yagpt-voice')
REPORT = Path('/var/lib/yagpt-voice-report/events.json')
ORIGIN = 'https://routerai.ru/api/v1/'
PRIMARY='mistralai/voxtral-mini-transcribe-3-1'
FALLBACK='openai/whisper-large-v3-turbo'
WAKE = re.compile(r'(?<!\w)(?:джарвис[сc]?|джарвес|джарвиз|джавис|джарис|джарвисс|джарвисе|jarvis)\b[\s!,.?;:—–»"”-]*',re.I)


def command_from(text, confident):
    # Whisper may drop a separated vocative. Only accept that for a strong local
    # detection, and only on this guest-only, non-actuating endpoint.
    text=text.strip()
    match=WAKE.search(text) or re.match(r'^\W*жарвис\b[\W_]*',text,re.I)
    if match and match.start()<32:
        return text[match.end():].strip()
    if confident and not match and len(re.findall(r'\w+', text))>=2:
        # A strong local wake was sometimes transcribed as "Чарли".
        rest=re.sub(r'^чарли[,! ]+','',text,flags=re.I)
        if rest!=text and new_dialog(rest):
            return rest
        return text
    return None


class Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args): return None


def api(endpoint,body,timeout=22):
    key=(ROOT/'router.key').read_text().strip()
    req=urllib.request.Request(ORIGIN+endpoint,json.dumps(body,ensure_ascii=False).encode(),
        {'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    with urllib.request.build_opener(Direct).open(req,timeout=timeout) as r:
        return r.read(6000000)


def stt(pcm,model=PRIMARY):
    buf=io.BytesIO()
    with wave.open(buf,'wb') as w:
        w.setparams((1,2,16000,0,'NONE',''))
        w.writeframes(pcm)
    r=api('audio/transcriptions',dict(model=model,language='ru',
        input_audio=dict(format='wav',data=base64.b64encode(buf.getvalue()).decode())),timeout=7)
    return json.loads(r)['text'].strip()


def synth(text):
    data=api('audio/speech',dict(model='qwen/qwen-audio-3.1-tts-flash',voice='qwen-audio-3.1-tts-flash-veter_ru',
        input=text,response_format='wav'))
    if not data.startswith((b'RIFF',b'ID3',b'\xff')):raise ValueError('format')
    return subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-protocol_whitelist','pipe',
        '-i','pipe:0','-t','40','-ac','1','-ar','24000','-f','s16le','pipe:1'],
        input=data,capture_output=True,timeout=10,check=True).stdout


def record(event,stage,**data):
    """Keep only timing, result and a reference. No speech, audio or credentials."""
    event.update(stage=stage,end=time.time(),**data)
    if not REPORT.parent.is_dir():return
    try:
        with (ROOT/'events.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            items=json.loads(REPORT.read_text()) if REPORT.exists() else []
            items=[x for x in items if x['ts']>time.time()-86400 and x['ts']!=event['ts']]
            with tempfile.NamedTemporaryFile(mode='w',dir=REPORT.parent,delete=False) as tmp:
                json.dump((items+[event])[-48:],tmp)
                os.fchmod(tmp.fileno(),0o640)
            os.replace(tmp.name,REPORT)
    except (OSError,ValueError,TypeError,KeyError):
        pass


def ask(words,event):
    file=ROOT/'context.json'
    if new_dialog(words):
        # main holds the station's inflight lock. The next utterance opens a
        # new thread on demand, even if synthesizing this acknowledgement fails.
        file.unlink(missing_ok=True)
        event['control']='new'
        return 'Начинаем новый разговор.'
    instant=local_clock.answer(words)
    if instant:
        event['control']='clock'
        return instant
    session=json.loads(file.read_text()) if file.exists() else {}
    ref=session.get('thread') if time.time()-session.get('time',0)<600 else None
    # Room speech is not owner authentication. No owner tools or private chats.
    prompt='Голосовой запрос со Станции Миди. Ответь для озвучки по-русски одной-двумя короткими фразами без разметки: '+words
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(65)
        s.connect('/run/yagpt-dialog.sock')
        s.sendall(json.dumps(dict(text=prompt,group=True,guest=True,thread=ref)).encode()+b'\n')
        response=json.loads(s.makefile('rb').readline(200000))
    if not response.get('text') or not response.get('thread'):raise ValueError('turn')
    event['ref']=response['thread']
    tmp=file.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(thread=response['thread'],time=time.time())))
    tmp.replace(file)
    return ' '.join(response['text'].replace('**','').replace(chr(96),'').split())[:420]


def main():
    os.umask(0o077)
    lock=(ROOT/'inflight').open('a')
    event=dict(ts=time.time())
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        record(event,'busy')
        print('ERROR busy',flush=True)
        return
    t=time.monotonic()
    stage='input'
    try:
        header=struct.unpack('>I',sys.stdin.buffer.read(4))[0]
        n=header & 0x3fffffff
        def progress(name):
            if header & 0x40000000:
                print('STAGE',name,flush=True)
        confident=bool(header & 0x80000000)
        if n%2 or n<16000 or n>640000:raise ValueError('duration')
        data=sys.stdin.buffer.read(n)
        if len(data)!=n:raise ValueError('truncated')
        record(event,'received',input_ms=n//32,strong=confident)
        stage='stt'
        progress('stt')
        event['model']=PRIMARY
        try:
            phrase=stt(data)
            if not phrase: raise ValueError('empty')
        except (OSError,ValueError,TypeError,KeyError,AttributeError) as err:
            event.update(model=FALLBACK,retry=type(err).__name__)
            progress('retry')
            phrase=stt(data,FALLBACK)
        a=time.monotonic()
        event['stt_ms']=round((a-t)*1000)
        command=command_from(phrase,confident)
        if command is None:
            record(event,'no_wake')
            print('NO_WAKE',flush=True)
            return
        stage='agent'
        if command:progress('agent')
        reply=ask(command,event) if command else 'Не расслышал вопрос. Позови меня ещё раз и спроси.'
        b=time.monotonic()
        event['agent_ms']=round((b-a)*1000)
        stage='tts'
        progress('tts')
        audio=synth(reply)
        if len(audio)<4800:raise ValueError('short')
        stage='send'
        print('OK %.1f %.1f %.1f'%(a-t,b-a,time.monotonic()-b),flush=True)
        sys.stdout.buffer.write(audio)
        sys.stdout.buffer.flush()
        record(event,'sent',audio_ms=len(audio)//48,tts_ms=round((time.monotonic()-b)*1000))
    except Exception as exc:
        record(event,stage,error=type(exc).__name__)
        if stage!='send':print('ERROR',stage,type(exc).__name__,flush=True)


if __name__=='__main__':main()
