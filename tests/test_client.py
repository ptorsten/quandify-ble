import asyncio
import time

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from quandify_ble import WaterGrip

DEVICE = BLEDevice("7C:2C:67:00:00:01", "QWG1W_TEST", None)


async def test_read(fake_grip):
    async with WaterGrip(DEVICE) as grip:
        assert grip.is_connected
        reading = await grip.read()
    assert not fake_grip.is_connected
    assert reading.flow == pytest.approx(-15.467, abs=0.001)
    assert reading.flow_lpm == pytest.approx(reading.flow / 60)
    assert reading.water_temperature == pytest.approx(19.426, abs=0.001)
    assert reading.ambient_temperature == reading.live.ambient_temperature
    assert reading.total_volume == 21843


async def test_read_with_smallest_mtu(fake_grip):
    fake_grip.mtu = 23
    async with WaterGrip(DEVICE) as grip:
        assert (await grip.read()).total_volume == 21843


async def test_sequence_wraps(fake_grip):
    async with WaterGrip(DEVICE) as grip:
        for _ in range(150):
            await grip.read()
    assert [f[0] for f in fake_grip.written] == [i & 0xFF for i in range(300)]


async def test_concurrent_reads_do_not_mix(fake_grip):
    async with WaterGrip(DEVICE) as grip:
        live, volume = await asyncio.gather(grip.read_live(), grip.read_volume())
    assert live.clock == 3634301
    assert volume == 21843


async def test_stream(fake_grip):
    seen = []
    async with WaterGrip(DEVICE) as grip:
        async for reading in grip.stream(interval=0):
            seen.append(reading)
            if len(seen) == 200:
                break
    assert max(r.flow for r in seen) > 1900
    assert seen[-1].total_volume > seen[0].total_volume


async def test_one_missed_reply_is_retried(fake_grip):
    fake_grip.ignore = 1
    async with WaterGrip(DEVICE, response_timeout=0.02) as grip:
        assert (await grip.read()).total_volume == 21843
    assert len(fake_grip.written) == 3


async def test_timeout_keeps_the_connection(fake_grip):
    fake_grip.ignore = 2
    async with WaterGrip(DEVICE, response_timeout=0.02) as grip:
        with pytest.raises(TimeoutError):
            await grip.read()
        assert grip.is_connected
        assert (await grip.read()).total_volume == 21843
    assert fake_grip.connections == 1


async def test_disconnect_fails_the_pending_read(fake_grip):
    fake_grip.drop_on_write = True
    async with WaterGrip(DEVICE) as grip:
        with pytest.raises(ConnectionError):
            await grip.read()
        assert not grip.is_connected
        with pytest.raises(ConnectionError):
            await grip.read()


async def test_disconnect_interrupts_a_pause(fake_grip):
    async with WaterGrip(DEVICE) as grip:
        await grip.pause(0.01)
        asyncio.get_running_loop().call_later(0.02, fake_grip.on_disconnect, None)
        started = time.monotonic()
        with pytest.raises(ConnectionError):
            await grip.pause(30)
        assert time.monotonic() - started < 5


async def test_write_error_becomes_connection_error(fake_grip):
    fake_grip.write_error = BleakError("boom")
    async with WaterGrip(DEVICE) as grip:
        with pytest.raises(ConnectionError, match="boom"):
            await grip.read()


async def test_failed_connection_becomes_connection_error(monkeypatch):
    async def fail(*_args, **_kwargs):
        raise BleakError("not reachable")

    monkeypatch.setattr("bleak_retry_connector.establish_connection", fail)
    with pytest.raises(ConnectionError, match="not reachable"):
        await WaterGrip(DEVICE).connect()


async def test_can_reconnect(fake_grip):
    grip = WaterGrip(DEVICE)
    for _ in range(2):
        async with grip:
            await grip.read()
    assert fake_grip.connections == 2
    assert fake_grip.written[2][0] == 0


async def test_garbage_is_ignored(fake_grip):
    async with WaterGrip(DEVICE) as grip:
        fake_grip.notify(None, bytearray(b"\x00"))
        fake_grip.notify(None, bytearray(b"\x00\x00\x01\x0b"))
        assert (await grip.read()).total_volume == 21843


async def test_read_power(fake_grip):
    async with WaterGrip(DEVICE) as grip:
        power = await grip.read_power()
        assert (power.wired, power.battery_level) == (True, 0)
        fake_grip.power = None
        assert await grip.read_power() is None
    with pytest.raises(ConnectionError):
        await grip.read_power()
