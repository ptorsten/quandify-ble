"""Constants for the Quandify Water Grip Bluetooth integration."""

import logging

DOMAIN = "quandify_ble"
LOGGER = logging.getLogger(__package__)

CONF_INTERVAL = "interval"
DEFAULT_INTERVAL = 5
MIN_INTERVAL = 1
# The Water Grip has been seen to keep an idle connection for 40 seconds, so stay below that.
MAX_INTERVAL = 30
