#!/usr/bin/env python3
"""Exercise the HA integration's transport against the real hub.

The unit tests cover parsing and entity contracts; this covers the part that
only hardware can prove: the worker thread genuinely connects, serializes a
send, and shuts down cleanly.
"""
import importlib.util
import pathlib
import sys
import time
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _common import ROOT, TOOLS, load_config  # noqa: E402

# Load hub.py + const.py without importing Home Assistant.
pkg = types.ModuleType("tuya_ir_stub")
pkg.__path__ = [str(ROOT / "custom_components" / "tuya_ir")]
sys.modules["tuya_ir_stub"] = pkg
for name in ("const", "hub"):
    spec = importlib.util.spec_from_file_location(
        f"tuya_ir_stub.{name}", str(ROOT / "custom_components" / "tuya_ir" / f"{name}.py")
    )
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "tuya_ir_stub"
    sys.modules[f"tuya_ir_stub.{name}"] = mod
    spec.loader.exec_module(mod)
hub_mod = sys.modules["tuya_ir_stub.hub"]

sys.path.insert(0, str(TOOLS))
import godrej  # noqa: E402

cfg = load_config()["hub"]
states = []

hub = hub_mod.TuyaIRHub(
    host=cfg["ip"],
    device_id=cfg["id"],
    local_key=cfg["key"],
    protocol=cfg["version"],
    on_availability=lambda v: states.append(v),
)

print("[1] test_connection() -- the config-flow validation path")
try:
    hub.test_connection()
    print("    PASS: session negotiated (proves host, id, key and version)")
except Exception as e:
    print(f"    FAIL: {type(e).__name__}: {e}")
    sys.exit(1)

print("\n[2] start() worker thread")
hub.start()
deadline = time.time() + 15
while not hub.available and time.time() < deadline:
    time.sleep(0.3)
print(f"    available={hub.available}  availability callbacks={states}")
if not hub.available:
    print("    FAIL: never became available")
    hub.stop()
    sys.exit(1)
print("    PASS")

print("\n[3] send() a synthesized frame through the queue (27C, fan low)")
code = godrej.encode(power=True, mode="cool", temp=27, fan="low", swing="auto")
t0 = time.time()
try:
    hub.send(code)
    print(f"    PASS: transmitted in {time.time()-t0:.2f}s")
except Exception as e:
    print(f"    FAIL: {type(e).__name__}: {e}")
    hub.stop()
    sys.exit(1)

print("\n[4] session survives past the hub's idle-disconnect window")
time.sleep(12)
print(f"    available={hub.available} after 12s idle (heartbeat working)")
if not hub.available:
    print("    FAIL: dropped")
    hub.stop()
    sys.exit(1)
print("    PASS")

print("\n[5] stop() shuts the worker down cleanly")
hub.stop()
print("    PASS")

print("\nlive transport OK")
