from enum import StrEnum

DOMAIN = "echo_wall_clock"

CONF_ADDRESS = "address"
CONF_ADAPTER = "adapter"
CONF_RING_FOR = "ring_for"
CONF_MIRROR_TIMERS = "mirror_timers"
CONF_MIRROR_VOICE_TIMERS = "mirror_voice_timers"

DEFAULT_RING_FOR = 600
DEFAULT_MIRROR_TIMERS = True
DEFAULT_MIRROR_VOICE_TIMERS = True

ATTR_ALERT_ID = "alert_id"
ATTR_ALERTS = "alerts"
ATTR_AT = "at"
ATTR_DEVICE_ID = "device_id"
ATTR_DURATION = "duration"
ATTR_EXTEND = "extend"
ATTR_KIND = "kind"
ATTR_LABEL = "label"

EVENT_ALERT_DUE = f"{DOMAIN}_alert_due"
EVENT_ALERT_ENDED = f"{DOMAIN}_alert_ended"

SCAN_SECONDS = 20
STORAGE_VERSION = 1


class EndReason(StrEnum):
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    EXPIRED = "expired"
