"""Constants for the Quintis LED Lights integration."""

from typing import Final

DOMAIN: Final = "quintis"
CONF_PRODUCT_ID: Final = "product_id"
LOCAL_NAME_PREFIX: Final = "IOTBT"

SERVICE_SET_EFFECT: Final = "set_effect"
SERVICE_SET_PALETTE: Final = "set_palette"
SERVICE_SET_PATTERN: Final = "set_pattern"
SERVICE_SET_MUSIC_MODE: Final = "set_music_mode"
SERVICE_SEND_RAW: Final = "send_raw"
SERVICE_GET_SCENES: Final = "get_scenes"

DEFAULT_SPEED: Final = 80
DEFAULT_BRIGHTNESS: Final = 100
DEFAULT_SENSITIVITY: Final = 60
