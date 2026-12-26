# Tuya IR Hub — local control for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz/)
[![Validate](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/validate.yml/badge.svg)](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/validate.yml)
[![Tests](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/test.yml/badge.svg)](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Control Tuya Smart IR hubs entirely over your LAN — no cloud, no Tuya account at
runtime. Gives you a **remote** entity that learns and sends codes, an **IR
repeater** switch, and **climate** entities for air conditioners.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=milindmadhukar&repository=tuya-ir-local)

## Why this exists

The official Tuya integration, localtuya and tuya-local all fail on these hubs,
for three independent reasons — each fatal on its own:

1. **The hub speaks protocol 3.5**, which is not backward compatible: different
   frame prefix (`0x00006699`), AES-GCM, and a session-key handshake.
   Integrations that assume 3.3 fail at the handshake and **report it as an
   invalid key** — sending you off to re-pair the device and rotate a key that
   was never wrong.
2. **The hub refuses status queries**, answering `json obj data unvalid`. That
   is normal for gateway-class Tuya devices, but integrations read a failed poll
   as "device offline" and mark it unavailable — while the write path works
   perfectly. Status and control are independent here.
3. **Appliances added in the Tuya app are cloud-only.** The "AC" you see in the
   app is a *virtual remote* that exists only in Tuya's cloud. Ask the hub about
   it locally and it replies `devid not found`; `subdev_query` replies
   `lan pro not register`. No local integration can ever bind that ID — you must
   talk to the **hub's** device ID and let it blast IR.

The full reverse-engineering write-up is in **[docs/PROTOCOL.md](docs/PROTOCOL.md)**.

## Hardware

**Tested on:** a [Homemate Smart IR](https://homemate.co.in/product/smart-ir/)
hub — WiFi, protocol **3.5**, DP **201** send / DP **202** learn.

**Should also work on** any Tuya WiFi IR blaster, because they nearly all use the
same two datapoints: Tuya's own
[TuyaOS infrared DP table](https://developer.tuya.com/en/docs/iot-device-dev/Infrared_radio_frequency?id=Kay1cva9iq4ow)
defines exactly two — `201 ir_send` (read-write) and `202 ir_study_code`
(read-only) — and nothing else. That covers the common Tuya/Moes/Avatto S06,
S09, S16, S18 and S11 blasters.

A **second, newer DP layout** exists on some models, spreading the same fields
across DPs 1–13 (`1` = mode, `2` = learned report, `3` = head, `4`–`6`/`11` =
key codes, `7`–`9`/`12` = key study, `10` = delay, `13` = code type). tinytuya
calls this "control type 2", and it is supported — pick it in the **Datapoint
layout** field during setup if the default does not work.

It is not auto-detected, deliberately. Detection works by reading the device
status, and gateway-class hubs — exactly the ones this integration exists for —
refuse status queries, so an automatic probe would stall and then guess. A
setting with a documented default beats a guess that cannot work.

> **Zigbee** IR blasters (UFO-R11, ZS08) are a different animal — they speak
> Zigbee clusters, not this protocol, and their base64 is FastLZ-compressed
> where the WiFi hubs' is not. Use ZHA/Zigbee2MQTT for those.

## Install

### HACS (recommended)

Click the button above, or: **HACS → ⋮ → Custom repositories →**
`milindmadhukar/tuya-ir-local`, category **Integration** → **Download**.
Restart Home Assistant.

### Manual

Copy `custom_components/tuya_ir/` into your Home Assistant `config/custom_components/`
directory and restart.

## Getting your hub's device ID and local key

This is the part every guide skips. You need three things — **IP address**,
**device ID**, and **local key** — and only the IP is discoverable without a
Tuya account. Getting the other two is a one-time chore; after it, the cloud is
never contacted again and you can firewall the hub off entirely.

**1. Create a Tuya IoT Platform cloud project.** Sign up at
[iot.tuya.com](https://iot.tuya.com/) → **Cloud → Development → Create Cloud
Project**. Pick the data centre matching where your Smart Life account is
registered (India, Central Europe, Western America, …) — the wrong region is the
most common cause of "device not found".

**2. Link your Smart Life account.** In the project, **Devices → Link App
Account → Add App Account**, and scan the QR code from the Smart Life / Tuya
Smart app (**Me → ⋯ → Scan**). Your hub should now appear under **Devices**.

**3. Pull the credentials.** Install tinytuya and run its wizard — it does the
API signing for you and writes a `devices.json` containing every device's ID,
local key and protocol version:

```bash
pip install tinytuya
python -m tinytuya wizard     # asks for the project's API key + secret + region
python -m tinytuya scan       # finds hubs on the LAN, confirms IP and version
```

`scan` broadcasts on UDP 6666/6667 and prints each device's IP and protocol
version. Give the hub a **static DHCP lease** while you are in the router.

> **The local key changes every time the device is re-paired in the app.** If
> the integration suddenly stops working after you touched the hub in Smart
> Life, re-run the wizard and update the key — do not delete and re-add the
> integration.

## Setup

**Order matters:** install first, restart Home Assistant, *then* add the
integration. The "Add integration" button below only works once Home Assistant
has loaded the integration — before that it reports *"This integration does not
support configuration via the UI"*, which just means it does not know the
`tuya_ir` domain yet.

1. Install via HACS (above) or manually.
2. **Restart Home Assistant.** Not just "reload" — a full restart.
3. **Settings → Devices & Services → Add Integration → "Tuya IR Hub"**.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tuya_ir)

Choose **Scan for hubs on my network** and Home Assistant listens for the UDP
announcements Tuya devices broadcast every few seconds. Pick yours from the
list and the address, device ID and protocol version are filled in — the local
key is the only field left, because it is the only one the device does not
broadcast. If the scan finds nothing, or UDP 6666/6667 is unavailable, you drop
straight to manual entry.

| Field | Where to get it |
|---|---|
| IP address | discovered by the scan, or `python -m tinytuya scan` |
| Device ID | the **hub's** ID from `devices.json` — *not* an appliance's |
| Local key | same file. 16 characters, **changes on every re-pair** |
| Protocol | `3.5` for recent hubs; try `3.4`/`3.3` if setup fails |
| Datapoint layout | `1` (DP 201/202) for nearly every hub; `2` for DP 1–13 models |

Setup validates by completing a **session-key negotiation**, not a status
query — this hub never answers a status query, so a status-based check would
fail on a perfectly healthy device.

> Needs Home Assistant **2026.8** or newer.

### Multiple hubs

Add the integration once per hub. Each becomes its own device with its own
entities and its own private store of learned codes; nothing is shared between
them. The hub's device ID is the unique key, so the same hub cannot be added
twice by mistake.

If a hub's IP or local key changes — the key rotates on **every** re-pair in the
Tuya app — use **⋮ → Reconfigure** on the hub rather than deleting it. The
appliances and remotes behind it are preserved.

## Entities

| Entity | Purpose |
|---|---|
| `remote.*` | send / learn / delete IR codes |
| `switch.*_ir_repeater` | listen continuously and re-transmit what it hears |
| `climate.*` | one per configured appliance, full thermostat card |

Entities declare `assumed_state`: IR is one-way, so Home Assistant tracks what
it *sent*, not what the appliance is actually doing.

## Adding devices

Each hub is a parent device; the things it controls are **sub-devices** added
from the hub's entry on **Settings → Devices & Services → Tuya IR Hub**. There
are two kinds, each with its own **Add** button, and each becomes a real device
you can rename, reconfigure and delete on its own.

### An air conditioner

**Add an appliance** → give it a name (e.g. `Bedroom AC`) and pick its type from
the dropdown.

You get a full thermostat card immediately — no learning, no button pressing.
The protocol is synthesized, so every combination works from the start.

| Type | Covers |
|---|---|
| **Godrej AC** | 16–30 °C, Cool / Humid / Blow, fan auto·low·medium·high, 10 swing positions, Turbo and Sleep presets |
| **Gree AC (and compatible)** | the same protocol unrestricted — adds Heat and Auto |
| **Daikin AC (ARC433/443/466)** | 18–30 °C, Auto / Cool / Humid / Blow / Heat, fan auto·quiet·low·medium·high, vertical and horizontal swing, Turbo (POWERFUL) and Eco (ECONO) presets. 280-bit protocol only; not yet tested on hardware |

Godrej air conditioners run the **Gree** protocol (see
[docs/PROTOCOL.md](docs/PROTOCOL.md) for how that was established), so the Gree
codec plausibly covers a good deal more than the badge on your box suggests. If
you have a non-Godrej AC, try `Gree AC` before assuming you need a new codec.

Mode names follow Home Assistant's conventions, which differ from the labels
printed on the remote:

| Remote says | Home Assistant calls it |
|---|---|
| HUMID | `dry` |
| BLOW | `fan_only` |
| TURBO | the `boost` preset |

To add a brand that is *not* Gree, see
[Adding an appliance type](#adding-an-appliance-type).

> An AC remote is *stateful*: each press sends the whole state
> (power + mode + temperature + fan + swing) as one burst. There is no
> incremental "temperature up" code, which is why a codec beats learning here.

### Any other remote (TV, fan, soundbar…)

**Add a learned remote** → name it (e.g. `TV`). That creates a device with its
own `remote.tv` entity.

Then, from that device's page, **Configure → Learn a button**:

1. **Button name** — e.g. `power`, `volume_up`
2. **Seconds to wait** — 30 is plenty

Submit, then **immediately point the physical remote at the hub and press the
button**. Get close — within a foot. Repeat for each button you want; the
remote entity's `commands` attribute lists what it knows.

Names are lowercased and spaces become underscores, so `Volume Up` is stored as
`volume_up`.

Deleting a learned remote's device also deletes its stored codes.

### Using what you learned

Each learned remote has its own entity, so the command is all you need:

```yaml
action: remote.send_command
target:
  entity_id: remote.tv
data:
  command: power
```

The hub also keeps a remote entity of its own, which addresses every namespace
at once — this is the older form, and it still works:

```yaml
action: remote.send_command
target:
  entity_id: remote.ir_hub_192_168_1_65   # your actual entity id
data:
  device: tv
  command: power
```

Several buttons in order, and repeats for stubborn devices:

```yaml
action: remote.send_command
target: {entity_id: remote.ir_hub_192_168_1_65}
data:
  device: tv
  command: [volume_up, volume_up, volume_up]
  delay_secs: 0.3
  num_repeats: 1
```

A raw code, without storing it first:

```yaml
data:
  command: "b64:kSPJEXgCrwZ4Ak..."
```

Everything learned is listed in the remote entity's `devices` attribute
(**Developer Tools → States**), so you can always see what names exist.

To remove one:

```yaml
action: remote.delete_command
target: {entity_id: remote.ir_hub_192_168_1_65}
data:
  device: tv
  command: [power]
```

### IR repeater

Turn on the `IR repeater` switch and the hub parks in learning mode,
re-transmitting everything it hears. Each repeat fires a
`tuya_ir_code_repeated` event you can trigger automations from.

Three limits, all inherent to the hardware:

- **Store-and-forward, not pass-through.** The hub must capture a whole frame
  and report it before we can resend — expect a few hundred ms of delay.
- **It cannot listen and transmit at once**, so rapid bursts may drop frames.
- **It hears itself.** The emitter sits inches from the receiver, so received
  codes are ignored for 0.8 s after any transmission. Without that guard the
  repeater feeds itself in a loop.

Leaving it on also means the hub is parked in study mode; sending a command
briefly interrupts listening.

## How the hub speaks IR

Everything goes through **DP 201** as a JSON string. There are only three verbs
worth knowing:

```jsonc
// transmit a raw code. The leading "1" on key1 is a FORMAT SELECTOR, not data:
// "1" = raw base64 pulse timings, "0" = Tuya's compressed head/key encoding.
{"control": "send_ir", "type": 0, "head": "", "key1": "1<base64>"}

{"control": "study"}       // arm learning
{"control": "study_exit"}  // disarm
```

`type` selects a Tuya IR code library; `0` means "raw / DIY code", which is what
you want for anything local. A learned code comes back **asynchronously on DP
202** as base64 — the hub hangs up shortly after ACKing, so anything waiting for
a learned code has to heartbeat and reconnect. That is why this integration owns
a single persistent connection in a background thread.

Three code formats exist and convert cleanly between each other:

| Format | Where you see it | Bridge |
|---|---|---|
| base64, u16 **little**-endian µs | DP 201 / 202, local | `base64_to_pulses` / `pulses_to_base64` |
| hex, u16 **big**-endian µs | Tuya cloud API | `hex_to_pulses` / `pulses_to_hex` |
| Pronto / NEC | everything else | `pronto_to_pulses`, `nec_to_pulses` |

All of them live in `tinytuya.Contrib.IRRemoteControlDevice`. Despite common
claims, the WiFi hubs' base64 is **not** FastLZ-compressed — that applies to the
Zigbee blasters only.

## Adding an appliance type

Drop one file in `custom_components/tuya_ir/codecs/`. It is auto-discovered at
import and appears in the config-flow dropdown — nothing else changes. Codecs
never import Home Assistant, so you can test one from a plain script.

```python
from . import ClimateCodec, register

@register
class MyAC(ClimateCodec):
    slug = "my_ac"
    name = "My Brand AC"
    min_temp, max_temp = 16.0, 30.0
    hvac_modes = ["off", "cool", "heat"]   # HVACMode values, as plain strings
    fan_modes = ["auto", "low", "high"]
    swing_modes = []                        # empty -> no swing control is shown
    preset_modes = []

    def encode(self, *, power, hvac_mode, temp, fan, swing, preset) -> str:
        return "<base64 pulse blob>"
```

The climate entity takes its entire shape from these attributes — declare no
swing modes and no swing control appears on the card.

`codecs/_gree.py` is the worked example: it builds an 8-byte state, computes the
checksum, splices in the block footer, renders 67 bits to pulse timings, and
hands them to `IRRemoteControlDevice.pulses_to_base64()`.

## Known limitation: no state feedback

The hub reports nothing and IR is one-way, so **Home Assistant is the source of
truth**. If someone uses the physical remote, HA will not know — which is why
the entities declare `assumed_state`. An ESP32 with an IR receiver (such as
[universal-ir](https://github.com/milindmadhukar/universal-ir)) can solve this;
the Tuya hub cannot, short of parking it in study mode permanently, which would
break sending.

## Command-line tools

Standalone tools in `tools/`, independent of Home Assistant:

```bash
python3 -m venv .venv && .venv/bin/pip install tinytuya
cp tools/devices.example.json tools/devices.json   # then fill it in

.venv/bin/python tools/irhub.py ac --temp 24 --fan auto
.venv/bin/python tools/irhub.py ac --mode dry --temp 26 --turbo
.venv/bin/python tools/irhub.py ac --swing "middle up"
.venv/bin/python tools/irhub.py ac --off
.venv/bin/python tools/irhub.py learn tv_power -t 120
.venv/bin/python tools/irhub.py send -n tv_power
```

`tools/hwcheck.py` drives a real appliance through the integration's own hub and
codec, so a pass there is a pass for what actually ships:

```bash
.venv/bin/python tools/hwcheck.py fan      # A/B the fan extremes, audibly
.venv/bin/python tools/hwcheck.py modes    # cool -> humid -> blow
.venv/bin/python tools/hwcheck.py turbo
.venv/bin/python tools/hwcheck.py swing
```

`tools/live_check.py` exercises the transport alone. `tools/research/` holds the
probes used to reverse-engineer the protocol, kept for provenance.

> `tools/devices.json` holds your local key and is gitignored. Keep it that way.

## Development

```bash
pip install -r requirements_test.txt
pytest tests/ -v
```

The suite runs against a real Home Assistant instance via
`pytest-homeassistant-custom-component`. CI additionally runs Home Assistant's
own **hassfest** validator and the **HACS** repository validator.

## Credits

The AC frame format was first reverse-engineered from scratch in
[universal-ir](https://github.com/milindmadhukar/universal-ir) and verified
bit-for-bit against 70 captured frames; it was later identified as the **Gree**
protocol, whose field map is documented by
[IRremoteESP8266](https://github.com/crankyoldgit/IRremoteESP8266).
Transport builds on [tinytuya](https://github.com/jasonacox/tinytuya).

## License

MIT — see [LICENSE](LICENSE).
