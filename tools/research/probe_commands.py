#!/usr/bin/env python3
"""Session is proven good (3.5 negotiates). Now find the query shape the hub accepts.

'json obj data unvalid' means the device decrypted us fine but rejected the JSON
body -- so we walk the plausible command/payload combinations. Each attempt uses
a fresh connection because a rejected frame often makes the device hang up.
"""
import json
import time
import traceback

import tinytuya
from tinytuya.core import command_types as CT

import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
from _common import load_config  # noqa: E402

cfg = load_config()
HUB = cfg["hub"]
SUB = cfg["subdevices"]["godrej_ac"]["id"]

CMD_NAMES = {v: k for k, v in vars(CT).items() if isinstance(v, int) and k.isupper()}


def new_dev(dev_type="default", cid=None):
    d = tinytuya.Device(HUB["id"], HUB["ip"], HUB["key"],
                        dev_type=dev_type, version=3.5, cid=cid)
    d.set_socketTimeout(6)
    d.set_socketRetryLimit(1)
    d.set_socketPersistent(True)
    return d


def attempt(label, command, *, dev_type="default", cid=None, data=None, raw=None, reqType=None):
    print(f"\n--- {label}")
    print(f"    cmd=0x{command:02x} ({CMD_NAMES.get(command,'?')}) dev_type={dev_type} cid={cid} data={data}")
    d = None
    try:
        d = new_dev(dev_type, cid)
        payload = d.generate_payload(command, data=data, rawData=raw, reqType=reqType)
        result = d._send_receive(payload)
        print(f"    -> {json.dumps(result, default=str)[:400]}")
        if isinstance(result, dict) and "dps" in result:
            print("    ***** DPS RECEIVED *****")
            return result
    except Exception as e:
        print(f"    !! {type(e).__name__}: {e}")
    finally:
        if d:
            try:
                d.close()
            except Exception:
                pass
        time.sleep(0.4)
    return None


hits = []

r = attempt("1. DP_QUERY 0x0a, default payload", CT.DP_QUERY)
if r: hits.append(("DP_QUERY default", r))

r = attempt("2. DP_QUERY_NEW 0x10, v3.5 empty payload", CT.DP_QUERY_NEW, dev_type="v3.5")
if r: hits.append(("DP_QUERY_NEW v3.5", r))

r = attempt("3. DP_QUERY as dev_type=v3.5 (what status() does)", CT.DP_QUERY, dev_type="v3.5")
if r: hits.append(("DP_QUERY v3.5", r))

r = attempt("4. CONTROL_NEW 0x0d probe (device22 style)", CT.DP_QUERY, dev_type="device22")
if r: hits.append(("device22", r))

r = attempt("5. DP_QUERY with cid=sub-device", CT.DP_QUERY, dev_type="zigbee", cid=SUB)
if r: hits.append(("zigbee cid", r))

r = attempt("6. DP_QUERY_NEW with cid=sub-device (v3.5 zigbee)", CT.DP_QUERY_NEW, dev_type="zigbee_v3.5", cid=SUB)
if r: hits.append(("zigbee_v3.5 cid", r))

r = attempt("7. LAN_GW_ACTIVE 0x1f (gateway announce)", 0x1f)
if r: hits.append(("LAN_GW_ACTIVE", r))

r = attempt("8. HEART_BEAT 0x09 (liveness sanity check)", CT.HEART_BEAT)
if r: hits.append(("HEART_BEAT", r))

# subdev_query is the documented way to enumerate a gateway's children
print("\n--- 9. subdev_query() (enumerate gateway children)")
try:
    d = new_dev()
    print(f"    nowait=False -> {json.dumps(d.subdev_query(), default=str)[:600]}")
    d.close()
except Exception as e:
    print(f"    !! {type(e).__name__}: {e}")

print("\n\n================ SUMMARY ================")
if hits:
    for name, r in hits:
        print(f"  WORKS: {name} -> dps={json.dumps(r.get('dps'))}")
else:
    print("  no combination returned dps")
