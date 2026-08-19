#!/usr/bin/env python3
"""Brute-force the Tuya protocol version by attempting a real status() on each.

The device never advertises its version over TCP, so the only reliable test is:
negotiate a session at version X and see whether the reply decrypts into valid
JSON. A wrong version fails at the decrypt/HMAC step, not at the socket level,
so connection success alone proves nothing -- we require parsed 'dps'.
"""
import json
import sys

import tinytuya

import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
from _common import load_config  # noqa: E402

cfg = load_config()["hub"]
VERSIONS = (3.1, 3.2, 3.3, 3.4, 3.5)

print(f"target {cfg['ip']}  id={cfg['id']}\n")
working = []
for ver in VERSIONS:
    d = tinytuya.Device(cfg["id"], cfg["ip"], cfg["key"], version=ver)
    d.set_socketTimeout(5)
    d.set_socketRetryLimit(1)
    try:
        status = d.status()
    except Exception as e:
        print(f"  v{ver}: EXCEPTION {type(e).__name__}: {e}")
        continue
    finally:
        try:
            d.close()
        except Exception:
            pass

    if isinstance(status, dict) and "dps" in status:
        print(f"  v{ver}: *** SUCCESS *** dps={json.dumps(status['dps'])}")
        working.append((ver, status))
    else:
        print(f"  v{ver}: no dps -> {status}")

print()
if working:
    ver, status = working[0]
    print(f"[+] protocol version = {ver}")
    print(f"[+] dps keys        = {sorted(status['dps'].keys())}")
    ctype = 1 if "201" in status["dps"] else (2 if "1" in status["dps"] else "?")
    print(f"[+] IR control_type  = {ctype}  (1 = DPS 201/202, 2 = DPS 1-13)")
else:
    # Kept deliberately: on a gateway-class hub NONE of these succeed, because
    # the device refuses status queries entirely. That is not a key problem --
    # chasing it as one is the exact wrong turn this project started with.
    # raw_probe.py is what actually identifies the protocol version.
    print("[!] no version answered a status query.")
    print("    On this hub that is EXPECTED and does not mean the key is wrong:")
    print("    gateway-class devices reject DP_QUERY ('json obj data unvalid').")
    print("    Run raw_probe.py to identify the protocol version from the wire,")
    print("    and see docs/PROTOCOL.md for the full explanation.")
    sys.exit(1)
