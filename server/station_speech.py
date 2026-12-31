"""Speak a short owner-requested announcement, independently of a voice turn."""
import json
from pathlib import Path
import re
import socket
import subprocess
import sys

CLIENT = "/usr/local/lib/yagpt/bin/midi-ssh"
SOCKET = "/run/yagpt-speech.sock"
MAX_CHARS = 360
MAX_PCM = 40*48000
# No user-supplied values are interpolated in the remote command. aplay reads stdin.
PLAY = """set -eu
umask 077
exec 9>/run/yagpt-playback.lock
flock -n 9 || exit 73
if pidof voice-client >/dev/null 2>&1; then exit 73; fi
/usr/bin/aplay -q -N -D speakers -t raw -f S16_LE -r 24000 -c 1
echo PLAYBACK_FINISHED"""


def clean(text):
    if not isinstance(text,str) or not text.strip() or len(text)>MAX_CHARS or '\0' in text:
        raise ValueError('text')
    return ' '.join(text.split())


def serve():
    """Only this process runs as yagpt-voice and has access to the speech key."""
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import voice_turn
    request=json.loads(sys.stdin.buffer.readline(4096))
    audio=voice_turn.synth(clean(request["text"]))
    if not 4800<=len(audio)<MAX_PCM or len(audio)%2:raise ValueError('audio')
    sys.stdout.buffer.write(len(audio).to_bytes(4,'big')+audio)


def synthesize(text):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(35)
        s.connect(SOCKET)
        s.sendall(json.dumps({"text":text},ensure_ascii=False).encode()+b'\n')
        with s.makefile('rb') as src:
            size=int.from_bytes(src.read(4),'big')
            if not 4800<=size<MAX_PCM or size%2:raise ValueError('size')
            audio=src.read(size)
            if len(audio)!=size:raise ValueError('truncated')
            return audio


def announce(text):
    try:
        phrase=clean(text)
    except ValueError:
        return {'error':f'Нужна фраза длиной от 1 до {MAX_CHARS} символов.'}
    try:
        pcm=synthesize(phrase)
    except (ValueError,OSError):
        return {'error':'Не удалось подготовить звук. Попробуй более короткую фразу.'}
    try:
        result=subprocess.run([CLIENT,PLAY],input=pcm,capture_output=True,timeout=55)
    except (OSError,subprocess.TimeoutExpired):
        return {'error':'Окончание воспроизведения не подтверждено. Повторно не отправлял.'}
    if result.returncode==73:
        return {'error':'Миди уже отвечает. Объявление пропущено.'}
    if result.returncode or b'PLAYBACK_FINISHED' not in result.stdout.splitlines():
        return {'error':'Станция не подтвердила воспроизведение.'}
    return {'text':f'Миди завершила воспроизведение ({len(pcm)/48000:.1f} с).'}


def literal(text):
    match=re.fullmatch(r'(?:джарвис[, ]+)?(?:скажи|произнеси|озвучь|объяви) (?:на|через) '
                       r'(?:колонке|станции|миди|колонку|станцию)\s*(?::\s*(.+)|[«"](.+)[»"])',
                       text.strip(),re.I|re.S)
    if match:return announce((match[1] or match[2]).strip('«»" '))


if __name__=="__main__":
    try:serve()
    except Exception as exc:
        print(type(exc).__name__,file=sys.stderr)
        sys.exit(1)
