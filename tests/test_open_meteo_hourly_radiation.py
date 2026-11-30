"""Open-Meteo's hourly radiation history, the sun the hourly equation needs.

The equation wants each hour's own sun in MJ/m2. Open-Meteo publishes it as a
mean irradiance in W/m2 stamped with the END of the hour it averages ("average
of the preceding hour": 2 W/m2 stamped 08:00 and 56 stamped 09:00 on a day whose
sun rose a little before eight), so the client converts it and keys it by the
hour's start, the way the row builder asks (#879).
"""

from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import patch

import pytest
import requests

from custom_components.smart_irrigation import const
from custom_components.smart_irrigation.weathermodules.OpenMeteoClient import (
    WIND_10M_TO_2M,
    OpenMeteoClient,
)

DAY = datetime(2026, 6, 21)
# Mean irradiance of the hour ENDING at that stamp, in W/m2.
HOURLY_SUN = {6: 120.0, 7: 260.0, 8: 410.0, 9: 560.0, 10: 700.0}


def _at(hour, minute=0):
    return DAY + timedelta(hours=hour, minutes=minute)


def _history(missing=()):
    hours = range(24)
    return {
        "hourly": {
            "time": [int(_at(h).timestamp()) for h in hours],
            "shortwave_radiation": [
                None if h in missing else HOURLY_SUN.get(h, 0.0) for h in hours
            ],
        }
    }


def _client():
    return OpenMeteoClient(latitude=47.6, longitude=19.36)


def test_watts_become_the_hour_s_megajoules():
    """1 W/m2 held for an hour is 0.0036 MJ/m2."""
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history()):
        series = client.get_hourly_radiation(_at(5), _at(9))

    # The value stamped 06:00 is the hour that started at 05:00.
    assert series[_at(5).timestamp()] == pytest.approx(120.0 * 0.0036)
    assert series[_at(7).timestamp()] == pytest.approx(410.0 * 0.0036)


def test_the_sun_is_not_an_hour_late():
    """The hour starting at 09:00 is the one stamped 10:00, not the one stamped 09:00."""
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history()):
        series = client.get_hourly_radiation(_at(9), _at(10))

    assert series[_at(9).timestamp()] == pytest.approx(700.0 * 0.0036)


def test_the_hours_of_the_window_are_the_ones_returned():
    """Including the hour the window starts inside, which has sun in it."""
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history()):
        series = client.get_hourly_radiation(_at(7, 30), _at(10))

    assert sorted(series) == [
        _at(7).timestamp(),
        _at(8).timestamp(),
        _at(9).timestamp(),
    ]


def test_a_missing_hour_is_left_out_rather_than_read_as_night():
    """No figure is not no sun (#1077): the hourly rows fill the gap."""
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history(missing=(8,))):
        series = client.get_hourly_radiation(_at(6), _at(10))

    # The value stamped 08:00 is missing: the hour that started at 07:00.
    assert _at(7).timestamp() not in series
    assert _at(8).timestamp() in series


def test_an_empty_window_asks_nothing():
    client = _client()
    with patch.object(OpenMeteoClient, "_request") as request:
        assert client.get_hourly_radiation(_at(9), _at(9)) == {}
    request.assert_not_called()


def test_a_failed_request_is_none_so_the_caller_keeps_the_daily_equation():
    client = _client()
    with patch.object(
        OpenMeteoClient, "_request", side_effect=requests.RequestException("down")
    ):
        assert client.get_hourly_radiation(_at(6), _at(9)) is None


def test_a_document_without_the_field_is_none_too():
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value={"hourly": {}}):
        assert client.get_hourly_radiation(_at(6), _at(9)) is None


def test_something_that_is_not_a_moment_is_none():
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history()):
        assert client.get_hourly_radiation("yesterday", _at(9)) is None


def test_the_history_is_fetched_once_for_the_zones_that_share_it():
    """Every zone calculates within moments, and the estimate asks again."""
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history()) as request:
        client.get_hourly_radiation(_at(6), _at(9))
        client.get_hourly_radiation(_at(6), _at(9))
        client.get_hourly_radiation(_at(7), _at(9))

    assert request.call_count == 1


def test_a_window_starting_earlier_than_the_cache_covers_is_fetched_again():
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history()) as request:
        client.get_hourly_radiation(_at(12), _at(13))
        # The day before, which the cached series does not reach back to.
        client.get_hourly_radiation(_at(-5), _at(13))

    assert request.call_count == 2


def test_the_radiation_history_is_asked_for_on_its_own():
    """One field, so the past days it needs are not paid for the whole set."""
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_history()) as request:
        client.get_hourly_radiation(_at(6), _at(9))

    params = request.call_args[0][0]
    assert params["hourly"] == "shortwave_radiation"
    assert params["timeformat"] == "unixtime"
    assert params["timezone"] == "GMT"


# --- the hourly forecast ----------------------------------------------------


def _forecast_doc(hours=48, missing=None):
    start = DAY
    stamps = [int((start + timedelta(hours=h)).timestamp()) for h in range(hours)]
    doc = {
        "hourly": {
            "time": stamps,
            "temperature_2m": [20.0] * hours,
            "relative_humidity_2m": [50.0] * hours,
            "wind_speed_10m": [2.0] * hours,
            "shortwave_radiation": [300.0] * hours,
            "surface_pressure": [1010.0] * hours,
        }
    }
    if missing:
        doc["hourly"][missing][5] = None
    return doc


def test_the_forecast_carries_what_an_hourly_row_needs():
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_forecast_doc()):
        series = client.get_hourly_forecast(1)

    assert len(series) == 48
    first = series[0]
    assert first["temperature"] == 20.0
    assert first["humidity"] == 50.0
    # Open-Meteo's 10 m wind, brought to the 2 m the equation wants (audit 0.3):
    # taken as it came it raised every forecast day's wind by about a third.
    assert first["wind"] == pytest.approx(2.0 * WIND_10M_TO_2M)
    assert first["wind"] == pytest.approx(1.496, abs=0.001)
    assert first["solar_mj_h"] == pytest.approx(300.0 * 0.0036)
    assert first["pressure_hpa"] == 1010.0


def test_the_sun_of_a_forecast_hour_is_the_value_stamped_at_its_end():
    """The hour starting at a stamp takes the radiation stamped an hour later."""
    doc = _forecast_doc()
    doc["hourly"]["shortwave_radiation"] = [float(h) for h in range(48)]
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=doc):
        series = client.get_hourly_forecast(1)

    assert series[3]["solar_mj_h"] == pytest.approx(4.0 * 0.0036)
    # The last hour has no later stamp and keeps its own.
    assert series[-1]["solar_mj_h"] == pytest.approx(47.0 * 0.0036)


def test_no_days_asked_for_asks_nothing():
    client = _client()
    with patch.object(OpenMeteoClient, "_request") as request:
        assert client.get_hourly_forecast(0) == []
    request.assert_not_called()


def test_the_day_under_way_is_fetched_alongside_the_days_asked_for():
    """Its hours are skipped later, but the request has to reach past them."""
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_forecast_doc()) as req:
        client.get_hourly_forecast(2)

    assert req.call_args[0][0]["forecast_days"] == 3
    assert req.call_args[0][0]["past_days"] == 0


def test_a_missing_hour_of_a_field_the_equation_needs_is_no_forecast():
    """Better the daily equation than an hour priced on a guess."""
    client = _client()
    with patch.object(
        OpenMeteoClient,
        "_request",
        return_value=_forecast_doc(missing="temperature_2m"),
    ):
        assert client.get_hourly_forecast(1) is None


def test_a_missing_hour_of_sun_leaves_the_forecast_unpriced():
    """Like a missing temperature: no figure is not night (#1077)."""
    client = _client()
    with patch.object(
        OpenMeteoClient,
        "_request",
        return_value=_forecast_doc(missing="shortwave_radiation"),
    ):
        assert client.get_hourly_forecast(1) is None


def test_a_failed_forecast_request_is_none():
    client = _client()
    with patch.object(
        OpenMeteoClient, "_request", side_effect=requests.RequestException("down")
    ):
        assert client.get_hourly_forecast(1) is None


def test_days_that_are_not_a_number_are_none():
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_forecast_doc()):
        assert client.get_hourly_forecast("two") is None


def test_the_forecast_is_fetched_once_for_the_zones_that_share_it():
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_forecast_doc()) as req:
        client.get_hourly_forecast(2)
        client.get_hourly_forecast(2)
        # One day is covered by the two already fetched.
        client.get_hourly_forecast(1)

    assert req.call_count == 1


def test_more_days_than_the_cache_holds_are_fetched():
    client = _client()
    with patch.object(OpenMeteoClient, "_request", return_value=_forecast_doc()) as req:
        client.get_hourly_forecast(1)
        client.get_hourly_forecast(4)

    assert req.call_count == 2


# --- the reference evapotranspiration of today (#847) -----------------------
#
# A zone whose evapotranspiration is "provided" takes it from its sensor group,
# and the group offers the field as coming from the weather service. Open-Meteo
# publishes it, the forecast path parsed it, and the current-weather path -- the
# one that fills the readings buffer -- did not. So that method could not work
# at all with this service: the engine had nothing to pass through, returned
# nothing, and the zone was never calculated.


def _doc_with_today(value, day=None):
    """An API document whose daily block starts at today."""
    day = day or date.today()
    stamp = datetime.combine(day, time()).timestamp()
    return {
        "current": {
            "temperature_2m": 18.0,
            "relative_humidity_2m": 60,
            "dew_point_2m": 10.0,
            "surface_pressure": 1013.0,
            "wind_speed_10m": 3.0,
            "precipitation": 0.0,
        },
        "daily": {
            "time": [stamp],
            "et0_fao_evapotranspiration": [value],
        },
    }


def test_the_current_reading_carries_todays_reference_et():
    client = _client()
    client._get_doc = lambda: _doc_with_today(3.4)

    data = client.get_data()

    assert data[const.MAPPING_EVAPOTRANSPIRATION] == 3.4


def test_a_service_that_does_not_answer_with_it_is_not_a_failure():
    client = _client()
    client._get_doc = lambda: {**_doc_with_today(None), "daily": {}}

    data = client.get_data()

    assert const.MAPPING_EVAPOTRANSPIRATION not in data
    assert data[const.MAPPING_TEMPERATURE] == 18.0


def test_a_daily_block_that_starts_on_another_day_is_not_taken_for_today():
    """The request asks for no past days, so the block starts today; a response
    that changed that would give the wrong day rather than no day."""
    client = _client()
    client._get_doc = lambda: _doc_with_today(3.4, day=date.today() - timedelta(days=1))

    data = client.get_data()

    assert const.MAPPING_EVAPOTRANSPIRATION not in data


def _doc_as_the_api_sends_it(value, offset_hours, day):
    """The main request asks for no time format: the daily block comes dated in
    ISO, in the location's time zone, with that zone's offset alongside."""
    return {
        **_doc_with_today(value),
        "utc_offset_seconds": int(offset_hours * 3600),
        "daily": {"time": [day.isoformat()], "et0_fao_evapotranspiration": [value]},
    }


def _location_today(offset_hours):
    return (datetime.now(UTC) + timedelta(hours=offset_hours)).date()


def test_todays_reference_et_is_read_from_an_iso_dated_block():
    """What Open-Meteo actually returns. Read as a unix timestamp, the ISO date
    failed on every real response and the value was never taken (#847)."""
    client = _client()
    client._get_doc = lambda: _doc_as_the_api_sends_it(3.4, 2, _location_today(2))

    data = client.get_data()

    assert data[const.MAPPING_EVAPOTRANSPIRATION] == 3.4


@pytest.mark.parametrize("offset_hours", [-11, 13])
def test_today_is_the_locations_day_not_the_machines(offset_hours):
    """A container left on UTC is on another calendar day than a location at
    UTC-11 or UTC+13 for most of the day: the block is dated at the location."""
    client = _client()
    client._get_doc = lambda: _doc_as_the_api_sends_it(
        3.4, offset_hours, _location_today(offset_hours)
    )

    data = client.get_data()

    assert data[const.MAPPING_EVAPOTRANSPIRATION] == 3.4


def test_an_iso_block_that_starts_on_another_day_is_not_taken_for_today():
    client = _client()
    client._get_doc = lambda: _doc_as_the_api_sends_it(
        3.4, 2, _location_today(2) - timedelta(days=1)
    )

    data = client.get_data()

    assert const.MAPPING_EVAPOTRANSPIRATION not in data
