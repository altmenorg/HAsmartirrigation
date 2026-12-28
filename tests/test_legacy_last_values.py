"""An old list where a sensor group keeps its last values is repaired at start.

Installations that go back to 2024 can store ``data_last_entry`` as a list, and
every later version carried it along. Writing a reading into it by its field
name raised before the reading was saved, so the group never took another one
(#1099). An empty list only broke that write; one with readings in it also
broke every update of the group.
"""

import copy

import pytest
from homeassistant.core import HomeAssistant

from custom_components.smart_irrigation import const
from custom_components.smart_irrigation.store import (
    STORAGE_KEY,
    SmartIrrigationStorage,
    as_field_values,
)

from .test_update_paths import _stored


@pytest.mark.parametrize("value", [None, [], [{"Temperature": 20.0}], "[]"])
def test_anything_but_a_dict_holds_no_value(value):
    assert as_field_values(value) == {}


def test_a_dict_is_kept_as_it_is():
    values = {const.MAPPING_TEMPERATURE: 20.0}
    assert as_field_values(values) is values


@pytest.mark.parametrize("legacy", [[], [{"Temperature": 20.0}]])
async def test_a_stored_list_is_repaired_and_the_group_takes_updates(
    hass: HomeAssistant, hass_storage, legacy
):
    document = copy.deepcopy(_stored("storage_v2026_11_1.json"))
    for mapping in document["data"]["mappings"]:
        mapping[const.MAPPING_DATA_LAST_ENTRY] = copy.deepcopy(legacy)
        mapping[const.MAPPING_DATA_LAST_CALCULATION] = copy.deepcopy(legacy)
    hass_storage[STORAGE_KEY] = document
    store = SmartIrrigationStorage(hass)
    await store.async_load()

    assert store.mappings
    for mapping_id, mapping in store.mappings.items():
        assert mapping.data_last_entry == {}
        assert mapping.data_last_calculation == {}
        updated = await store.async_update_mapping(
            mapping_id,
            {const.MAPPING_DATA_LAST_ENTRY: {const.MAPPING_TEMPERATURE: 21.5}},
        )
        assert updated[const.MAPPING_DATA_LAST_ENTRY] == {
            const.MAPPING_TEMPERATURE: 21.5
        }
