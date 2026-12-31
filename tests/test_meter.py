import pytest

from quandify_ble import LiveData, Meter, Reading


def reading(flow, volume, quality=5):
    live = LiveData(
        flow=flow,
        water_temperature=19.6,
        clock=1,
        measurement_quality=quality,
        pipe_diameter=20,
        ambient_temperature=25.0,
        flow_stdev=20.0,
    )
    return Reading(live=live, total_volume=volume)


class Feed:
    """Gives a meter one reading per interval."""

    def __init__(self, interval=1, **kwargs):
        self.meter, self.interval, self.now = Meter(**kwargs), interval, 0

    def __call__(self, *args):
        self.now += self.interval
        return self.meter.update(reading(*args), self.now)

    def noise(self, seconds, volume):
        for _ in range(seconds // self.interval):
            # Two readings in a row are never the same, as on a working device.
            result = self(-20 + self.now // self.interval % 7 * 6.5, volume)
        return result


@pytest.mark.parametrize("interval", [1, 5])
def test_backward_flow_is_a_problem_and_not_counted(interval):
    feed = Feed(interval)
    assert not feed.noise(60, 100).problem
    for i in range(60 // interval):
        result = feed(-2400 - i, 100 + i)
    assert result.problem
    assert result.flow is None
    assert result.total_volume == 100


def test_volume_during_a_failed_reading_waits_for_the_direction():
    feed = Feed()
    feed.noise(10, 100)
    assert feed(0, 102, 1).total_volume == 100
    assert feed(-2400, 103).total_volume == 100
    assert feed.meter.ignored == 3

    feed = Feed()
    feed.noise(10, 100)
    assert feed(0, 102, 1).total_volume == 100
    assert feed(1200, 103).total_volume == 103
    assert feed.meter.ignored == 0


def test_single_failed_readings_do_not_interrupt_the_flow():
    feed = Feed()
    feed(760, 100)
    result = feed(0, 100, 1)
    assert result.flow == 760
    assert not result.problem


@pytest.mark.parametrize("args", [(0, 100, 1), (1.37, 100), (-600, 100)])
def test_problem_starts_after_ten_seconds(args):
    feed = Feed()
    feed.noise(30, 100)
    feed(*args)
    results = [feed(*args).problem for _ in range(20)]
    assert results.index(True) in (9, 10)


def test_two_failed_readings_far_apart_are_not_a_problem():
    feed = Feed(interval=30)
    feed.noise(120, 100)
    assert not feed(0, 100, 1).problem
    assert not feed(0, 100, 1).problem
    assert feed(0, 100, 1).problem


def test_problem_ends_after_a_minute_of_good_readings():
    feed = Feed()
    for _ in range(20):
        feed(0, 100, 1)
    assert feed.noise(50, 100).problem
    feed(0, 100, 1)
    assert feed.noise(50, 100).problem
    result = feed.noise(20, 100)
    assert not result.problem
    assert result.flow is not None


def test_volume_during_a_problem_needs_two_good_readings():
    feed = Feed()
    feed.noise(10, 100)
    for _ in range(20):
        feed(0, 100, 1)
    # Seen on the device: one odd reading, and the counter goes up by one.
    assert feed(690, 101).total_volume == 100
    assert feed(0, 101, 1).total_volume == 100
    # The pump runs, and the readings are good again.
    feed(400, 101)
    assert feed(900, 102).total_volume == 101
    assert feed(1200, 103).total_volume == 102


def test_noise_is_shown_as_zero():
    feed = Feed()
    assert feed(-354.8, 100).flow == 0
    assert feed(-15, 100).flow == 0
    assert feed(12, 100).flow == 12


def test_ignored_volume_carries_over():
    feed = Feed(ignored=442)
    assert feed(1, 22513).total_volume == 22071
    assert feed(900, 22520).total_volume == 22078


def test_a_reset_counter_starts_over():
    feed = Feed(ignored=442)
    feed(1, 22513)
    assert feed(2, 0).total_volume == 0
    assert feed.meter.ignored == 0
