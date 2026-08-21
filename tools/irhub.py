#!/usr/bin/env python3
"""Local control for a Tuya Smart IR hub — no cloud, no HACS.

Established facts about this hub (see FINDINGS.md for the evidence):
  * protocol 3.5 (AES-GCM, 0x6699 framing); the supplied local key is correct
  * it does NOT answer status()/DP_QUERY — replies 'json obj data unvalid'.
    That is normal for gateway-class Tuya devices and is not a fault. Control
    and status are independent; only control matters for an IR blaster.
  * it hangs up right after ACKing a command, so anything that waits for an
    async report must heartbeat and reconnect.
  * IR send = DP 201 (JSON blob), learned code = DP 202 (base64 pulses).
"""
import argparse
import json
import os
import select
import sys
import time

import tinytuya
from tinytuya.core.message_helper import unpack_message, parse_header
from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

# Put this file's directory on the path before importing its siblings, so the
# tool runs from anywhere rather than only from inside tools/.
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import godrej  # noqa: E402
from _common import CODES, load_config  # noqa: E402

HUB = load_config()["hub"]

DP_SEND = "201"
DP_LEARN_CANDIDATES = ("202", "2")
HEARTBEAT_EVERY = 5.0


def connect():
    d = tinytuya.Device(HUB["id"], HUB["ip"], HUB["key"], version=HUB["version"] or 3.5)
    d.set_socketTimeout(5)
    d.set_socketRetryLimit(1)
    d.set_socketPersistent(True)
    return d


def send_dp201(d, obj):
    d._send_receive(
        d.generate_payload(tinytuya.CONTROL, {DP_SEND: json.dumps(obj)}),
        getresponse=False,
    )


def parse_frames(raw, key):
    """Decode possibly-concatenated frames, tolerating the 3.5 protocol header."""
    buf = raw
    while len(buf) >= 20:
        try:
            hdr = parse_header(buf)
        except Exception:
            return
        frame, buf = buf[: hdr.total_length], buf[hdr.total_length :]
        try:
            msg = unpack_message(frame, hmac_key=key)
        except Exception:
            continue
        if not msg.payload:
            continue  # bare ACK
        brace = msg.payload.find(b"{")
        if brace < 0:
            continue
        try:
            yield json.loads(msg.payload[brace:].decode("utf8"))
        except Exception:
            continue


def extract_dps(obj):
    """dps sits under 'data' on 3.5 reports, but at top level on some frames."""
    if not isinstance(obj, dict):
        return {}
    if isinstance(obj.get("dps"), dict):
        return obj["dps"]
    data = obj.get("data")
    if isinstance(data, dict) and isinstance(data.get("dps"), dict):
        return data["dps"]
    return {}


def load_codes(path):
    try:
        return json.load(open(path))
    except Exception:
        return {}


# ---------------------------------------------------------------- commands


def cmd_learn(args):
    print(f"[*] learning up to {args.timeout}s (heartbeat {HEARTBEAT_EVERY}s, auto-reconnect)")
    print(">>> POINT THE REMOTE AT THE HUB AND PRESS THE BUTTON <<<\n")

    deadline = time.time() + args.timeout
    code, reconnects, d = None, 0, None

    while time.time() < deadline and not code:
        try:
            if d is None:
                d = connect()
                send_dp201(d, {"control": "study_exit"})
                time.sleep(0.5)
                send_dp201(d, {"control": "study"})
                print("[*] connected, study armed" if not reconnects
                      else f"[*] reconnected (#{reconnects}), study re-armed")
            sock = d.socket
            if sock is None:
                raise OSError("no socket")

            last_hb = time.time()
            while time.time() < deadline and not code:
                r, _, _ = select.select([sock], [], [], 1.0)
                if r:
                    raw = sock.recv(8192)
                    if not raw:
                        raise OSError("device closed connection")
                    for obj in parse_frames(raw, d.local_key):
                        for dp in DP_LEARN_CANDIDATES:
                            v = extract_dps(obj).get(dp)
                            if isinstance(v, str) and len(v) > 8:
                                code = v
                                print(f"[+] learned code on DP {dp}")
                                break
                if not code and time.time() - last_hb >= HEARTBEAT_EVERY:
                    d._send_receive(d.generate_payload(tinytuya.HEART_BEAT), getresponse=False)
                    last_hb = time.time()
        except Exception as e:
            print(f"[!] {type(e).__name__}: {e} — reconnecting")
            try:
                d.close()
            except Exception:
                pass
            d, reconnects = None, reconnects + 1
            time.sleep(1.0)

    if d:
        try:
            send_dp201(d, {"control": "study_exit"})
            d.close()
        except Exception:
            pass

    if not code:
        print(f"\n[!] nothing captured ({reconnects} reconnects)")
        return 1

    print(f"\n[+] BASE64:\n{code}\n")
    try:
        pulses = IR.base64_to_pulses(code)
        print(f"[+] {len(pulses)} pulses; first 16: {pulses[:16]}")
    except Exception as e:
        print(f"[!] pulse decode failed: {e}")

    store = load_codes(args.save)
    store[args.name] = code
    json.dump(store, open(args.save, "w"), indent=2)
    print(f"[+] saved '{args.name}' -> {args.save}")
    return 0


def cmd_send(args):
    code = args.code
    if args.name:
        store = load_codes(args.codes)
        if args.name not in store:
            print(f"[!] '{args.name}' not in {args.codes}. Known: {list(store)}")
            return 1
        code = store[args.name]
    if not code:
        print("[!] give a base64 code or -n NAME")
        return 1

    d = connect()
    try:
        for i in range(args.repeat):
            send_dp201(d, {"control": "send_ir", "head": "", "key1": "1" + code, "type": 0})
            print(f"[+] sent ({i+1}/{args.repeat})")
            if i + 1 < args.repeat:
                time.sleep(args.delay)
        time.sleep(0.4)
        return 0
    finally:
        try:
            d.close()
        except Exception:
            pass


def cmd_ac(args):
    """Synthesize a Godrej/Gree AC frame for the requested state and transmit it.

    No learning needed: the protocol is Gree and fully known, so any
    (power, mode, temp, fan, swing, turbo) combination is generated on demand.
    See godrej.py.
    """
    power = not args.off
    kwargs = dict(power=power, mode=args.mode, temp=args.temp, fan=args.fan,
                  swing=args.swing, turbo=args.turbo, sleep=args.sleep)
    code = godrej.encode(**kwargs)
    print(f"[*] {godrej.describe(godrej.build_state(**kwargs))}")
    print(f"[*] {len(code)} char code")

    d = connect()
    try:
        for i in range(args.repeat):
            send_dp201(d, {"control": "send_ir", "head": "", "key1": "1" + code, "type": 0})
            print(f"[+] transmitted ({i+1}/{args.repeat})")
            if i + 1 < args.repeat:
                time.sleep(args.delay)
        time.sleep(0.4)
        return 0
    finally:
        try:
            d.close()
        except Exception:
            pass


def cmd_list(args):
    store = load_codes(args.codes)
    if not store:
        print(f"[!] no codes in {args.codes}")
        return 1
    print(f"{len(store)} code(s) in {args.codes}:")
    for k, v in store.items():
        print(f"  {k:<24} {len(v):>5} chars")
    return 0


p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sub = p.add_subparsers(dest="cmd", required=True)

a = sub.add_parser("learn", help="capture a button from a physical remote")
a.add_argument("name", help="name to save it under")
a.add_argument("-t", "--timeout", type=int, default=60)
a.add_argument("-s", "--save", default=str(CODES))
a.set_defaults(func=cmd_learn)

b = sub.add_parser("send", help="transmit a saved or raw code")
b.add_argument("code", nargs="?", help="raw base64")
b.add_argument("-n", "--name", help="name from codes.json")
b.add_argument("-c", "--codes", default=str(CODES))
b.add_argument("-r", "--repeat", type=int, default=1)
b.add_argument("-d", "--delay", type=float, default=0.4)
b.set_defaults(func=cmd_send)

c = sub.add_parser("list", help="list saved codes")
c.add_argument("-c", "--codes", default=str(CODES))
c.set_defaults(func=cmd_list)

e = sub.add_parser("ac", help="control the Godrej/Gree AC by state (no learning needed)")
e.add_argument("-T", "--temp", type=float, default=24,
               help=f"{godrej.TEMP_MIN}-{godrej.TEMP_MAX} degC")
e.add_argument("-m", "--mode", default="cool", choices=godrej.MODES,
               help="dry = the remote's HUMID, fan_only = its BLOW")
e.add_argument("-f", "--fan", default="auto", choices=["auto", "low", "med", "medium", "high"])
e.add_argument("-w", "--swing", default="last position", choices=godrej.SWING_NAMES)
e.add_argument("--turbo", action="store_true", help="the remote's TURBO")
e.add_argument("--sleep", action="store_true")
e.add_argument("--off", action="store_true", help="turn the AC off")
e.add_argument("-r", "--repeat", type=int, default=1)
e.add_argument("-d", "--delay", type=float, default=0.4)
e.set_defaults(func=cmd_ac)

args = p.parse_args()
sys.exit(args.func(args))
