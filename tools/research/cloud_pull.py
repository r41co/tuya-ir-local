#!/usr/bin/env python3
"""One-time cloud extraction of IR codes -> local base64, then never touch cloud again.

Why this exists: an AC remote is STATEFUL. Every press transmits the entire
state (power+mode+temp+fan+swing) as one burst, so 'temperature up' is not a
code you can learn once -- there is a distinct code per combination, often
hundreds. Hand-learning that is impractical.

Tuya's cloud already holds the full decoded codeset for your Godrej remote.
So: pull every key's IR code ONCE over the cloud API, convert the hex the cloud
returns into the base64 the hub's DP 201 expects, and store it locally. After
this runs, control is 100% local and the cloud can be firewalled off.

Needs Tuya IoT Platform credentials (iot.tuya.com -> Cloud -> Development):
  export TUYA_API_KEY=...  TUYA_API_SECRET=...  TUYA_API_REGION=in
Region is one of: cn, us, eu, in
"""
import json
import os
import sys

import tinytuya
from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice as IR

import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
from _common import load_config  # noqa: E402

cfg = load_config()
HUB_ID = cfg["hub"]["id"]
SUB_ID = cfg["subdevices"]["godrej_ac"]["id"]

KEY = os.environ.get("TUYA_API_KEY")
SECRET = os.environ.get("TUYA_API_SECRET")
REGION = os.environ.get("TUYA_API_REGION", "in")

if not (KEY and SECRET):
    print(__doc__)
    sys.exit("[!] set TUYA_API_KEY and TUYA_API_SECRET first")

c = tinytuya.Cloud(apiRegion=REGION, apiKey=KEY, apiSecret=SECRET, apiDeviceID=HUB_ID)
if not getattr(c, "token", None):
    sys.exit(f"[!] cloud auth failed: {getattr(c, 'error', 'unknown')}")
print(f"[+] authenticated to Tuya cloud region '{REGION}'")


def get(path):
    r = c.cloudrequest(path)
    if not isinstance(r, dict) or not r.get("success"):
        print(f"    [!] {path} -> {json.dumps(r)[:300]}")
        return None
    return r.get("result")


print(f"\n[*] listing remotes bound to IR hub {HUB_ID}")
remotes = get(f"/v2.0/infrareds/{HUB_ID}/remotes")
if remotes is None:
    sys.exit("[!] could not list remotes -- check the hub is in this cloud project")

for r in remotes:
    print(f"    remote_id={r.get('remote_id')}  name={r.get('remote_name')}  "
          f"brand={r.get('brand_name')}  category={r.get('category_id')}")

target = SUB_ID
if not any(r.get("remote_id") == target for r in remotes):
    print(f"\n[!] {SUB_ID} not in the remote list -- using every remote found instead")
    targets = [r.get("remote_id") for r in remotes]
else:
    targets = [target]

out = {}
for rid in targets:
    print(f"\n[*] remote {rid}")

    # Learned (DIY) codes -- present when the remote was taught by hand
    lc = get(f"/v2.0/infrareds/{HUB_ID}/remotes/{rid}/learning-codes")
    if lc:
        print(f"    {len(lc)} learning code(s)")
        for item in lc:
            out[f"{rid}:{item.get('key_name') or item.get('key')}"] = {
                "source": "learning-code", "hex": item.get("code"),
            }

    # Library keys -- present when the remote came from Tuya's codeset
    keys = get(f"/v2.0/infrareds/{HUB_ID}/remotes/{rid}/keys")
    if keys:
        kl = keys.get("key_list", keys) if isinstance(keys, dict) else keys
        print(f"    {len(kl)} library key(s)")
        for item in kl:
            if item.get("code"):
                out[f"{rid}:{item.get('key_name') or item.get('key')}"] = {
                    "source": "library", "hex": item.get("code"),
                }

if not out:
    sys.exit("\n[!] no IR codes returned. For library-based AC remotes the codes are "
             "generated server-side per state; see notes in FINDINGS.md")

print(f"\n[*] converting {len(out)} cloud hex code(s) -> local base64")
converted = {}
for name, rec in out.items():
    hexcode = rec.get("hex")
    if not hexcode:
        continue
    try:
        pulses = IR.hex_to_pulses(hexcode)
        converted[name] = IR.pulses_to_base64(pulses)
        print(f"    ok  {name}  ({len(pulses)} pulses)")
    except Exception as e:
        print(f"    !!  {name}: {e}")

json.dump(converted, open("codes_from_cloud.json", "w"), indent=2)
print(f"\n[+] wrote {len(converted)} locally-sendable codes -> codes_from_cloud.json")
print("[+] send any of them with:  ./irhub.py send -n '<name>' -c codes_from_cloud.json")
