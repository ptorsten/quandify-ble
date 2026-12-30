import pytest

from fake_device import FakeGrip, load_capture


@pytest.fixture(scope="session")
def capture():
    return load_capture()


@pytest.fixture
def fake_grip(capture, monkeypatch) -> FakeGrip:
    fake = FakeGrip(capture)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", fake.establish)
    return fake
