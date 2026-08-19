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
| IR synthesis | **Works** | Godrej frames generated directly — learning optional |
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

The real fix: the Godrej protocol was already reverse-engineered in
[milindmadhukar/universal-ir](https://github.com/milindmadhukar/universal-ir)
(ESPHome, verified bit-for-bit against 70 captured frames). Porting that frame
builder to Python means **any state can be synthesized on demand** — no
learning, no cloud, no codeset to maintain. `godrej.py` does this.

### Godrej frame format

LG-extended, 38 kHz, 67 data bits (LSB-first) in two blocks:

```
header(9105/4553) -> block0[bits 0..34] -> gap(632/20237)
                  -> block1[bits 35..66] -> footer(632/25316)
bit mark 632us; space 579us = 0, 1711us = 1   ->  140 pulses total
```

| Field | Data bits | Encoding |
|---|---|---|
| power | 3 and 22 | 1 = on |
| fan | 4–5 | Low=3, Med=0, High=1, Auto=2 |
| temp | 8–11 | °C − 16 |
| swing | 6, 35, 36, 37, 38 | 10 captured patterns |
| checksum | 63–66 | `(nibble0 + temp_nibble + 12) & 0xF` |

### Verification

`godrej.py` round-trips every state through the full chain
(bits → pulses → Tuya base64 → pulses → bits): **1200/1200 combinations exact**
— 16–30 °C × 4 fan speeds × on/off × all 10 swing patterns. That validates both
the port and the base64 encoder offline, without touching the hub.

Confirmed on real hardware: commanding 24 °C then 26 °C/low changed the AC's
display to match each time.

Cloud extraction (`tools/research/cloud_pull.py`) is retained for *other* appliances
whose protocol isn't known — it converts cloud hex codes to local base64 via
`hex_to_pulses()` → `pulses_to_base64()`.

## Home Assistant integration

Lives in `custom_components/tuya_ir/`. HACS is not required — a custom
integration is just a folder — though `hacs.json` is included so it can be
installed that way if published.

The three mainstream Tuya integrations (official, localtuya, tuya-local) support
neither IR remotes nor sub-devices, which is the ceiling everyone hits.

### Design constraints that shaped it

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

**Codecs are drop-in.** `codecs/` is scanned at import, so adding an appliance
is one file: define `slug`, `name`, capability lists and `encode()`. It appears
in the config-flow dropdown automatically.

### No state feedback, by nature

The hub reports nothing and IR is one-way, so Home Assistant is the source of
truth. Using the physical remote leaves HA stale. The ESP32 build in
`universal-ir` solves this because it has a receiver and decodes frames; the
Tuya hub cannot, short of parking it in study mode permanently — which would
break sending.

### Verification

| Check | Result |
|---|---|
| Godrej codec vs. verified standalone | 120/120 identical |
| Full state space round-trip (incl. swing) | 1200/1200 exact |
| Frame parsing / dps extraction unit tests | 11/11 pass |
| Module imports vs. Home Assistant 2026.8.2 | 11/11 clean |
| Entity contracts (features, modes, schema) | 24/24 pass |
| Live transport against the hub | connect, send, heartbeat, stop — all pass |

Reproduce with `pytest tests/ -v` (unit + Home Assistant integration tests),
`docker run --rm -v "$(pwd)"://github/workspace ghcr.io/home-assistant/hassfest`
(Home Assistant's own validator), and `python tools/live_check.py` (real
hardware).
