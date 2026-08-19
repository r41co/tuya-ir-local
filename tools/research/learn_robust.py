#!/usr/bin/env python3
"""IR learn with heartbeat + auto-reconnect.

Root cause of the earlier failure, from the raw capture: the hub ACKs the
study command (cmd=0x0d, retcode 0) and then CLOSES the socket. A learned code
is reported asynchronously, so if we are not connected when the user presses
the button, the report is lost forever.

Fix: hold the session open with heartbeats, and if the hub still drops us,
reconnect and re-arm study immediately. We read the socket raw so that ACK
frames (empty payload, which tinytuya surfaces as the misleading Err 904
'Unexpected Payload') do not get confused with real DP reports.
"""
import json
import select
import sys
import time

import tinytuya
from tinytuya.core.message_helper import unpack_message, parse_header

import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
from _common import load_config  # noqa: E402

cfg = load_config()["hub"]
DURATION = int(sys.argv[1]) if len(sys.argv) > 1 else 90
NAME = sys.argv[2] if len(sys.argv) > 2 else "captured"
HEARTBEAT_EVERY = 5.0

DP_LEARN_CANDIDATES = ("202", "2")


def make():
    d = tinytuya.Device(cfg["id"], cfg["ip"], cfg["key"], version=3.5)
    d.set_socketTimeout(5)
    d.set_socketRetryLimit(1)
    d.set_socketPersistent(True)
    return d


def arm(d):
    """Enter study mode. study_exit first clears a stale session."""
    d._send_receive(d.generate_payload(tinytuya.CONTROL,
                    {"201": json.dumps({"control": "study_exit"})}), getresponse=False)
    time.sleep(0.5)
    d._send_receive(d.generate_payload(tinytuya.CONTROL,
                    {"201": json.dumps({"control": "study"})}), getresponse=False)


def parse_frames(raw, key):
    """Yield decoded JSON payloads from possibly-concatenated frames."""
    buf = raw
    while len(buf) >= 20:
        try:
            hdr = parse_header(buf)
        except Exception:
            return
        frame, buf = buf[:hdr.total_length], buf[hdr.total_length:]
        try:
            msg = unpack_message(frame, hmac_key=key)
        except Exception:
            continue
        if not msg.payload:
            continue                      # ACK -- expected, not interesting
        # 3.5 STATUS reports prepend a 15-byte protocol header ("3.5" + seq/etc)
        # before the JSON body, so slice from the first brace rather than
        # assuming the payload starts clean.
        body = msg.payload
        brace = body.find(b"{")
        if brace < 0:
            print(f"    [no JSON in payload: {body[:80]!r}]")
            continue
        try:
            yield json.loads(body[brace:].decode("utf8"))
        except Exception as e:
            print(f"    [unparseable: {e} :: {body[brace:brace+120]!r}]")


print(f"[*] learning for up to {DURATION}s, heartbeat every {HEARTBEAT_EVERY}s")
print(">>> POINT THE REMOTE AT THE HUB AND PRESS THE BUTTON (repeatedly is fine) <<<\n")

deadline = time.time() + DURATION
code = None
reconnects = 0
d = None

while time.time() < deadline and not code:
    try:
        if d is None:
            d = make()
            arm(d)
            if reconnects:
                print(f"[*] reconnected (#{reconnects}), study re-armed")
            else:
                print("[*] connected, study armed")
        sock = d.socket
        if sock is None:
            raise OSError("no socket")

        last_hb = time.time()
        while time.time() < deadline:
            r, _, _ = select.select([sock], [], [], 1.0)
            if r:
                raw = sock.recv(8192)
                if not raw:
                    raise OSError("device closed connection")
                for obj in parse_frames(raw, d.local_key):
                    print(f"    <frame> {json.dumps(obj)[:400]}")
                    dps = obj.get("dps") or (obj.get("data") or {}).get("dps") or {}
                    for dp in DP_LEARN_CANDIDATES:
                        if dp in dps and isinstance(dps[dp], str) and len(dps[dp]) > 8:
                            code = dps[dp]
                            print(f"\n[+] LEARNED CODE on DP {dp}")
                            break
                    if code:
                        break
            if code:
                break
            if time.time() - last_hb >= HEARTBEAT_EVERY:
                d._send_receive(d.generate_payload(tinytuya.HEART_BEAT), getresponse=False)
                last_hb = time.time()
    except Exception as e:
        print(f"[!] {type(e).__name__}: {e} -- reconnecting")
        try:
            d.close()
        except Exception:
            pass
        d = None
        reconnects += 1
        time.sleep(1.0)

if d:
    try:
        d._send_receive(d.generate_payload(tinytuya.CONTROL,
                        {"201": json.dumps({"control": "study_exit"})}), getresponse=False)
        d.close()
    except Exception:
        pass

print(f"\n[*] reconnects: {reconnects}")
if not code:
    print("[!] no code captured")
    sys.exit(1)

print(f"\n[+] BASE64: {code}\n")
try:
    from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR
    pulses = IR.base64_to_pulses(code)
    print(f"[+] {len(pulses)} pulses, first 16: {pulses[:16]}")
except Exception as e:
    print(f"[!] decode failed: {e}")

store = {}
try:
    store = json.load(open("codes.json"))
except Exception:
    pass
store[NAME] = code
json.dump(store, open("codes.json", "w"), indent=2)
print(f"[+] saved as '{NAME}' -> codes.json")
