"""The water balance findings of @Megalos's code review, on his figures.

- #1074: a dry window that starts above field capacity is replayed too. The
  drainage depends on how full the bucket is while the plants dry it, so the
  order of the two matters even without rain.
- #1075: a zone whose ET the weather service provides follows the service's
  own hours in the replay, not an estimate from the sun.
- #1077: a value Open-Meteo has no figure for is not a zero, and a window it
  does not cover is not read as a whole one.
- #1078: the water stress coefficient (FAO-56 Ks) follows the bucket through
  the window instead of being fixed at its start.
"""

import datetime
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from homeassistant.util.unit_system import METRIC_SYSTEM

from custom_components.smart_irrigation import const
from custom_components.smart_irrigation.calculation import CalculationMixin
from custom_components.smart_irrigation.water_balance import replay_window
from custom_components.smart_irrigation.weathermodules.OpenMeteoClient import (
    OpenMeteoClient,
    hours_of_window,
)

RATE = 50.8  # mm/h at saturation, the default


class _Module:
    name = "Static"

    def __init__(self, change):
        self._change = change

    def calculate(self):
        return self._change


class _Coordinator(CalculationMixin):
    def __init__(self, change):
        self.hass = MagicMock()
        self.hass.config.units = METRIC_SYSTEM
        self.hass.config.language = "en"
        self.store = MagicMock()
        self.store.get_config = MagicMock(return_value={})
        self.store.get_module = MagicMock(
            return_value={const.MODULE_ID: 1, const.MODULE_NAME: "Static"}
        )
        self.getModuleInstanceByID = AsyncMock(return_value=_Module(change))
        self._build_calc_record = MagicMock(return_value=None)


def _zone(bucket, maximum=14.0, rate=RATE, taw=None, depletion=None):
    zone = {
        const.ZONE_ID: 1,
        const.ZONE_NAME: "Lawn",
        const.ZONE_STATE: const.ZONE_STATE_AUTOMATIC,
        const.ZONE_MODULE: 1,
        const.ZONE_MAPPING: None,
        const.ZONE_BUCKET: bucket,
        const.ZONE_MAXIMUM_BUCKET: maximum,
        const.ZONE_DRAINAGE_RATE: rate,
        const.ZONE_MULTIPLIER: 1.0,
        const.ZONE_SIZE: 50.0,
        const.ZONE_THROUGHPUT: 10.0,
        const.ZONE_MAXIMUM_DURATION: 3600,
        const.ZONE_LEAD_TIME: 0,
        const.ZONE_IRRIGATION_THRESHOLD: 0,
    }
    if taw is not None:
        zone[const.ZONE_AVAILABLE_WATER] = taw
        zone[const.ZONE_ALLOWED_DEPLETION] = depletion
    return zone


async def _day(zone, change):
    """One day of the zone's balance with a daily change of ``change`` mm."""
    return await _Coordinator(change).calculate_module(
        zone, {const.MAPPING_DATA_MULTIPLIER: 1.0}, []
    )


# --- #1074: drainage and drying together, without rain ----------------------


async def test_a_dry_day_above_field_capacity_is_replayed():
    """+5 mm, 14 mm maximum, 50.8 mm/h, 4 mm of ETc: no longer +0.97 mm.

    The single step took the whole day's ET first and drained what was left,
    +0.97 mm. Drying and draining together, the bucket ends below field
    capacity, where the review's own replay put it.
    """
    data = await _day(_zone(5.0), -4.0)

    expected = replay_window(5.0, -4.0, 0.0, 24.0, None, 14.0, RATE)
    assert data[const.ZONE_BUCKET] == pytest.approx(expected.bucket)
    assert data[const.ZONE_BUCKET] < 0.0
    assert data[const.ZONE_CURRENT_DRAINAGE] == pytest.approx(expected.drainage)


async def test_the_drainage_the_single_step_missed_is_counted():
    """+3 mm and 3 mm of ETc: the single step drained nothing at all."""
    data = await _day(_zone(3.0), -3.0)

    assert data[const.ZONE_CURRENT_DRAINAGE] > 0.3


async def test_a_dry_day_below_field_capacity_is_the_same_single_step():
    data = await _day(_zone(-2.0), -4.0)

    assert data[const.ZONE_BUCKET] == pytest.approx(-6.0)
    assert data[const.ZONE_CURRENT_DRAINAGE] == 0


async def test_a_fixed_gain_still_drains_as_one_step():
    """A static module's gain is no evapotranspiration to spread over the day."""
    data = await _day(_zone(0.0, maximum=24.0), 8.0)

    assert data[const.ZONE_BUCKET] == pytest.approx(4.26, abs=0.01)


# --- #1078: the stress follows the bucket ------------------------------------


async def test_the_stress_follows_the_drying_soil():
    """TAW 14 mm, 50 % allowed, -7 mm and 4 mm of ETc: -10.05 mm, not -11.

    Past the allowed depletion the plants draw in proportion to what is left:
    D = 14 - 7 exp(-4/7) = 10.05 mm at the end of the day (FAO-56 Eq. 84).
    """
    data = await _day(_zone(-7.0, taw=14.0, depletion=50), -4.0)

    assert data[const.ZONE_BUCKET] == pytest.approx(-10.05, abs=0.01)
    # The change reported is what the plants actually drew.
    assert data[const.ZONE_DELTA] == pytest.approx(-3.05, abs=0.01)


async def test_no_stress_within_the_allowed_depletion():
    data = await _day(_zone(-1.0, taw=14.0, depletion=50), -4.0)

    assert data[const.ZONE_BUCKET] == pytest.approx(-5.0)


async def test_a_day_that_crosses_the_allowed_depletion_slows_from_there():
    """-5 mm to past -7: full ET to -7, then the stress, so above -9."""
    data = await _day(_zone(-5.0, taw=14.0, depletion=50), -4.0)

    assert -9.0 < data[const.ZONE_BUCKET] < -8.5


def test_the_replay_counts_the_stressed_evapotranspiration():
    done = replay_window(
        -7.0, -4.0, 0.0, 24.0, None, None, 0.0, stress=lambda b: (14 + b) / 7
    )
    assert done.et == pytest.approx(done.bucket + 7.0)


# --- #1075: the service's own hours ------------------------------------------

DAY = datetime.datetime(2026, 6, 21)
HOURLY_ET = {8: 0.1, 9: 0.2, 10: 0.3, 11: 0.4, 12: 0.5}


def _at(hour, minute=0):
    return DAY + datetime.timedelta(hours=hour, minutes=minute)


def _et_history(missing=()):
    hours = range(24)
    return {
        "hourly": {
            "time": [int(_at(h).timestamp()) for h in hours],
            "et0_fao_evapotranspiration": [
                None if h in missing else HOURLY_ET.get(h, 0.0) for h in hours
            ],
        }
    }


def _client():
    return OpenMeteoClient(latitude=47.6, longitude=19.36)


def test_the_hourly_et0_gives_each_hour_its_part():
    parts = []
    with patch.object(OpenMeteoClient, "_request", return_value=_et_history()):
        total = _client().get_hourly_et0(_at(7, 30), _at(12), parts)

    assert total == pytest.approx(1.45)
    assert sum(mm for _, mm in parts) == pytest.approx(total)
    # The half hour ending 08:00 is half of its 0.1 mm, in the middle of it.
    moment, mm = parts[0]
    assert mm == pytest.approx(0.05)
    assert moment == datetime.datetime.fromtimestamp(
        _at(7, 45).timestamp(), tz=datetime.UTC
    )


async def test_a_service_provided_et_hands_its_hours_to_the_replay():
    class _C(CalculationMixin):
        pass

    coordinator = _C()
    coordinator.hass = MagicMock()
    coordinator.hass.async_add_executor_job = AsyncMock(
        side_effect=lambda func, *args: func(*args)
    )
    coordinator.use_weather_service = True
    coordinator.store = MagicMock()
    coordinator.store.get_config.return_value = {const.CONF_HOURLY_CALCULATION: True}
    coordinator.store.get_mapping.return_value = {
        const.MAPPING_MAPPINGS: {
            const.MAPPING_EVAPOTRANSPIRATION: {
                const.MAPPING_CONF_SOURCE: const.MAPPING_CONF_SOURCE_WEATHER_SERVICE
            }
        }
    }
    coordinator.zone_window_start = Mock(
        return_value=datetime.datetime.now() - datetime.timedelta(hours=3)
    )
    hour = (datetime.datetime.now(datetime.UTC), 0.4)

    def fetch(since, now, per_hour=None):
        per_hour.append(hour)
        return 0.4

    coordinator._WeatherServiceClient = Mock(get_hourly_et0=fetch)
    per_hour = []
    result = await coordinator._hourly_service_et(
        {const.ZONE_MAPPING: 0}, per_hour=per_hour
    )

    assert result[0] == pytest.approx(0.4)
    assert per_hour == [hour]


# --- #1077: no figure is not zero --------------------------------------------


def test_a_missing_hour_of_et0_leaves_the_window_unread():
    """The zone then keeps the daily figure rather than a day missing an hour."""
    parts = []
    with patch.object(
        OpenMeteoClient, "_request", return_value=_et_history(missing=(10,))
    ):
        client = _client()
        assert client.get_hourly_et0(_at(8), _at(12), parts) is None
        assert parts == []
        # A window the hole is not in reads as before.
        assert client.get_hourly_et0(_at(10), _at(12)) == pytest.approx(0.9)


def test_a_window_past_the_series_is_unread():
    with patch.object(OpenMeteoClient, "_request", return_value=_et_history()):
        assert _client().get_hourly_et0(_at(20), _at(26)) is None


def test_a_rain_forecast_with_a_hole_in_the_window_is_unread():
    stamps = [int(_at(h).timestamp()) for h in range(1, 30)]
    doc = {
        "hourly": {
            "time": stamps,
            "precipitation": [None if i == 5 else 1.0 for i in range(len(stamps))],
            "precipitation_probability": [100] * len(stamps),
        }
    }
    with patch.object(OpenMeteoClient, "_request", return_value=doc):
        client = _client()
        assert client.get_expected_rain_ahead(_at(2), _at(10)) is None
        assert client.get_expected_rain_ahead(_at(8), _at(10)) == pytest.approx(2.0)


def test_mismatched_series_are_not_cut_short():
    """A list of values shorter than its stamps is an error, not a shorter day."""
    doc = {
        "hourly": {
            "time": [int(_at(h).timestamp()) for h in range(24)],
            "et0_fao_evapotranspiration": [0.1] * 20,
        }
    }
    with patch.object(OpenMeteoClient, "_request", return_value=doc):
        assert _client().get_hourly_et0(_at(8), _at(12)) is None


def test_the_hours_of_a_window():
    series = [(3600.0 * h, float(h)) for h in range(1, 6)]
    assert hours_of_window(series, 1800.0, 9000.0) == series[:3]
    assert hours_of_window(series, 1800.0, 9000.0, whole_hours=True) == series[:2]
    assert hours_of_window(series, 0.0, 7.0 * 3600) is None
