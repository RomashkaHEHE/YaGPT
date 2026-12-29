"""Random-phase brightness sweep for the 45 white LEDs on the Midi."""
import argparse
import math
import random
import time

from studio import PARTS, Stream, encode_frame, probe


def run(seconds, period):
    phases = [random.random() * math.tau for _ in PARTS]
    probe()
    stream = Stream("display")
    start = time.monotonic()
    frames = 0
    try:
        while (elapsed := time.monotonic() - start) < seconds:
            angle = math.tau * elapsed / period
            levels = [round(160 * (0.5 + 0.5 * math.sin(angle + p)) ** 2)
                      for p in phases]
            stream.send(encode_frame("display", levels))
            frames += 1
            if frames == 1:
                print(f"Active: {len(levels)} segments, {seconds}s, period {period}s", flush=True)
            time.sleep(max(0, start + elapsed + 1 / 30 - time.monotonic()))
    finally:
        stream.send("stop")
        print(f"Restored after {frames} frames.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=90)
    parser.add_argument("--period", type=float, default=4)
    args = parser.parse_args()
    if not (0 < args.seconds <= 3600 and 1 <= args.period <= 120):
        parser.error("Use 0 < seconds <= 3600 and 1 <= period <= 120.")
    run(args.seconds, args.period)
