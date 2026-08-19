# Tuya IR Hub — local control for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz/)
[![Validate](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/validate.yml/badge.svg)](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/validate.yml)
[![Tests](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/test.yml/badge.svg)](https://github.com/milindmadhukar/tuya-ir-local/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Control a Tuya Smart IR hub entirely over your LAN — no cloud, no Tuya account
at runtime. Gives you a **remote** entity that learns and sends codes, an
**IR repeater** switch, and **climate** entities for air conditioners.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=milindmadhukar&repository=tuya-ir-local&category=integration)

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
3. **Appliances added in the Tuya app are cloud-only.** The "AC" device ID is a
   virtual remote that exists only in Tuya's cloud. Ask the hub about it locally
   and it replies `devid not found`; `subdev_query` replies
   `lan pro not register`. No local integration can ever bind that ID.

The full reverse-engineering write-up is in **[docs/PROTOCOL.md](docs/PROTOCOL.md)**.

## Install

### HACS (recommended)

Click the button above, or: **HACS → ⋮ → Custom repositories →**
`milindmadhukar/tuya-ir-local`, category **Integration** → **Download**.
Restart Home Assistant.

### Manual

Copy `custom_components/tuya_ir/` into your Home Assistant `config/custom_components/`
directory and restart.

## Setup

**Order matters:** install first, restart Home Assistant, *then* add the
integration. The "Add integration" button below only works once Home Assistant
has loaded the integration — before that it reports *"This integration does not
support configuration via the UI"*, which just means it does not know the
`tuya_ir` domain yet.

1. Install via HACS (above) or manually.
2. **Restart Home Assistant.** Not just "reload"— a full restart.
3. **Settings → Devices & Services → Add Integration → "Tuya IR Hub"**.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tuya_ir)

| Field | Where to get it |
|---|---|
| IP address | your router's DHCP list — give the hub a static lease |
| Device ID | Tuya IoT platform, or a Smart Life export |
| Local key | same — 16 characters, **changes every time you re-pair the device** |
| Protocol | `3.5` for recent hubs; try `3.4`/`3.3` if setup fails |

Setup validates by completing a **session-key negotiation**, not a status
query — this hub never answers a status query, so a status-based check would
fail on a perfectly healthy device.

## Entities

| Entity | Purpose |
|---|---|
| `remote.*` | send / learn / delete IR codes |
| `switch.*_ir_repeater` | listen continuously and re-transmit what it hears |
| `climate.*` | one per configured appliance, full thermostat card |

Entities declare `assumed_state`: IR is one-way, so Home Assistant tracks what
it *sent*, not what the appliance is actually doing.

## Adding devices

Everything is done from **Settings → Devices & Services → Tuya IR Hub →
Configure**. That menu has three options.

### An air conditioner

**Configure → Add an appliance** → give it a name (e.g. `Bedroom AC`) and pick
its type from the dropdown.

You get a full thermostat card immediately — no learning, no button pressing.
The protocol is synthesized, so every temperature/fan/swing combination works
from the start.

Supported types: **Godrej AC** (16–30 °C, fan auto/low/medium/high, 10 swing
patterns). To add another brand, see
[Adding an appliance type](#adding-an-appliance-type).

> An AC remote is *stateful*: each press sends the whole state
> (power + temperature + fan + swing) as one burst. There is no incremental
> "temperature up" code, which is why a codec beats learning here.

### Any other remote (TV, fan, soundbar…)

**Configure → Learn a remote button**, then:

1. **Appliance name** — groups the buttons, e.g. `tv`
2. **Button name** — e.g. `power`, `volume_up`
3. **Seconds to wait** — 30 is plenty

Submit, then **immediately point the physical remote at the hub and press the
button**. Get close — within a foot. Repeat for each button you want.

Names are lowercased and spaces become underscores, so `Volume Up` is stored as
`volume_up`.

### Using what you learned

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

## Adding an appliance type

Drop one file in `custom_components/tuya_ir/codecs/`. It is auto-discovered at
import and appears in the config-flow dropdown — nothing else changes.

```python
from . import ClimateCodec, register

@register
class MyAC(ClimateCodec):
    slug = "my_ac"
    name = "My Brand AC"
    min_temp, max_temp = 16.0, 30.0
    fan_modes = ["auto", "low", "high"]
    swing_modes = ["fixed"]

    def encode(self, *, power, temp, fan, swing) -> str:
        return "<base64 pulse blob>"
```

The Godrej codec in `codecs/godrej_ac.py` is a worked example: it builds 67 data
bits, renders them to pulse timings, and hands them to
`IRRemoteControlDevice.pulses_to_base64()`.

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
.venv/bin/python tools/irhub.py ac --off
.venv/bin/python tools/irhub.py learn tv_power -t 120
.venv/bin/python tools/irhub.py send -n tv_power
```

`tools/research/` holds the probes used to reverse-engineer the protocol, kept
for provenance. `tools/live_check.py` exercises the integration's transport
against real hardware.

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

The Godrej AC protocol was reverse-engineered in
[universal-ir](https://github.com/milindmadhukar/universal-ir) and verified
bit-for-bit against 70 captured frames; the codec here is a port of it.
Transport builds on [tinytuya](https://github.com/jasonacox/tinytuya).

## License

MIT — see [LICENSE](LICENSE).
