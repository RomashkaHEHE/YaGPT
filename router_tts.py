"""RouterAI speech and balance. CLI: python router_tts.py --balance or --test."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request
import wave
import win32cred

ROOT = Path(__file__).resolve().parent
BASE = 'https://routerai.ru/api/v1'
MODEL = 'qwen/qwen-audio-3.1-tts-flash'
VOICE = 'qwen-audio-3.1-tts-flash-veter_ru'
TEST = 'Алиса, сколько сейчас времени?'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(endpoint, payload=None, *, timeout=40):
    key = os.getenv('ROUTERAI_API_KEY') or win32cred.CredRead(
        'YaGPT/RouterAI',win32cred.CRED_TYPE_GENERIC,0)['CredentialBlob'].decode('utf-16le')
    req = urllib.request.Request(BASE + endpoint,
        data=json.dumps(payload,ensure_ascii=False).encode() if payload else None,
        headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as res:
            return res.read()
    except urllib.error.HTTPError as err:
        raise RuntimeError(f'RouterAI: HTTP {err.code}') from None


def balance():
    return float(json.loads(request('/credits'))['data']['credits'])


def synthesize(text, output, voice=VOICE, *, model=MODEL):
    if not text.strip() or len(text)>2000:
        raise ValueError('Ожидается от 1 до 2000 символов')
    payload=dict(model=model,voice=voice,input=text,response_format='wav')
    start=time.monotonic()
    blob=request('/audio/speech',payload)
    elapsed=time.monotonic()-start
    if blob[:4]!=b'RIFF' and not blob.startswith(b'ID3') and blob[:1]!=b'\xff':
        raise ValueError('Неожиданный формат аудио')
    import miniaudio
    samples=miniaudio.decode(blob,nchannels=1,sample_rate=24000).samples
    if len(samples)<2400 or max(map(abs,samples))<100:
        raise ValueError('Пустой ответ TTS')
    output=Path(output)
    with wave.open(str(output),'wb') as w:
        w.setparams((1,2,24000,0,'NONE',''))
        w.writeframes(bytes(19200)+samples.tobytes()+bytes(19200))
    return {'model':model,'voice':voice,'seconds':round(len(samples)/24000,3),
            'elapsed':round(elapsed,3),'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--balance',action='store_true')
    parser.add_argument('--test',action='store_true')
    args=parser.parse_args()
    path=ROOT/'wake-qwen.wav'
    before=balance()
    print('Баланс:',before,flush=True)
    if args.test and not path.exists():
        if before<1:
            raise SystemExit('Мало средств')
        meta=synthesize(TEST,path)
        print(meta,flush=True)
        after=balance()
        print('После:',after,'Разница:',round(before-after,8))
    elif args.test:
        print('Файл уже есть. Новый запрос не нужен.')

