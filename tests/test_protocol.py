import pytest

from fake_device import split_frames
from quandify_ble import protocol
from quandify_ble.protocol import ProtocolError, Reassembler


def decode(frame: bytes) -> dict:
    return protocol.decode_fields(Reassembler().feed(frame))


def replies(capture, field):
    for t, direction, frame in capture:
        if direction == "rx" and field in (message := decode(frame)):
            yield t, message


def test_requests_match_the_app(capture):
    sent = [frame for _, direction, frame in capture if direction == "tx"]
    assert len(sent) > 400
    for frame in sent:
        field = max(decode(frame))
        payload = protocol.encode_request(field)
        assert protocol.encode_frame(frame[0], payload) == frame


def test_unknown_requests_are_refused():
    with pytest.raises(ValueError):
        protocol.encode_request(132)


def test_oversized_request_is_refused():
    with pytest.raises(ValueError):
        protocol.encode_frame(0, bytes(18))


def test_first_live_reply(capture):
    live = protocol.parse_live(next(replies(capture, protocol.FIELD_LIVE))[1])
    assert live.flow == pytest.approx(-15.467, abs=0.001)
    assert live.water_temperature == pytest.approx(19.426, abs=0.001)
    assert live.clock == 3634301
    assert (live.measurement_quality, live.pipe_diameter) == (5, 20)
    assert live.ambient_temperature == pytest.approx(21.15234375, abs=0.001)


def test_flow_integrates_to_the_volume_counter(capture):
    """Establishes the units: L/h for flow and litres for the counter."""
    flow = [(t, protocol.parse_live(m).flow) for t, m in replies(capture, protocol.FIELD_LIVE)]
    volume = [protocol.parse_volume(m) for _, m in replies(capture, protocol.FIELD_VOLUME)]
    running = [(a, b) for a, b in zip(flow, flow[1:], strict=False) if b[1] > 100]
    litres = sum((a[1] + b[1]) / 2 * (b[0] - a[0]) for a, b in running) / 3600
    assert volume[-1] - volume[0] == 17
    assert litres == pytest.approx(17, abs=1)


def test_missing_fields_are_zero():
    live = protocol.parse_live({protocol.FIELD_LIVE: b""})
    assert live.flow == 0
    assert live.water_temperature == 0


def test_missing_submessage_is_an_error():
    with pytest.raises(ProtocolError):
        protocol.parse_live({})


@pytest.mark.parametrize("max_frame", [20, 23, 512])
def test_split_and_reassemble(max_frame):
    payload = bytes(range(230))
    frames = split_frames(7, payload, max_frame)
    assert all(len(f) <= max_frame for f in frames)
    reassembler = Reassembler()
    results = [reassembler.feed(f) for f in frames]
    assert results[-1] == payload
    assert all(r is None for r in results[:-1])


def test_lost_frame_drops_only_that_message():
    first = split_frames(1, bytes(40), 20)
    second = split_frames(2, b"x" * 40, 20)
    reassembler = Reassembler()
    assert [reassembler.feed(f) for f in (first[0], first[2])] == [None, None]
    assert [reassembler.feed(f) for f in second][-1] == b"x" * 40


@pytest.mark.parametrize("frame", [b"", b"\x00\x00", b"\x00\x01\x01", b"\x00\x00\x00"])
def test_bad_header(frame):
    with pytest.raises(ProtocolError):
        Reassembler().feed(frame)


@pytest.mark.parametrize("data", ["80", "0d0000", "0a05ff", "0b"])
def test_corrupt_protobuf(data):
    with pytest.raises(ProtocolError):
        protocol.decode_fields(bytes.fromhex(data))


@pytest.mark.parametrize(
    ("data", "wired", "level"),
    [
        ("06e1080404", False, 4),  # Read from the device on batteries.
        ("06e3080004", True, 0),  # Read from the device on USB-C.
        ("00e500", None, None),
        ("0303003412" + "37", True, 55),  # With an identifier before the level.
    ],
)
def test_power(data, wired, level):
    power = protocol.parse_power(bytes.fromhex(data))
    assert (power.wired, power.battery_level) == (wired, level)


@pytest.mark.parametrize("data", ["", "06e3", "02e308", "03e3083412"])
def test_bad_power(data):
    with pytest.raises(protocol.ProtocolError):
        protocol.parse_power(bytes.fromhex(data))
