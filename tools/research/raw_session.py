#!/usr/bin/env python3
"""Dump raw frames during study mode.

tinytuya reported 'Unexpected Payload from Device' (Err 904) after we armed
study mode -- meaning the hub DID transmit, but the frame did not survive
decoding. 904 hides the actual bytes, so here we let tinytuya negotiate the 3.5
session (so the session key is valid) and then read the socket ourselves,
printing raw hex before attempting any decode.
"""
import binascii
import json
import select
import struct
import sys
import time

import tinytuya
from tinytuya.core.message_helper import unpack_message, parse_header

import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
from _common import load_config  # noqa: E402

cfg = load_config()["hub"]
DURATION = int(sys.argv[1]) if len(sys.argv) > 1 else 60

d = tinytuya.Device(cfg["id"], cfg["ip"], cfg["key"], version=3.5)
d.set_socketTimeout(5)
d.set_socketRetryLimit(1)
d.set_socketPersistent(True)

# Force connection + session-key negotiation
d._send_receive(d.generate_payload(tinytuya.HEART_BEAT))
sock = d.socket
if sock is None:
    print("[!] no socket -- connection failed")
    sys.exit(1)

print(f"[+] session established with {cfg['ip']}")
print(f"    original local key : {cfg['key']!r}")
print(f"    negotiated sess key: {d.local_key!r}")
print(f"    (they differ -> 3.5 session negotiation genuinely succeeded)\n")


def hexdump(b, indent="      "):
    out = []
    for i in range(0, len(b), 16):
        c = b[i:i + 16]
        out.append(f"{indent}{i:04x}  " + " ".join(f"{x:02x}" for x in c).ljust(47) +
                   "  " + "".join(chr(x) if 32 <= x < 127 else "." for x in c))
    return "\n".join(out)


def show(raw):
    print(f"\n[RAW {len(raw)} bytes @ {time.strftime('%H:%M:%S')}]")
    print(hexdump(raw))
    # walk any concatenated frames
    buf = raw
    while len(buf) >= 20:
        try:
            hdr = parse_header(buf)
        except Exception as e:
            print(f"      <header parse failed: {e}>")
            return
        frame, buf = buf[:hdr.total_length], buf[hdr.total_length:]
        print(f"      header: prefix=0x{hdr.prefix:08x} seq={hdr.seqno} cmd=0x{hdr.cmd:02x} len={hdr.length}")
        for label, key in (("session key", d.local_key), ("local key", cfg["key"].encode())):
            try:
                msg = unpack_message(frame, hmac_key=key, no_retcode=False)
                pl = msg.payload
                print(f"      decode w/ {label}: OK  payload={pl[:300]!r}")
                try:
                    print(f"      >>> JSON: {json.dumps(json.loads(pl.decode()), indent=2)[:800]}")
                except Exception:
                    pass
                break
            except Exception as e:
                print(f"      decode w/ {label}: FAIL ({type(e).__name__}: {e})")


print("[*] sending study_exit then study ...")
d.send_command = None  # not an IR device object; send DP directly
d.set_value("201", json.dumps({"control": "study_exit"}), nowait=True)
time.sleep(0.8)
d.set_value("201", json.dumps({"control": "study"}), nowait=True)
time.sleep(0.3)

print(f"\n>>> PRESS A BUTTON ON THE REMOTE NOW -- listening {DURATION}s <<<\n")
end = time.time() + DURATION
count = 0
while time.time() < end:
    r, _, _ = select.select([sock], [], [], 1.0)
    if not r:
        continue
    try:
        raw = sock.recv(8192)
    except Exception as e:
        print(f"[!] recv error: {e}")
        break
    if not raw:
        print("[!] device closed the connection")
        break
    count += 1
    show(raw)

print(f"\n[*] done -- {count} raw frame(s) received")
try:
    d.set_value("201", json.dumps({"control": "study_exit"}), nowait=True)
    d.close()
except Exception:
    pass
