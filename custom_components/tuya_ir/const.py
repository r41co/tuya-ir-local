"""Constants for the Tuya IR integration."""

DOMAIN = "tuya_ir"

CONF_DEVICE_ID = "device_id"
CONF_LOCAL_KEY = "local_key"
CONF_PROTOCOL = "protocol"
CONF_CODEC = "codec"
CONF_APPLIANCES = "appliances"   # legacy options key, migrated to subentries in v2
CONF_NAMESPACE = "namespace"

# Child devices of a hub. Each is a Home Assistant config subentry, so it gets
# its own device in the registry and its own add/rename/remove UI.
SUBENTRY_APPLIANCE = "appliance"
SUBENTRY_REMOTE = "remote"
CONF_DEVICE = "device"
CONF_COMMAND = "command"
CONF_TIMEOUT = "timeout"

DEFAULT_PROTOCOL = 3.5
SUPPORTED_PROTOCOLS = [3.1, 3.2, 3.3, 3.4, 3.5]

# Tuya IR blasters come in two DP layouts, which tinytuya calls "control types":
#
#   1  the documented one: DP 201 carries the outbound IR JSON blob, DP 202
#      reports a learned code. This is what Tuya's own DP table defines and
#      what every WiFi blaster we have seen uses.
#   2  a newer layout spreading the same fields over DPs 1-13, with the learned
#      code reported on DP 2.
#
# There is no reliable way to detect this automatically: tinytuya's
# detect_control_type() works by reading the device status, and gateway-class
# hubs -- the ones this integration exists for -- refuse status queries
# outright. So it is a setting with a sane default rather than a guess.
CONF_CONTROL_TYPE = "control_type"
DEFAULT_CONTROL_TYPE = 1
CONTROL_TYPES = [1, 2]

DP_SEND = "201"
# Listen on both regardless of control type: it costs nothing, and it means a
# hub that reports on the other DP still works instead of silently never
# learning anything.
DP_LEARN_CANDIDATES = ("202", "2")

# The hub hangs up shortly after ACKing, so the session needs keeping alive.
HEARTBEAT_INTERVAL = 5.0
RECONNECT_DELAY = 3.0

# After transmitting, ignore anything received for this long: the hub's own
# emitter is inches from its receiver, so it hears itself and would otherwise
# repeat its own output forever.
SUPPRESS_AFTER_TX = 0.8

DEFAULT_LEARN_TIMEOUT = 30

STORAGE_VERSION = 1
STORAGE_KEY = "tuya_ir_codes"
