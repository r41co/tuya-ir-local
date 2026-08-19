#!/usr/bin/env python3
"""Status queries fail on many Tuya gateways by design. Control may still work.

This tests the WRITE path, which is the one that actually matters for an IR
blaster: we push a JSON command into DP 201 and watch for an ACK rather than a
status report. A CONTROL frame that is accepted (retcode 0, no error string)
proves local control works even though status() never will.
"""
import json
import time

import tinytuya
from tinytuya.core import command_types as CT

import pathlib as _pathlib
import sys as _sys

_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[1]))
from _common import load_config  # noqa: E402

cfg = load_config()["hub"]

tinytuya.set_debug(False)


def mkdev(dev_type="default"):
    d = tinytuya.Device(cfg["id"], cfg["ip"], cfg["key"], dev_type=dev_type, version=3.5)
    d.set_socketTimeout(6)
    d.set_socketRetryLimit(1)
    d.set_socketPersistent(True)
    return d


def try_write(label, dp, value, dev_type="default"):
    print(f"\n--- {label}")
    print(f"    DP {dp} = {value!r}  (dev_type={dev_type})")
    d = None
    try:
        d = mkdev(dev_type)
        res = d.set_value(dp, value, nowait=False)
        print(f"    -> {json.dumps(res, default=str)[:300]}")
        err = isinstance(res, dict) and "Error" in res
        if not err:
            print("    ***** COMMAND ACCEPTED *****")
        return not err
    except Exception as e:
        print(f"    !! {type(e).__name__}: {e}")
        return False
    finally:
        if d:
            try:
                d.close()
            except Exception:
                pass
        time.sleep(0.5)


# control_type 1 -> the hub takes a JSON blob in DP 201.
# 'study' arms learning mode; it is the safest possible probe because it
# emits no IR and is trivially reversible with study_exit.
ok1 = try_write("A: control_type 1 -- DP201 study (arm IR learning)",
                "201", json.dumps({"control": "study"}))

ok2 = try_write("B: control_type 1 -- DP201 study_exit",
                "201", json.dumps({"control": "study_exit"}))

# control_type 2 -> newer firmware uses DP 1 as a mode string.
ok3 = try_write("C: control_type 2 -- DP1 = 'study'", "1", "study")
ok4 = try_write("D: control_type 2 -- DP1 = 'study_exit'", "1", "study_exit")

print("\n\n================ SUMMARY ================")
print(f"  control_type 1 (DP 201/202) write accepted : {ok1 or ok2}")
print(f"  control_type 2 (DP 1-13)    write accepted : {ok3 or ok4}")
