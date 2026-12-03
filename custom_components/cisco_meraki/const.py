"""Constants for the Cisco Meraki integration."""

from datetime import timedelta
from logging import Logger, getLogger

LOGGER: Logger = getLogger(__package__)

DOMAIN = "cisco_meraki"
MANUFACTURER = "Cisco Meraki"

CONF_ORGANIZATION_ID = "organization_id"
CONF_NETWORKS = "networks"
# Only clients in these networks and VLANs get a tracker; empty means all of them.
CONF_CLIENT_NETWORKS = "client_networks"
CONF_CLIENT_VLANS = "client_vlans"
CONF_CLIENT_SSIDS = "client_ssids"
# Home Assistant gives every client tracker a device, so trackers are off for new
# entries until they are turned on.
CONF_TRACK_CLIENTS = "track_clients"

# Device, port and uplink status.
DEFAULT_SCAN_INTERVAL = timedelta(minutes=1)
# MT sensor readings arrive in batches about every 20 minutes, and PoE energy in
# 5-minute intervals, so polling them more often only fetches the same data again.
SENSOR_SCAN_INTERVAL = timedelta(minutes=5)
PORT_ENERGY_INTERVAL = timedelta(minutes=5)
# Camera video settings rarely change; changes from Home Assistant apply at once.
CAMERA_VIDEO_INTERVAL = timedelta(minutes=5)
# MT40 power state changed outside Home Assistant shows up this often.
POWER_CONTROL_INTERVAL = timedelta(minutes=5)
# Meraki runs MT40 power commands asynchronously; their result is polled this often,
# for at most this long.
POWER_COMMAND_POLL_INTERVAL = 1
POWER_COMMAND_TIMEOUT = 30

# Port energy usage is fetched for at least this span (shorter ones return nothing)
# and at most this far back after a restart.
PORT_USAGE_MIN_SPAN = timedelta(hours=1)
PORT_USAGE_MAX_BACKFILL = timedelta(hours=24)

# Uplink loss and latency can only be requested in windows of at most 5 minutes that
# end at least 2 minutes ago; after a restart, at most this much is fetched again.
UPLINK_QUALITY_WINDOW = timedelta(minutes=5)
UPLINK_QUALITY_DELAY = timedelta(minutes=2)
UPLINK_QUALITY_MAX_BACKFILL = timedelta(hours=1)

# Look-back window used when counting online clients per device.
CLIENT_TIMESPAN_SECONDS = 3600
# Look-back window for finding the network and VLAN of tracked clients that are not
# among the current clients; the longest the API allows.
CLIENT_HISTORY_TIMESPAN_SECONDS = 31 * 24 * 3600

# Product types that serve clients and therefore get a client count sensor.
CLIENT_PRODUCT_TYPES = frozenset({"appliance", "switch", "wireless"})

DEVICE_STATUSES = ["online", "offline", "alerting", "dormant"]

# Devices with WAN uplinks: security appliances, teleworker gateways and cellular
# gateways.
UPLINK_PRODUCT_TYPES = frozenset({"appliance", "cellularGateway"})
UPLINK_STATUSES = ["active", "ready", "connecting", "not_connected", "failed"]
