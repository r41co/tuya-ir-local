#!/usr/bin/env python3
"""Talk to the device at the wire level and dump exactly what comes back.

Why: tinytuya's high-level status() collapses several very different failures
into one error string. The raw frame header disambiguates them:

  prefix 0x000055AA -> protocol 3.1 / 3.2 / 3.3 / 3.4
  prefix 0x00006699 -> protocol 3.5 (GCM)

and the returned command byte + payload tells us whether the device rejected
our *key* (garbage/HMAC fail) or merely our *request shape* (plaintext error
string like 'json obj data unvalid').
"""
import binascii
import json
import socket
import struct
import time

from tinytuya.core.message_helper import TuyaMessage, pack_message
from tinytuya.core.header import PREFIX_55AA_VALUE, PREFIX_6699_VALUE
from tinytuya.core.crypto_helper import AESCipher

import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
from _common import load_config  # noqa: E402

cfg = load_config()["hub"]
IP, DEVID, KEY = cfg["ip"], cfg["id"], cfg["key"].encode()

PREFIX_55AA = 0x000055AA
PREFIX_6699 = 0x00006699
CMDS = {0x03: "SESS_KEY_NEG_START", 0x04: "SESS_KEY_NEG_RESP", 0x05: "SESS_KEY_NEG_FINISH",
        0x07: "CONTROL", 0x08: "STATUS", 0x09: "HEART_BEAT", 0x0a: "DP_QUERY",
        0x0d: "CONTROL_NEW", 0x10: "DP_QUERY_NEW", 0x12: "LAN_EXT_STREAM",
        0x13: "UPDATEDPS", 0x1f: "LAN_GW_ACTIVE"}


def hexdump(b, indent="        "):
    out = []
    for i in range(0, min(len(b), 160), 16):
        chunk = b[i:i + 16]
        h = " ".join(f"{c:02x}" for c in chunk)
        a = "".join(chr(c) if 32 <= c < 127 else "." for c in chunk)
        out.append(f"{indent}{i:04x}  {h:<47}  {a}")
    if len(b) > 160:
        out.append(f"{indent}... ({len(b)} bytes total)")
    return "\n".join(out)


def describe(resp):
    if len(resp) < 16:
        return "        <too short to parse>"
    prefix = struct.unpack(">I", resp[:4])[0]
    lines = []
    if prefix == PREFIX_6699:
        lines.append(f"        prefix=0x{prefix:08x}  ==> PROTOCOL 3.5 (AES-GCM)")
        seq, cmd = struct.unpack(">II", resp[6:14])
    elif prefix == PREFIX_55AA:
        lines.append(f"        prefix=0x{prefix:08x}  ==> protocol 3.1-3.4 frame")
        seq, cmd, ln = struct.unpack(">III", resp[4:16])
        lines.append(f"        seqno={seq} cmd=0x{cmd:02x} ({CMDS.get(cmd,'?')}) len={ln}")
        rc = struct.unpack(">I", resp[16:20])[0] if ln >= 4 else None
        lines.append(f"        retcode={rc}")
        return "\n".join(lines)
    else:
        lines.append(f"        prefix=0x{prefix:08x}  ==> UNKNOWN/not a Tuya frame")
        return "\n".join(lines)
    lines.append(f"        seqno={seq} cmd=0x{cmd:02x} ({CMDS.get(cmd,'?')})")
    return "\n".join(lines)


def shot(label, payload_bytes, cmd, version, wait=3.0):
    print(f"\n=== {label} ===")
    try:
        s = socket.create_connection((IP, 6668), timeout=6)
    except Exception as e:
        print(f"    connect failed: {e}")
        return None
    s.settimeout(wait)
    try:
        s.sendall(payload_bytes)
        print(f"    sent {len(payload_bytes)} bytes, cmd=0x{cmd:02x} ({CMDS.get(cmd,'?')}) as v{version}")
        time.sleep(0.3)
        resp = b""
        try:
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                resp += chunk
                if len(resp) > 8192:
                    break
        except socket.timeout:
            pass
        if not resp:
            print("    <no response / device closed silently>")
            return None
        print(f"    got {len(resp)} bytes:")
        print(hexdump(resp))
        print(describe(resp))
        return resp
    finally:
        s.close()


print(f"raw probe -> {IP}:6668   devid={DEVID}\n")

# --- 1. Unencrypted DP_QUERY (v3.1 style: payload is plaintext JSON) ---
pl = json.dumps({"gwId": DEVID, "devId": DEVID}, separators=(",", ":")).encode()
msg = TuyaMessage(1, 0x0a, 0, pl, 0, True, PREFIX_55AA_VALUE, False)
shot("A: DP_QUERY plaintext (v3.1 shape)", pack_message(msg), 0x0a, "3.1")

# --- 2. AES-ECB DP_QUERY with the local key (v3.3 shape) ---
cipher = AESCipher(KEY)
pl33 = json.dumps({"gwId": DEVID, "devId": DEVID, "uid": DEVID, "t": str(int(time.time()))},
                  separators=(",", ":")).encode()
msg = TuyaMessage(1, 0x0a, 0, cipher.encrypt(pl33, False), 0, True, PREFIX_55AA_VALUE, False)
shot("B: DP_QUERY AES-ECB w/ local key (v3.3 shape)", pack_message(msg), 0x0a, "3.3")

# --- 3. v3.4 session-key negotiation start (proves key correctness via HMAC) ---
local_nonce = b"0123456789abcdef"
msg = TuyaMessage(1, 0x03, 0, cipher.encrypt(local_nonce, False, pad=True),
                       0, True, PREFIX_55AA_VALUE, True)
shot("C: v3.4 SESS_KEY_NEG_START", pack_message(msg, hmac_key=KEY), 0x03, "3.4")

# --- 4. v3.5 session-key negotiation start (GCM, 6699 frame) ---
msg = TuyaMessage(1, 0x03, 0, local_nonce, 0, True, PREFIX_6699_VALUE, b'0123456789ab')
shot("D: v3.5 SESS_KEY_NEG_START (6699/GCM)", pack_message(msg, hmac_key=KEY), 0x03, "3.5")
