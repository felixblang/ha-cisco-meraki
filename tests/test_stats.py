"""Tests for aggregating sensor readings into statistics."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.cisco_meraki.stats import (
    MerakiStatistic,
    StatisticKind,
    build_metadata,
)

T0 = datetime(2026, 10, 20, 10, 0, tzinfo=UTC)
# Late enough that the 10:00 hour may be written.
NOW = datetime(2026, 10, 20, 11, 30, tzinfo=UTC)


def _stat(kind: StatisticKind) -> MerakiStatistic:
    return MerakiStatistic(build_metadata("cisco_meraki:x", "X", "W", kind), kind)


def _minutes(stat: MerakiStatistic, values: dict[int, float]) -> None:
    for minute, value in values.items():
        stat.add(T0 + timedelta(minutes=minute), value)


def test_mean_rows() -> None:
    """Readings are averaged into 5-minute and hourly rows at their own times."""
    stat = _stat(StatisticKind.MEAN)
    _minutes(stat, {0: 10, 2: 20, 5: 30, 61: 40})

    short, hourly = stat.collect(NOW)
    assert short[0] == {
        "start": T0,
        "mean": 15,
        "min": 10,
        "max": 20,
    }
    assert short[1]["start"] == T0 + timedelta(minutes=5)
    assert short[1]["mean"] == 30
    # Periods without readings get no row.
    assert len(short) == 2
    assert hourly == [{"start": T0, "mean": 20, "min": 10, "max": 30}]

    # Nothing is written twice.
    assert stat.collect(NOW) == ([], [])


def test_incomplete_periods_wait() -> None:
    """A period is only written once a later reading shows it is complete."""
    stat = _stat(StatisticKind.MEAN)
    _minutes(stat, {0: 10, 3: 20})
    assert stat.collect(NOW) == ([], [])

    _minutes(stat, {6: 30})
    short, hourly = stat.collect(NOW)
    assert [row["start"] for row in short] == [T0]
    assert hourly == []


def test_waits_for_home_assistant_to_compile() -> None:
    """Rows are only written for periods Home Assistant has compiled itself."""
    stat = _stat(StatisticKind.MEAN)
    _minutes(stat, {0: 10, 61: 20})

    # Home Assistant has only compiled up to 10:30.
    short, hourly = stat.collect(T0 + timedelta(minutes=30))
    assert [row["start"] for row in short] == [T0]
    assert hourly == []

    # Once it has compiled the whole hour, the hour can be written too.
    _, hourly = stat.collect(T0 + timedelta(minutes=60))
    assert [row["start"] for row in hourly] == [T0]


def test_duplicates_and_old_readings_are_ignored() -> None:
    """Readings that arrive through two paths are only counted once."""
    stat = _stat(StatisticKind.MEAN)
    assert stat.add(T0, 10)
    assert not stat.add(T0, 10)
    assert stat.add(T0 + timedelta(minutes=61), 20)
    stat.collect(NOW)
    # The 10:00 hour is written; a reading for it can no longer be used.
    assert not stat.add(T0 + timedelta(minutes=30), 99)


def test_energy_is_integrated_from_power() -> None:
    """Energy is the integral of power, as a running sum at the right times."""
    stat = _stat(StatisticKind.ENERGY)
    stat.hour_sum = 5.0
    stat.hour_done = stat.short_done = T0
    # 600 W for the first 30 minutes, then 1200 W.
    _minutes(stat, dict.fromkeys(range(30), 600))
    _minutes(stat, dict.fromkeys(range(30, 62), 1200))

    short, hourly = stat.collect(NOW)
    # 600 W for 5 minutes is 0.05 kWh.
    assert short[0]["start"] == T0
    assert short[0]["sum"] == pytest.approx(5.05)
    assert short[0]["state"] == short[0]["sum"]
    # 0.3 kWh in the first half hour plus 0.6 kWh in the second.
    assert hourly[0]["sum"] == pytest.approx(5.9)
    assert stat.hour_sum == pytest.approx(5.9)
    assert stat.energy_total == pytest.approx(5.9 + 0.02)


def test_energy_skips_gaps() -> None:
    """Power is not assumed while a sensor was not reporting."""
    stat = _stat(StatisticKind.ENERGY)
    _minutes(stat, {0: 600, 1: 600, 40: 600, 41: 600})
    # Two minutes of 600 W; the 39 minutes in between are a gap.
    assert stat.energy_total == pytest.approx(0.02)


@pytest.mark.parametrize("kind", [StatisticKind.MEAN, StatisticKind.ENERGY])
def test_long_backfill_is_collected_quickly(kind: StatisticKind) -> None:
    """
    A day of readings after two weeks offline is collected without a long block.

    Statistics resume where they were last written, and some sensors report every
    second. This runs on the event loop, so it has to stay far below a second.
    """
    stat = _stat(kind)
    stat.hour_done = stat.short_done = T0 - timedelta(days=14)
    for second in range(24 * 3600):
        stat.add(T0 + timedelta(seconds=second), 600)

    started = time.perf_counter()
    short, hourly = stat.collect(T0 + timedelta(days=1))
    assert time.perf_counter() - started < 1

    # The last hour and 5 minutes wait for a later reading to complete them.
    assert hourly[-1]["start"] == T0 + timedelta(hours=22)
    assert short[-1]["start"] == T0 + timedelta(hours=23, minutes=50)
    if kind is StatisticKind.MEAN:
        # Only the day with readings has rows.
        assert len(short) == 24 * 12 - 1
        assert len(hourly) == 23
    else:
        # The energy rows carry on through the gap; 600 W for 23 hours is 13.8 kWh.
        assert len(hourly) == 14 * 24 + 23
        assert hourly[-1]["sum"] == pytest.approx(13.8, abs=1e-3)
