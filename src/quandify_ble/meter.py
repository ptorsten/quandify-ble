"""Tells working measurements from failed ones, and keeps false volume out of the total.

The Water Grip has been seen to report a backward flow of 50 to 120 L/min for minutes while no
water moved. It added that to its volume counter as if it were normal use.
"""

from __future__ import annotations

from dataclasses import dataclass

from .client import Reading

GOOD_QUALITY = 5
# In 71000 readings from a working device, noise never went below -355 L/h.
BACKWARD_FLOW = -500
PROBLEM_AFTER = 10
"""Seconds without a good reading. Single failed readings are normal, about 1 in 100."""
PROBLEM_READINGS = 3
"""The least number of bad readings in a row, for when they are far apart."""
WORKING_AFTER = 60
"""Seconds of only good readings, since a few turn up in the middle of a problem too."""


@dataclass(frozen=True, slots=True)
class Measurement:
    """A reading, and what can be trusted in it."""

    reading: Reading
    flow: float | None
    """Flow in litres per hour, never negative. None while it is not known."""
    total_volume: int
    """The volume counter in litres, without what it counted during backward flow or a problem."""
    problem: bool
    """Whether the device is not measuring properly, so that it could miss a leak."""


class Meter:
    """Checks every reading from one device, in order."""

    def __init__(self, ignored: int = 0) -> None:
        self.ignored = ignored
        """Litres left out of the total. Save it, or the total jumps after a restart."""
        self._problem = False
        self._bad: bool | None = None
        self._since = 0.0
        self._count = 0
        self._raw_flow: float | None = None
        self._flow: float | None = None
        self._counter: int | None = None

    def update(self, reading: Reading, now: float) -> Measurement:
        """Add a reading taken at ``now``, in seconds on any clock that only moves forward."""
        flow, counter = reading.flow, reading.total_volume
        failed = reading.live.measurement_quality != GOOD_QUALITY
        backward = flow < BACKWARD_FLOW
        # A real measurement always has some noise, so an identical one is an old one.
        bad = failed or backward or flow == self._raw_flow
        self._raw_flow = flow

        if self._counter is None:
            self._counter = counter
        elif counter < self._counter:  # The device was reset.
            self._counter, self.ignored = counter, 0
        elif not failed:  # A failed reading has no direction, so wait for the next one.
            # During a problem, a single good reading between bad ones proves nothing.
            if backward or (self._problem and self._bad):
                self.ignored += counter - self._counter
            self._counter = counter

        if bad is not self._bad:
            self._bad, self._since, self._count = bad, now, 0
        self._count += 1
        elapsed = now - self._since
        if bad and elapsed >= PROBLEM_AFTER and self._count >= PROBLEM_READINGS:
            self._problem = True
        elif not bad and elapsed >= WORKING_AFTER:
            self._problem = False
        if not bad:
            self._flow = max(0.0, flow)
        return Measurement(
            reading=reading,
            flow=None if self._problem else self._flow,
            total_volume=self._counter - self.ignored,
            problem=self._problem,
        )
