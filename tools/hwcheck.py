#!/usr/bin/env python3
"""Drive a real appliance through the integration's own hub and codec.

`live_check.py` proves the transport works. This proves the *frames* work, by
putting the appliance into states a human can verify by eye or ear. It imports
the shipped `TuyaIRHub` and the shipped codec registry rather than
reimplementing either, so a pass here is a pass for what users actually run.

    python tools/hwcheck.py fan       # A/B the two fan extremes, audibly
    python tools/hwcheck.py modes     # cool -> humid -> blow
    python tools/hwcheck.py turbo     # turbo off -> on
    python tools/hwcheck.py swing     # step the louvre through its positions
    python tools/hwcheck.py send --mode cool --temp 24 --fan low
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))

from _common import load_config  # noqa: E402
from custom_components.tuya_ir import codecs  # noqa: E402
from custom_components.tuya_ir.hub import TuyaIRHub  # noqa: E402

HUB = load_config()["hub"]
GAP = 18.0  # long enough for the compressor/fan to visibly settle between steps


def connect():
    hub = TuyaIRHub(
        host=HUB["ip"], device_id=HUB["id"], local_key=HUB["key"],
        protocol=HUB.get("version") or 3.5,
    )
    hub.start()
    for _ in range(100):
        if hub.available:
            return hub
        time.sleep(0.1)
    hub.stop()
    sys.exit("[!] hub never became available")


def step(hub, codec, label, *, gap=GAP, **state):
    full = dict(power=True, hvac_mode="cool", temp=24, fan="auto",
                swing="last position", preset="none")
    full.update(state)
    hub.send(codec.encode(**full))
    print(f"  >>> {label}")
    print(f"      sent: {full['hvac_mode']} {full['temp']}C fan={full['fan']} "
          f"swing={full['swing']} preset={full['preset']}")
    if gap:
        time.sleep(gap)


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-c", "--codec", default="godrej_ac")
    p.add_argument("-g", "--gap", type=float, default=GAP,
                   help="seconds between steps, to let the unit settle")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("fan", "modes", "turbo", "swing"):
        sub.add_parser(name)
    s = sub.add_parser("send")
    s.add_argument("--mode", default="cool")
    s.add_argument("--temp", type=float, default=24)
    s.add_argument("--fan", default="auto")
    s.add_argument("--swing", default="last position")
    s.add_argument("--preset", default="none")
    args = p.parse_args()

    codec = codecs.get(args.codec)
    hub = connect()
    print(f"[+] connected to {HUB['ip']}, codec '{codec.name}'\n")
    try:
        if args.cmd == "fan":
            # Three steps, not two: one transition can be missed or explained
            # away by the compressor settling, two in opposite directions
            # cannot. Everything but fan speed is held constant.
            print("Listen to the fan. Expect: quiet -> LOUD -> quiet.")
            print("If it goes loud -> quiet -> loud, the fan values are rotated.\n")
            t0 = time.time()
            for n, speed in ((1, "low"), (2, "high"), (3, "low")):
                step(hub, codec, f"t+{time.time()-t0:4.0f}s  step {n}: fan = {speed.upper()}",
                     fan=speed, gap=args.gap if n < 3 else 0)
        elif args.cmd == "modes":
            print("Watch the mode indicator on the unit.\n")
            step(hub, codec, "COOL  (snowflake)", hvac_mode="cool")
            step(hub, codec, "HUMID (water drop)", hvac_mode="dry")
            step(hub, codec, "BLOW  (fan only)", hvac_mode="fan_only", gap=0)
        elif args.cmd == "turbo":
            step(hub, codec, "turbo OFF", fan="low", preset="none")
            step(hub, codec, "turbo ON (fan should surge)", fan="low",
                 preset="boost", gap=0)
        elif args.cmd == "swing":
            for name in codec.swing_modes[1:]:  # skip "last position"
                step(hub, codec, f"swing = {name}", swing=name, gap=6.0)
        else:
            step(hub, codec, "manual", hvac_mode=args.mode, temp=args.temp,
                 fan=args.fan, swing=args.swing, preset=args.preset, gap=0)
        print("\n[+] done")
    finally:
        hub.stop()


if __name__ == "__main__":
    main()
