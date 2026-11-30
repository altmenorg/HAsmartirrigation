"""A helper that averages live sensors is not a silent sensor (#1085).

A Min/Max or group helper writes a new state only when its result changes, so
while its sources keep reporting the same values its own report time stays put
and it looked silent after six hours: the repair notice came up and the field
was left out of the calculation. Its sources' reports now count for it.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from custom_components.smart_irrigation import const
from custom_components.smart_irrigation.liveness import (
    WeatherLivenessMixin,
    last_report,
)

NOW = datetime(2026, 11, 30, 7, 15, tzinfo=UTC)
HELPER = "sensor.outdoor_humidity_mean"
SOURCES = ["sensor.hum_north", "sensor.hum_south", "sensor.hum_east"]


def _state(hours_ago, attributes=None):
    stamp = NOW - timedelta(hours=hours_ago)
    return SimpleNamespace(
        last_reported=stamp, last_updated=stamp, attributes=attributes or {}
    )


def _hass(states, entry=None):
    hass = MagicMock()
    hass.states.get = lambda entity_id: states.get(entity_id)
    hass.config_entries.async_get_entry = lambda _id: entry
    return hass


def _registry(config_entry_id):
    registry = MagicMock()
    registry.async_get = lambda _id: SimpleNamespace(config_entry_id=config_entry_id)
    return patch(
        "custom_components.smart_irrigation.liveness.er.async_get",
        return_value=registry,
    )


def test_a_min_max_helper_counts_as_reporting_while_its_sources_do():
    states = {HELPER: _state(6.2)} | {s: _state(0.5) for s in SOURCES}
    entry = SimpleNamespace(domain="min_max", options={"entity_ids": SOURCES})
    with _registry("abc"):
        stamp = last_report(_hass(states, entry), HELPER, states[HELPER])
    assert stamp == NOW - timedelta(hours=0.5)


def test_a_group_sensor_finds_its_members_in_its_attributes():
    states = {HELPER: _state(8, {"entity_id": SOURCES})} | {
        s: _state(1) for s in SOURCES
    }
    with _registry(None):
        stamp = last_report(_hass(states), HELPER, states[HELPER])
    assert stamp == NOW - timedelta(hours=1)


def test_a_helper_whose_sources_are_silent_too_stays_silent():
    states = {HELPER: _state(9)} | {s: _state(7) for s in SOURCES}
    entry = SimpleNamespace(domain="min_max", options={"entity_ids": SOURCES})
    with _registry("abc"):
        stamp = last_report(_hass(states, entry), HELPER, states[HELPER])
    assert stamp == NOW - timedelta(hours=7)


def test_a_plain_sensor_keeps_its_own_report_time():
    states = {"sensor.hum": _state(7)}
    other = SimpleNamespace(domain="template", options={"entity_ids": SOURCES})
    with _registry("abc"):
        stamp = last_report(_hass(states, other), "sensor.hum", states["sensor.hum"])
    assert stamp == NOW - timedelta(hours=7)


def test_the_repair_notice_does_not_name_a_helper_whose_sources_report():
    states = {HELPER: _state(6.2)} | {s: _state(0.5) for s in SOURCES}
    entry = SimpleNamespace(domain="min_max", options={"entity_ids": SOURCES})

    class _C(WeatherLivenessMixin):
        pass

    coordinator = _C()
    coordinator.hass = _hass(states, entry)
    coordinator.use_weather_service = False
    coordinator.store = MagicMock()
    coordinator.store.get_config = MagicMock(return_value={})
    mapping = {
        const.MAPPING_ID: 1,
        const.MAPPING_NAME: "Garden",
        const.MAPPING_MAPPINGS: {
            const.MAPPING_HUMIDITY: {
                const.MAPPING_CONF_SOURCE: const.MAPPING_CONF_SOURCE_SENSOR,
                const.MAPPING_CONF_SENSOR: HELPER,
            }
        },
    }
    with _registry("abc"):
        assert coordinator._silent_fields_of(mapping, NOW) == []


def test_a_group_helper_finds_its_members_in_its_config_entry():
    states = {HELPER: _state(8)} | {s: _state(2) for s in SOURCES}
    entry = SimpleNamespace(domain="group", options={"entities": SOURCES})
    with _registry("abc"):
        stamp = last_report(_hass(states, entry), HELPER, states[HELPER])
    assert stamp == NOW - timedelta(hours=2)
