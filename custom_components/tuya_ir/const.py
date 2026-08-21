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

# DP 201 carries the outbound IR JSON blob; DP 202 reports a learned code.
DP_SEND = "201"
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
