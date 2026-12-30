import asyncio
import json
from types import SimpleNamespace

import pytest
from bleak.backends.device import BLEDevice

from quandify_ble import bridge

DEVICE = BLEDevice("7C:2C:67:00:00:01", "QWG1W_TEST", None)
STATE, STATUS = "quandify/TEST/state", "quandify/TEST/status"
CONFIG = "homeassistant/device/quandify_TEST/config"


class FakeMqtt:
    def __init__(self):
        self.connected, self.sent, self.will = False, [], None

    def is_connected(self):
        return self.connected

    def will_set(self, topic, payload, retain):
        self.will = (topic, payload, retain)

    def publish(self, topic, payload, retain):
        assert retain
        self.sent.append((topic, payload))

    def connect(self, *, refused=False):
        self.connected = not refused
        self.on_connect(self, None, None, SimpleNamespace(is_failure=refused), None)

    def on(self, topic):
        return [payload for t, payload in self.sent if t == topic]


@pytest.fixture
def client():
    return FakeMqtt()


@pytest.fixture
def awake(monkeypatch):
    """Whether the device advertises, and how often it was looked for."""
    awake = SimpleNamespace(event=asyncio.Event(), searches=0)
    awake.event.set()

    async def find(serial, timeout):
        awake.searches += 1
        await awake.event.wait()
        return DEVICE

    async def nothing(serial):
        return None

    monkeypatch.setattr(bridge, "find", find)
    monkeypatch.setattr(bridge, "find_connected", nothing)
    monkeypatch.setattr(bridge, "RETRY_DELAY", 0.01)
    return awake


@pytest.fixture
async def running(client, awake, fake_grip):
    task = asyncio.create_task(bridge.Bridge(bridge.Publisher(client), None, 0.001).run())
    yield task
    assert not task.done(), task
    task.cancel()


async def until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.001)


async def test_publishes_readings(client, running):
    client.connect()
    await until(lambda: len(client.on(STATE)) > 3)
    assert client.will == ("quandify/status", "offline", True)
    assert client.on("quandify/status") == ["online"]
    assert client.on(STATUS) == ["online"]
    assert json.loads(client.on(STATE)[0]) == {
        "flow": 0.0,
        "water_temperature": 19.4,
        "ambient_temperature": 21.2,
        "total_volume": 21843,
        "battery": 0,
        "wired_power": "ON",
    }


async def test_every_entity_has_a_value(client, running):
    client.connect()
    await until(lambda: client.on(STATUS))
    (config,) = map(json.loads, client.on(CONFIG))
    values = json.loads(client.on(STATE)[0])
    ids = set()
    for key, component in config["components"].items():
        ids.add(component["unique_id"])
        if component["state_topic"] == STATE:
            assert component["value_template"] == f"{{{{ value_json.{key} }}}}"
            assert key in values
    assert len(ids) == 7


async def test_broker_outage_does_not_touch_the_device(client, running, fake_grip):
    await until(lambda: fake_grip.served > 10)
    assert not client.sent
    client.connect(refused=True)
    assert not client.sent
    client.connect()
    assert {topic for topic, _ in client.sent} == {"quandify/status", STATE, CONFIG, STATUS}
    assert fake_grip.connections == 1


async def test_reconnects_at_once(client, running, fake_grip, awake, monkeypatch):
    monkeypatch.setattr(bridge, "RETRY_DELAY", 60)
    client.connect()
    await until(lambda: client.on(STATUS) == ["online"])
    await fake_grip.disconnect()
    await until(lambda: client.on(STATUS) == ["online", "offline", "online"])
    assert fake_grip.connections == 2


async def test_waits_for_a_button_press(client, running, fake_grip, awake):
    client.connect()
    await until(lambda: client.on(STATUS) == ["online"])
    awake.event.clear()
    await fake_grip.disconnect()
    await until(lambda: awake.searches == 2)
    assert client.on(STATUS) == ["online", "offline"]
    awake.event.set()
    await until(lambda: client.on(STATUS)[-1] == "online")


async def test_missed_polls_keep_the_connection(client, running, fake_grip, monkeypatch):
    original = bridge.WaterGrip.read
    missed = 0

    async def read(self):
        nonlocal missed
        if client.on(STATUS) and missed < bridge.MAX_MISSED_POLLS - 1:
            missed += 1
            raise TimeoutError
        return await original(self)

    monkeypatch.setattr(bridge.WaterGrip, "read", read)
    client.connect()
    await until(lambda: missed == bridge.MAX_MISSED_POLLS - 1)
    count = len(client.on(STATE))
    await until(lambda: len(client.on(STATE)) > count)
    assert fake_grip.connections == 1


async def test_survives_unexpected_errors(client, running, fake_grip, monkeypatch, caplog):
    client.connect()
    await until(lambda: client.on(STATUS) == ["online"])
    with monkeypatch.context() as patch:
        patch.setattr(bridge, "state", lambda *_: 1 / 0)
        await until(lambda: client.on(STATUS)[-1] == "offline")
    await until(lambda: client.on(STATUS)[-1] == "online")
    assert "Unexpected error" in caplog.text


@pytest.fixture
def no_power_status(fake_grip):
    fake_grip.power = None


async def test_unknown_power(client, no_power_status, running):
    client.connect()
    await until(lambda: client.on(STATE))
    values = json.loads(client.on(STATE)[-1])
    assert values["battery"] is None and values["wired_power"] is None


@pytest.mark.parametrize(
    ("flow", "shown"), [(-2.7, "0.0"), (-0.001, "0.0"), (0.0, "0.0"), (0.126, "0.13"), (30, "30")]
)
def test_flow_is_never_negative(flow, shown):
    reading = SimpleNamespace(
        flow_lpm=flow, water_temperature=18.4, ambient_temperature=21, total_volume=1
    )
    assert str(bridge.state(reading, None)["flow"]) == shown


def test_client_id_is_stable():
    # The broker only replaces a dead connection if the new one has the same name.
    assert bridge.client_id("TEST") == "quandify-ble-TEST"
    assert bridge.client_id(None) == bridge.client_id(None) != "quandify-ble-"
