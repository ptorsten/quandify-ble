"""A simulated Water Grip that replays the captured pump run."""

import json
from pathlib import Path

from bleak.exc import BleakCharacteristicNotFoundError

from quandify_ble import protocol

CAPTURE = Path(__file__).parent / "fixtures" / "pump_run.json"


def load_capture() -> list[tuple[float, str, bytes]]:
    """App traffic recorded while a pump started: (seconds, "tx" or "rx", frame)."""
    return [(t, d, bytes.fromhex(h)) for t, d, h in json.loads(CAPTURE.read_text())]


def split_frames(sequence: int, payload: bytes, max_frame: int) -> list[bytes]:
    """Split a payload the way the device does."""
    size = max_frame - protocol.HEADER_SIZE
    chunks = [payload[i : i + size] for i in range(0, len(payload), size)]
    return [bytes((sequence & 0xFF, i, len(chunks))) + c for i, c in enumerate(chunks)]


class FakeGrip:
    """Stands in for the connected BleakClient, answering with replies from the capture."""

    def __init__(self, capture, *, mtu=515):
        self.replies = {}
        for _, direction, frame in capture:
            if direction == "rx":
                field = max(protocol.decode_fields(frame[3:]))
                self.replies.setdefault(field, []).append(frame[3:])
        self.mtu = mtu
        self.ignore = 0
        self.write_error = None
        self.power = bytes.fromhex("06e3080004")
        self.drop_on_write = False
        self.connections = 0
        self.is_connected = False
        self.written, self.sequence, self.served = [], 0, 0

    async def establish(self, _client_class, _device, _name, disconnected_callback, **_kwargs):
        self.on_disconnect = disconnected_callback
        self.is_connected = True
        self.connections += 1
        return self

    async def disconnect(self):
        if self.is_connected:
            self.is_connected = False
            self.on_disconnect(self)

    async def read_gatt_char(self, uuid):
        assert uuid == protocol.POWER_UUID
        if self.power is None:
            raise BleakCharacteristicNotFoundError(uuid)
        return bytearray(self.power)

    async def start_notify(self, uuid, callback):
        assert uuid == protocol.CHAR_UUID
        self.notify = callback

    def send(self, payload):
        for frame in split_frames(self.sequence, payload, self.mtu - 3):
            self.notify(None, bytearray(frame))
        self.sequence = (self.sequence + 1) & 0xFF

    async def write_gatt_char(self, uuid, data, response):
        assert uuid == protocol.CHAR_UUID and response
        assert len(data) <= 20
        self.written.append(bytes(data))
        if self.write_error:
            raise self.write_error
        if self.drop_on_write:
            await self.disconnect()
            return
        if self.ignore:
            self.ignore -= 1
            return
        self.send(STATUS)
        replies = self.replies[max(protocol.decode_fields(data[3:]))]
        self.send(replies[min(self.served // 2, len(replies) - 1)])
        self.served += 1


# An unrequested status message, as sent by the device after connecting.
STATUS = bytes.fromhex("080210042507fbe000aa080408011801")
