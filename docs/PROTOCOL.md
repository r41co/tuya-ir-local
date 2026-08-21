# Local control of a Tuya Smart IR Hub — findings

Target: a Tuya Smart IR hub on the LAN. Device IDs and addresses below are placeholders; the behaviour is what matters.

## Summary

| Property | Value | Evidence |
|---|---|---|
| Protocol version | **3.5** (AES-GCM, `0x6699` framing) | device replied `cmd=0x04 SESS_KEY_NEG_RESP` to a 3.5 negotiation |
| Local key | **Correct as supplied** | it decrypted our nonce and derived a session key |
| `status()` / DP_QUERY | **Never works — by design** | replies `json obj data unvalid` |
| Control (write) | **Works** | `cmd=0x0d` ACK, retcode 0 |
| IR learn | **Works** | learned code reported on **DP 202** |
| IR synthesis | **Works** | Gree frames generated directly — learning unnecessary |
| IR send | DP **201** | JSON blob, `control_type=1` |

## Why every HACS plugin failed

Three independent reasons, each fatal on its own:

1. **Protocol 3.5 is not backward compatible.** It uses a different frame
   prefix (`0x00006699` vs `0x000055AA`), AES-GCM instead of ECB/CBC, and a
   session-key handshake. Integrations that default to 3.3 fail at the
   handshake and report it as "invalid key" — sending people off to re-pair the
   device and rotate a key that was never wrong.

2. **The hub refuses status queries.** Gateway-class Tuya devices answer
   `DP_QUERY` with `json obj data unvalid`. Most integrations treat a failed
   status poll as "device unreachable" and mark it unavailable — even though
   the write path is fully functional. Status and control are independent here.

3. **The AC is not a local device.** `bf00112233445566778899` is a *cloud-side
   virtual remote*, not a LAN sub-device. Querying the hub with it as `cid`
   returns `devid not found`, and `subdev_query()` returns
   `lan pro not register`. Nothing local will ever expose that ID. The hub is
   a dumb IR cannon; the "AC" exists only in Tuya's cloud.

## Protocol notes worth keeping

**Distinct device error strings** (all returned in-band, decrypted — so seeing
any of them proves your key and session are fine):

| String | Meaning |
|---|---|
| `json obj data unvalid` | request decrypted OK, hub rejects this query shape |
| `devid not found` | hub parsed a `cid` but has no such sub-device |
| `lan pro not register` | hub does not implement the LAN sub-device protocol |

**The hub closes idle connections immediately after ACKing.** Learned codes are
reported *asynchronously*, so a naive learn flow arms study mode, gets hung up
on, and is not connected when the code arrives. Send a heartbeat every ~5s and
reconnect + re-arm on drop.

**3.5 STATUS payloads carry a 15-byte protocol header** (`3.5` + sequence
bytes) before the JSON body. Slice from the first `{` — do not assume the
payload starts clean. Reports arrive as:

```json
{"protocol":4,"t":1787163353,"data":{"dps":{"202":"<base64>"}}}
```

Note `dps` is nested under `data`, not at top level.

**IR code formats and how they convert:**

- **local base64** (DP 201/202) — FastLZ-compressed pulse timings
- **cloud hex** (`c42230112602f401…`) — what the Tuya cloud API returns
- bridge: `hex_to_pulses()` → `pulses_to_base64()` (both in tinytuya's
  `Contrib.IRRemoteControlDevice`)

## The AC: synthesis beats learning

An AC remote is **stateful** — each press transmits the *entire* state
(power + mode + temperature + fan + swing) as one burst. There is no
"temperature up" code; there is a distinct code per combination, hundreds of
them. Learning them by hand is not realistic, and pulling them from Tuya's
cloud codeset is a workaround rather than a fix.

The frame was first reverse-engineered from scratch in
[milindmadhukar/universal-ir](https://github.com/milindmadhukar/universal-ir)
(ESPHome, verified bit-for-bit against 70 captured frames) as an unnamed
"LG-extended" format. That was enough to synthesize cool-mode frames, but the
mode field was never found and the checksum carried an unexplained constant.

## It is the Gree protocol

The frame is **Gree**, which [IRremoteESP8266](https://github.com/crankyoldgit/IRremoteESP8266)
implements in full. This is not an argument from timing resemblance — every one
of these is a structural check, and all of them pass:

| Check | Result |
|---|---|
| bits 32–34 | `0b010` = `kGreeBlockFooter` |
| state after removing that footer | `19 0E 60 50 06 20 00 30` |
| byte 3 high nibble | `0b0101` — Gree's constant |
| byte 5 high bits | `0b100` — Gree's constant |
| the ten "unmapped" swing patterns | the `kGreeSwingV` constants, in order |
| power appearing at bits 3 *and* 22 | Gree YAW1F, where `ModelA` mirrors power |
| Kelvinator block checksum vs. the old codec | **1200/1200 exact** |

That last row also dissolves the mystery constant. The old checksum was
`(nibble0 + temp_nibble + 12) & 0xF`; the real Gree rule sums the low nibbles of
bytes 0–3, the high nibbles of bytes 4–6, and 10. The `12` was simply
`0 + 0 + 0 + 2 + 0 + 10` — the nibbles that could never change while only cool
mode was reachable. A curve fit that holds right up until you set a timer or a
horizontal swing.

So "67 bits in two blocks" is Gree's 32 data bits + a 3-bit block footer + 32
data bits, and the fields were never unknown — merely unlabelled:

```
byte 0  Mode:3  Power:1  Fan:2  SwingAuto:1  Sleep:1
byte 1  Temp:4  TimerHalfHr:1  TimerTensHr:2  TimerEnabled:1
byte 2  TimerHours:4  Turbo:1  Light:1  ModelA:1  Xfan:1
byte 3  ..:2  TempExtraDegreeF:1  UseFahrenheit:1  const 0b0101:4
byte 4  SwingV:4  SwingH:3  ..:1
byte 5  ..:5  const:3
byte 6  (unused)
byte 7  ..:4  Checksum:4
```

Mode values: `Auto 0, Cool 1, Dry 2, Fan 3, Heat 4, Econo 5`. The remote's
**HUMID** is Gree's `Dry`; its **BLOW** is Gree's `Fan`; its **TURBO** is bit 20.

Corroborating non-IR evidence: the Godrej owner's manual is a Gree manual in all
but name — the E1/E3/E4/E6, H3/H4/H6 and F1–F4 error codes match Gree's table
verbatim, "BLOW" is Gree's X-Fan, "I-Sense" is Gree's I-Feel, and the 16–31 °C
span is Gree's 4-bit base-16 field.

Worth recording as a negative result: **no IR database anywhere carries Godrej**
— not IRremoteESP8266, Flipper-IRDB, SmartIR, IRDB, HeatpumpIR, LIRC or pyhvac.
It was never needed. It is Gree.

### Wire format

38 kHz, 67 data bits (LSB-first) in two blocks:

```
header(9105/4553) -> block0[bits 0..34] -> gap(632/20237)
                  -> block1[bits 35..66] -> footer(632/25316)
bit mark 632us; space 579us = 0, 1711us = 1   ->  140 pulses total
```

The nominal Gree timings are 9000/4500/620/540/1600 with a 19980 µs message
space; this unit runs 1–7% long, comfortably inside any decoder's tolerance.

### The fan field, settled on hardware

The fan values read off the original captures were rotated by two from Gree's
canonical ordering (`captured = gree ^ 0b10`). Bit *positions* agreed with Gree
exactly, so this was only ever a value-to-label question -- but it had to be
answered against the unit, not argued about.

Tested by ear rather than by eye, holding mode and temperature constant and
changing nothing but fan speed: **low -> high -> low**, 25 s apart. The unit went
*loud -> quiet -> loud*, so the captured reading was inverted. Switching to
Gree's ordering and repeating gave *quiet -> loud -> quiet*.

| label | captured (wrong) | Gree, and correct |
|---|---|---|
| auto | 2 | 0 |
| low | 3 | 1 |
| medium | 0 | 2 |
| high | 1 | 3 |

Anyone who had a fan speed set before this was fixed was getting the opposite
of what they asked for. The stored label does not need migrating -- it now
simply means what it says.

Reproduce with `python tools/hwcheck.py fan`, which drives the appliance
through the integration's own hub and codec rather than a parallel
implementation, so a pass there is a pass for what ships.

### Verification

The Gree rebase reproduces the previous implementation **byte for byte across
all 1200 states** it could express (15 temps × 4 fans × 10 swings × on/off), and
every state in the widened space — now including Cool/Dry/Fan modes, Turbo and
Sleep — produces a frame whose checksum verifies. Those are permanent tests in
`tests/test_gree_codec.py`, anchored on golden codes frozen from the pre-Gree
implementation.

Cloud extraction (`tools/research/cloud_pull.py`) is retained for *other*
appliances whose protocol isn't known — it converts cloud hex codes to local
base64 via `hex_to_pulses()` → `pulses_to_base64()`. It is no use for this AC:
Tuya's own docs exclude Godrej from multi-condition AC control, and their
abstraction caps at 30 °C where Gree's field reaches 31 °C.

## Home Assistant integration

Lives in `custom_components/tuya_ir/`. HACS is not required — a custom
integration is just a folder — though `hacs.json` is included so it can be
installed that way if published.

The three mainstream Tuya integrations (official, localtuya, tuya-local) support
neither IR remotes nor sub-devices, which is the ceiling everyone hits.

Requires Home Assistant **2026.8** — config subentries landed in 2025.3, and
`via_device_id` (which replaces the now-deprecated `via_device` tuple) in
2026.8.

### Design constraints that shaped it

**Both DP layouts, one implementation.** Sends and study mode go through
tinytuya's `IRRemoteControlDevice`, which already knows control type 1
(DP 201/202) and control type 2 (DP 1-13). The type is always passed
explicitly: `detect_control_type()` probes by reading device status, and these
hubs refuse status queries, so auto-detection would block and then fail. Raw
base64 is used rather than the head/key form, because `pulses_to_head_key()`
only emits head type 1 -- which forces the bit mark and zero space to share a
duration and quantises any protocol where they differ.

**One connection, ever.** Tuya devices accept a single TCP connection, so
entities cannot each open their own. A single worker thread owns the socket;
entities submit work through a queue and block on an `Event` from an executor
thread, never the event loop.

**Setup validates by session negotiation, not status.** Because this hub always
rejects `DP_QUERY`, a status-based connection test would fail on a perfectly
healthy device — which is precisely the false negative that sends people off
re-pairing and rotating a good local key. Negotiating a session key is the
correct check: the device can only derive one if the key is right.

**The repeater must ignore its own output.** The emitter sits inches from the
receiver, so the hub hears itself. Received codes are dropped for 0.8 s after
any transmission; without that the repeater feeds itself in a loop. The same
guard exists in the ESPHome build for the same reason.

**The repeater is store-and-forward.** The hub captures a whole frame, reports
it on DP 202, and only then can we retransmit — a few hundred ms of latency,
and rapid bursts can drop frames since it cannot listen and transmit at once.

**Hubs are config entries; their devices are subentries.** One entry per hub,
keyed by device id. Each appliance and each learned remote is a
`ConfigSubentry`, so it gets its own registry device, its own name and its own
remove button, and entities are added with `config_subentry_id=` so ownership
follows. Version 1 entries kept appliances in a list in `options` and learned
remotes as bare namespace strings; `async_migrate_entry` converts both without
touching entity unique ids, so entity ids and recorder history survive.

**Codecs are drop-in.** `codecs/` is scanned at import, so adding an appliance
is one file: define `slug`, `name`, capability lists and `encode()`. It appears
in the config-flow dropdown automatically.

**Codecs do not import Home Assistant.** Capabilities are declared as plain
strings matching `HVACMode` values, so a codec runs under a bare `python` — which
is what lets `tools/godrej.py` be a thin shim over `codecs/_gree.py` rather than
a second copy of the protocol that drifts.

**The climate entity declares nothing of its own.** Modes, fan speeds, swing
positions, presets and the supported-features flags are all read off the codec.
A codec with no swing list gets no swing control, rather than a dead one.

### No state feedback, by nature

The hub reports nothing and IR is one-way, so Home Assistant is the source of
truth. Using the physical remote leaves HA stale. The ESP32 build in
`universal-ir` solves this because it has a receiver and decodes frames; the
Tuya hub cannot, short of parking it in study mode permanently — which would
break sending.

### Verification

| Check | Result |
|---|---|
| Gree codec vs. pre-Gree implementation | 1200/1200 states byte-identical |
| Checksum valid across the widened state space | 5400/5400 |
| Codec / protocol tests (`test_gree_codec.py`) | 21/21 pass |
| Fan mapping against the physical unit | corrected, then confirmed by ear |
| Modes, turbo and swing against the physical unit | transmitted; not yet eyeballed |
| Frame parsing, dps extraction, transport (`test_hub_parsing.py`) | 16/16 pass |
| Config, reconfigure, scan and subentry flows (`test_config_flow.py`) | 18/18 pass |
| End-to-end against a real HA instance (`test_integration.py`) | 14/14 pass |
| Migration and two-hub isolation (`test_multi_hub.py`) | 6/6 pass |
| Live transport against the hub | connect, send, heartbeat, stop — all pass |

Reproduce with `pytest tests/ -v` (unit + Home Assistant integration tests),
`docker run --rm -v "$(pwd)"://github/workspace ghcr.io/home-assistant/hassfest`
(Home Assistant's own validator), and `python tools/live_check.py` (real
hardware).
