"""Water Grip wire format: framing and message decoding, with no Bluetooth dependency.

See docs/protocol.md for how each field was identified.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass

NAME_PREFIX = "QWG1W_"
CHAR_UUID = "f7b4a8c2-3d6e-4f19-9c42-87e32a5c1d11"
POWER_UUID = "00002bed-0000-1000-8000-00805f9b34fb"  # Standard Battery Level Status.

HEADER_SIZE = 3
MAX_FRAME = 20  # What fits in one write before a larger MTU is negotiated.
FIELD_CLOCK = 4
FIELD_LIVE = 101
FIELD_VOLUME = 122

# Envelope fields 1-3, sent unchanged by the official app in every request.
_REQUEST_ENVELOPE = bytes.fromhex("080410011801")

_VARINT, _FIXED64, _BYTES, _FIXED32 = 0, 1, 2, 5


class ProtocolError(ValueError):
    """The device sent something that does not match the known format."""


@dataclass(frozen=True, slots=True)
class LiveData:
    """Response to a live-data request."""

    flow: float
    """Flow in litres per hour. Signed and unfiltered: expect noise around zero when idle."""
    water_temperature: float
    """Water temperature in degrees Celsius."""
    clock: int
    """Device clock in seconds. Probably uptime."""
    measurement_quality: int
    """5 normally, and 1 when there was no valid measurement, with a flow of exactly 0."""
    pipe_diameter: int
    """Probably the pipe size selected in the app, in millimetres. Only 20 has been seen."""
    ambient_temperature: float
    """Air temperature at the device in degrees Celsius."""
    flow_stdev: float
    """Probably the standard deviation of the flow in litres per hour. Updated every 12 s."""


@dataclass(frozen=True, slots=True)
class PowerStatus:
    """How the device is powered."""

    wired: bool | None
    """Whether USB-C power is connected. None if the device does not know."""
    battery_level: int | None
    """Battery level in percent."""


def parse_power(data: bytes) -> PowerStatus:
    """Decode the standard Battery Level Status characteristic.

    Its charging type and battery fault bits are left out: they read the same with and
    without USB-C power, so they do not seem to mean anything on this device.
    """
    if len(data) < 3:
        raise ProtocolError("battery status is too short")
    has_identifier, has_level = data[0] & 1, data[0] & 2
    level_at = 5 if has_identifier else 3
    if has_level and len(data) <= level_at:
        raise ProtocolError("battery status has no level")
    return PowerStatus(
        wired={0: False, 1: True}.get(data[1] >> 1 & 3),
        battery_level=data[level_at] if has_level else None,
    )


def encode_varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while shift < 70:
        if pos >= len(data):
            raise ProtocolError("truncated varint")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
    raise ProtocolError("varint too long")


def _iter_fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    pos = 0
    while pos < len(data):
        tag, pos = _read_varint(data, pos)
        number, wire_type = tag >> 3, tag & 7
        if wire_type == _VARINT:
            value, pos = _read_varint(data, pos)
            yield number, value
            continue
        if wire_type == _BYTES:
            size, pos = _read_varint(data, pos)
        elif wire_type == _FIXED32:
            size = 4
        elif wire_type == _FIXED64:
            size = 8
        else:
            raise ProtocolError(f"unsupported wire type {wire_type}")
        if pos + size > len(data):
            raise ProtocolError("truncated field")
        yield number, data[pos : pos + size]
        pos += size


def decode_fields(data: bytes) -> dict[int, int | bytes]:
    """Decode one protobuf message. Fixed-width and nested fields are left as bytes."""
    return dict(_iter_fields(data))


# proto3 omits fields that equal zero, so a missing field means 0 rather than an error.


def _int(fields: dict[int, int | bytes], number: int) -> int:
    value = fields.get(number, 0)
    if not isinstance(value, int):
        raise ProtocolError(f"field {number} is not an integer")
    return value


def _fixed32(fields: dict[int, int | bytes], number: int, fmt: str) -> int | float:
    value = fields.get(number, bytes(4))
    if not isinstance(value, bytes) or len(value) != 4:
        raise ProtocolError(f"field {number} is not 32-bit")
    return struct.unpack(fmt, value)[0]


def _submessage(message: dict[int, int | bytes], number: int) -> dict[int, int | bytes]:
    value = message.get(number)
    if not isinstance(value, bytes):
        raise ProtocolError(f"message has no field {number}")
    return decode_fields(value)


def parse_live(message: dict[int, int | bytes]) -> LiveData:
    body = _submessage(message, FIELD_LIVE)
    return LiveData(
        flow=_fixed32(body, 1, "<f"),
        water_temperature=_fixed32(body, 2, "<f"),
        clock=_fixed32(message, FIELD_CLOCK, "<I"),
        measurement_quality=_int(body, 3),
        pipe_diameter=_int(body, 4),
        ambient_temperature=_fixed32(body, 5, "<f"),
        flow_stdev=_fixed32(body, 6, "<f"),
    )


def parse_volume(message: dict[int, int | bytes]) -> int:
    """Return the cumulative volume counter in litres."""
    return _int(_submessage(message, FIELD_VOLUME), 1)


def encode_request(field: int) -> bytes:
    """Build a read request: the standard envelope plus one empty submessage."""
    if field not in (FIELD_LIVE, FIELD_VOLUME):
        # Other field numbers include device configuration, so refuse to send them.
        raise ValueError(f"field {field} is not a known read request")
    return _REQUEST_ENVELOPE + encode_varint(field << 3 | _BYTES) + b"\x00"


def encode_frame(sequence: int, payload: bytes) -> bytes:
    """Wrap a payload in a single frame. Requests always fit, even at the smallest MTU."""
    if HEADER_SIZE + len(payload) > MAX_FRAME:
        raise ValueError("payload does not fit in one frame")
    return bytes((sequence & 0xFF, 0, 1)) + payload


class Reassembler:
    """Joins incoming frames back into complete payloads."""

    def __init__(self) -> None:
        self._sequence: int | None = None
        self._count = 0
        self._chunks: list[bytes] = []

    def feed(self, frame: bytes) -> bytes | None:
        """Add a frame. Returns the payload once its last frame arrives, otherwise None."""
        if len(frame) < HEADER_SIZE:
            raise ProtocolError("frame is shorter than its header")
        sequence, index, count = frame[:HEADER_SIZE]
        if index >= count:
            raise ProtocolError(f"frame index {index} out of range for count {count}")
        if index == 0:
            self._sequence, self._count, self._chunks = sequence, count, []
        elif (sequence, count, index) != (self._sequence, self._count, len(self._chunks)):
            # A frame was lost, so this message cannot be completed.
            self._sequence = None
            return None
        self._chunks.append(bytes(frame[HEADER_SIZE:]))
        if len(self._chunks) < count:
            return None
        self._sequence = None
        return b"".join(self._chunks)
