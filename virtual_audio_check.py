"""Exercise ALSA sharing on a temporary virtual card only; never select the hardware PCM."""
from studio import shell, probe

SCRIPT = r"""
set -eu
[ "$(uname -r)" = "5.4.180" ]
[ ! -d /sys/module/snd_aloop ]
[ ! -e /proc/asound/card7 ]
[ ! -e /proc/asound/YaGPTLab ]
root=$(mktemp -d /tmp/yagpt-virtual.XXXXXX)
owned=0
cleanup() {
  set +e
  if [ "$owned" = 1 ]; then
    for i in 1 2 3 4 5; do
      [ "$(cat /sys/module/snd_aloop/refcnt)" = 0 ] && break
      sleep 1
    done
    if rmmod snd_aloop; then echo REMOVED; else echo MODULE_BUSY; fi
  fi
  rm -f "$root/alsa.conf" "$root/one" "$root/two" "$root/play.log" "$root/a.log" "$root/split"
  rmdir "$root"
}
trap cleanup EXIT
trap 'exit 1' HUP TERM INT
insmod /lib/modules/5.4.180/kernel/sound/drivers/snd-aloop.ko index=7 id=YaGPTLab pcm_substreams=1
owned=1
test "$(cat /proc/asound/card7/id)" = YaGPTLab
cat > "$root/alsa.conf" <<'CONF'
</usr/share/alsa/alsa.conf>
pcm.lab_out {
 type hw
 card "YaGPTLab"
 device 0
 subdevice 0
}
pcm.lab_in {
 type hw
 card "YaGPTLab"
 device 1
 subdevice 0
}
CONF
export ALSA_CONFIG_PATH="$root/alsa.conf"
export LC_ALL=C
opts="-t raw -f S16_LE -c 8 -r 96000 --period-size=512 --buffer-size=16384"
mkfifo "$root/split"
tee "$root/one" < "$root/split" > "$root/two" &
second=$!
arecord -D lab_in $opts -d 3 2>"$root/a.log" > "$root/split" &
first=$!
usleep 100000
yes ABCDEFGHIJKLMNO 2>/dev/null | aplay -D lab_out $opts -d 4 2>"$root/play.log" &
player=$!
(
 sleep 6
 for pid in "$first" "$second" "$player"; do
   if grep -qaE "lab_in|lab_out|$root/" "/proc/$pid/cmdline" 2>/dev/null; then kill -TERM "$pid"; fi
 done
) &
watch=$!
usleep 300000
head -n 3 /proc/asound/card7/pcm1c/sub0/status || true
wait "$second" || echo B_FAILED
wait "$first" || echo A_FAILED
wait "$player" || echo OUT_FAILED
wait "$watch" || true
for log in play a; do head -c 400 "$root/$log.log"; done
sha256sum "$root/one" "$root/two"
for file in one two; do
 if test -f "$root/$file"; then
   wc -c "$root/$file"
   dd if="$root/$file" bs=16 skip=20000 count=1 2>/dev/null | od -An -tx1
   tail -c 16 "$root/$file" | od -An -tx1
 fi
done
"""
if __name__ == "__main__":
    print(probe())
    result = shell(SCRIPT,timeout=55)
    print(result)
    import re
    hashes = re.findall(r"(?m)^[0-9a-f]{64}", result)
    if len(hashes)!=2 or hashes[0]!=hashes[1] or result.count("4608000 /tmp/")!=2 or 'FAILED' in result or 'REMOVED' not in result or result.count('41 42 43 44 45 46 47 48 49 4a 4b 4c 4d 4e 4f 0a')!=4:
        raise SystemExit('Not confirmed')
