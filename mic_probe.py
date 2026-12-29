"""Read ALSA metadata only. Never open a PCM device or change mixer settings."""
import re
import sys
from studio import shell

STATUS = """set -e
grep -q 'yandex,cucumber' /proc/device-tree/compatible
cd /proc/asound/card0
for sample in 1 2; do
 echo SNAPSHOT
 head -n 1 pcm1c/sub0/status
 cat pcm2c/sub0/status
 if test "$sample" = 1; then sleep 1; fi
done
echo END"""


def snapshots(raw):
    if not raw.endswith("END") or raw.count("SNAPSHOT") != 2:
        raise ValueError("Нет полных данных ALSA. Проверьте подключение к Миди.")
    for part in raw.split("SNAPSHOT")[1:]:
        pdm, _, loop = part.strip().partition("\n")
        fields = dict(re.findall(r"^(\w+)\s*:\s*(\S+)", loop, re.M))
        yield pdm, fields


def main():
    (old_pdm, old), (pdm, now) = snapshots(shell(STATUS, timeout=16))
    print("PDM:", old_pdm, "→", pdm)
    print("Loopback:", now.get("state","закрыт"), "PID:", now.get("owner_pid","—"))
    if now.get("state") != "RUNNING":
        print("Штатный поток не активен. Проверьте положение кнопки микрофона.")
    elif any(not now.get(k) or old.get(k) != now[k] for k in ("owner_pid","trigger_time")):
        print("Во время проверки поток менялся.")
    elif now.get("hw_ptr") and old.get("hw_ptr") and now["hw_ptr"] != old["hw_ptr"]:
        print("Счётчик потока движется. Это не подтверждает слышимость речи.")
    else:
        print("Движение счётчика не подтверждено.")
    print("Проверены только статусы. Микрофон не открывался.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TimeoutError) as err:
        sys.exit(str(err))
