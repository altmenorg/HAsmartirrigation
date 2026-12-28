"""Storage and management for Smart Irrigation configuration, zones, modules, and mappings."""

import datetime
import json
import logging
from collections import OrderedDict
from collections.abc import MutableMapping
from typing import cast

import attr
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.loader import bind_hass
from homeassistant.util.unit_system import METRIC_SYSTEM

from .const import (
    ATTR_NEW_BUCKET_VALUE,
    ATTR_NEW_MULTIPLIER_VALUE,
    CONF_ACTIVE_CYCLE,
    CONF_ACTIVE_PROGRAM_RUN,
    CONF_ACTIVE_START_TRIGGER,
    CONF_ACTIVE_VALVE_RUNS,
    CONF_AUTO_CALC_ENABLED,
    CONF_AUTO_CLEAR_ENABLED,
    CONF_AUTO_UPDATE_DELAY,
    CONF_AUTO_UPDATE_ENABLED,
    CONF_AUTO_UPDATE_INTERVAL,
    CONF_AUTO_UPDATE_SCHEDULE,
    CONF_CALC_LOG_ENABLED,
    CONF_CALC_TIME,
    CONF_CLEAR_TIME,
    CONF_CONTINUOUS_UPDATES,
    CONF_DAYS_BETWEEN_IRRIGATION,
    CONF_DAYS_SINCE_LAST_IRRIGATION,
    CONF_DEFAULT_ACTIVE_START_TRIGGER,
    CONF_DEFAULT_AUTO_CALC_ENABLED,
    CONF_DEFAULT_AUTO_CLEAR_ENABLED,
    CONF_DEFAULT_AUTO_UPDATE_DELAY,
    CONF_DEFAULT_AUTO_UPDATE_ENABLED,
    CONF_DEFAULT_AUTO_UPDATE_INTERVAL,
    CONF_DEFAULT_AUTO_UPDATE_SCHEDULE,
    CONF_DEFAULT_CALC_LOG_ENABLED,
    CONF_DEFAULT_CALC_TIME,
    CONF_DEFAULT_CLEAR_TIME,
    CONF_DEFAULT_CONTINUOUS_UPDATES,
    CONF_DEFAULT_DAYS_BETWEEN_IRRIGATION,
    CONF_DEFAULT_DAYS_SINCE_LAST_IRRIGATION,
    CONF_DEFAULT_DIRECT_VALVE_CONTROL_ENABLED,
    CONF_DEFAULT_DRAINAGE_RATE,
    CONF_DEFAULT_EFFECTIVE_RAIN,
    CONF_DEFAULT_FORECAST_RAIN_CREDIT,
    CONF_DEFAULT_FULL_CONTROLLER,
    CONF_DEFAULT_GREENHOUSE,
    CONF_DEFAULT_HOURLY_CALCULATION,
    CONF_DEFAULT_INSTALL_BLUEPRINTS,
    CONF_DEFAULT_IRRIGATION_ENABLED,
    CONF_DEFAULT_IRRIGATION_START_TRIGGERS,
    CONF_DEFAULT_IRRIGATION_THRESHOLD,
    CONF_DEFAULT_LEAK_ALERT_LITRES,
    CONF_DEFAULT_MAXIMUM_BUCKET,
    CONF_DEFAULT_MAXIMUM_DURATION,
    CONF_DEFAULT_OBSERVED_WATERING_ENABLED,
    CONF_DEFAULT_PAUSE_BETWEEN_ZONES,
    CONF_DEFAULT_PRECIPITATION_THRESHOLD_MM,
    CONF_DEFAULT_PROGRAMS,
    CONF_DEFAULT_RAIN_HISTORY_ENABLED,
    CONF_DEFAULT_RECALCULATE_BEFORE_START,
    CONF_DEFAULT_RECURRING_SCHEDULES,
    CONF_DEFAULT_SEASONAL_ADJUSTMENTS,
    CONF_DEFAULT_SENSOR_DEBOUNCE,
    CONF_DEFAULT_SET_ASIDE_AFTER,
    CONF_DEFAULT_SKIP_IRRIGATION_ON_PRECIPITATION,
    CONF_DEFAULT_SKIP_ON_FREEZE,
    CONF_DEFAULT_SKIP_ON_RAIN_SENSOR,
    CONF_DEFAULT_SKIP_ON_WIND,
    CONF_DEFAULT_SOAK_MINUTES,
    CONF_DEFAULT_SOIL_MOISTURE_THRESHOLD,
    CONF_DEFAULT_SUPPLIES,
    CONF_DEFAULT_USE_WEATHER_SERVICE,
    CONF_DEFAULT_WATERING_ENABLED,
    CONF_DEFAULT_WATERING_PASSES,
    CONF_DEFAULT_WEATHER_SERVICE,
    CONF_DEFAULT_ZONE_INPUT_METHOD,
    CONF_DEFAULT_ZONE_SEQUENCING,
    CONF_DIRECT_VALVE_BEFORE_FULL_CONTROLLER,
    CONF_DIRECT_VALVE_CONTROL_ENABLED,
    CONF_EFFECTIVE_RAIN,
    CONF_FORECAST_RAIN_CREDIT,
    CONF_FREEZE_SENSOR,
    CONF_FREEZE_THRESHOLD,
    CONF_FULL_CONTROLLER,
    CONF_HOURLY_CALCULATION,
    CONF_IMPERIAL,
    CONF_INSTALL_BLUEPRINTS,
    CONF_INSTALLED_BLUEPRINTS,
    CONF_IRRIGATION_ENABLED,
    CONF_IRRIGATION_START_TRIGGERS,
    CONF_IU_IMPORT,
    CONF_LAST_ZONE_ID,
    CONF_LEAK_ALERT_LITRES,
    CONF_MAIN_PROGRAM_CONVERTED,
    CONF_MANUAL_COORDINATES_ENABLED,
    CONF_MANUAL_ELEVATION,
    CONF_MANUAL_LATITUDE,
    CONF_MANUAL_LONGITUDE,
    CONF_METRIC,
    CONF_OBSERVED_WATERING_ENABLED,
    CONF_ONE_CHOICE_MIGRATED,
    CONF_PAUSE_BETWEEN_ZONES,
    CONF_PAUSE_UNTIL,
    CONF_PAUSED_OWED,
    CONF_PENDING_CHAINED_STARTS,
    CONF_POSTPONE_UNTIL,
    CONF_PRECIPITATION_THRESHOLD_MM,
    CONF_PROGRAM_ADJUSTMENTS,
    CONF_PROGRAM_LAST_RUNS,
    CONF_PROGRAM_LAST_STARTED,
    CONF_PROGRAMS,
    CONF_QUEUED_MANUAL_RUNS,
    CONF_RAIN_HISTORY_ENABLED,
    CONF_RAIN_SENSOR,
    CONF_RECALCULATE_BEFORE_START,
    CONF_RECURRING_SCHEDULES,
    CONF_SEASONAL_ADJUSTMENTS,
    CONF_SENSOR_DEBOUNCE,
    CONF_SET_ASIDE_AFTER,
    CONF_SKIP_IRRIGATION_ON_PRECIPITATION,
    CONF_SKIP_ON_FREEZE,
    CONF_SKIP_ON_RAIN_SENSOR,
    CONF_SKIP_ON_WIND,
    CONF_SOAK_MINUTES,
    CONF_SUPPLIES,
    CONF_SUSPENSIONS,
    CONF_UI_MODE,
    CONF_UI_MODE_ADVANCED,
    CONF_UI_MODE_STANDARD,
    CONF_UNITS,
    CONF_USE_WEATHER_SERVICE,
    CONF_WATERING_ENABLED,
    CONF_WATERING_PASSES,
    CONF_WEATHER_SERVICE,
    CONF_WEATHER_SERVICE_OWM,
    CONF_WEATHER_SERVICES_WITHOUT_RAIN,
    CONF_WIND_SENSOR,
    CONF_WIND_THRESHOLD,
    CONF_ZONE_ENGINES_SPLIT,
    CONF_ZONE_FAILURES,
    CONF_ZONE_SEQUENCING,
    DOMAIN,
    HISTORY_DURATION,
    HISTORY_PROGRAM_ID,
    HISTORY_START,
    HISTORY_WATER_USED,
    HISTORY_ZONE_ID,
    HISTORY_ZONE_NAME,
    IRRIGATION_HISTORY,
    IRRIGATION_HISTORY_MAX_ENTRIES,
    IRRIGATION_HISTORY_RETENTION_DAYS,
    MAPPING_CONF_SENSOR,
    MAPPING_CONF_SOURCE,
    MAPPING_CONF_SOURCE_NONE,
    MAPPING_CONF_SOURCE_SENSOR,
    MAPPING_CONF_SOURCE_WEATHER_SERVICE,
    MAPPING_CONF_UNIT,
    MAPPING_CURRENT_PRECIPITATION,
    MAPPING_DATA,
    MAPPING_DATA_LAST_CALCULATION,
    MAPPING_DATA_LAST_ENTRY,
    MAPPING_DATA_LAST_SERVICE_FETCH,
    MAPPING_DATA_LAST_UPDATED,
    MAPPING_DEWPOINT,
    MAPPING_EVAPOTRANSPIRATION,
    MAPPING_GREENHOUSE,
    MAPPING_HUMIDITY,
    MAPPING_ID,
    MAPPING_MAPPINGS,
    MAPPING_MAX_TEMP,
    MAPPING_MIN_TEMP,
    MAPPING_MODULE,
    MAPPING_NAME,
    MAPPING_PRECIPITATION,
    MAPPING_PRESSURE,
    MAPPING_SOLRAD,
    MAPPING_TEMPERATURE,
    MAPPING_WINDSPEED,
    MODULE_CONFIG,
    MODULE_DESCRIPTION,
    MODULE_DIR,
    MODULE_ID,
    MODULE_NAME,
    MODULE_SCHEMA,
    START_EVENT_FIRED_ON,
    START_EVENT_FIRED_TODAY,
    TRIGGER_CONF_ACCOUNT_FOR_DURATION,
    TRIGGER_CONF_ENABLED,
    TRIGGER_CONF_NAME,
    TRIGGER_CONF_OFFSET_MINUTES,
    TRIGGER_CONF_TYPE,
    TRIGGER_TYPE_SUNRISE,
    ZONE_ALLOWED_DEPLETION,
    ZONE_AVAILABLE_WATER,
    ZONE_BUCKET,
    ZONE_CALCULATION_PROBLEM,
    ZONE_CONFIRM_TIMEOUT,
    ZONE_CROP_FACTOR_BY_MONTH,
    ZONE_CURRENT_DRAINAGE,
    ZONE_DAYS_BETWEEN_IRRIGATION,
    ZONE_DAYS_SINCE_IRRIGATION,
    ZONE_DELTA,
    ZONE_DISTRIBUTION_EFFICIENCY,
    ZONE_DRAINAGE_RATE,
    ZONE_DURATION,
    ZONE_ET_DEFICIENCY,
    ZONE_ETO,
    ZONE_EXPLANATION,
    ZONE_EXTRA_ENTITIES,
    ZONE_FLOW_SENSOR,
    ZONE_ID,
    ZONE_INPUT_METHOD,
    ZONE_IRRIGATION_THRESHOLD,
    ZONE_LAST_CALCULATED,
    ZONE_LAST_CONSUMED_AT,
    ZONE_LAST_IRRIGATION,
    ZONE_LAST_RUN_VOLUME,
    ZONE_LAST_UPDATED,
    ZONE_LEAD_TIME,
    ZONE_LINKED_ENTITY,
    ZONE_MAPPING,
    ZONE_MAXIMUM_BUCKET,
    ZONE_MAXIMUM_DURATION,
    ZONE_MEASURED_THROUGHPUT,
    ZONE_MEASURED_THROUGHPUT_SAMPLES,
    ZONE_MODULE,
    ZONE_MULTIPLIER,
    ZONE_NAME,
    ZONE_NUMBER_OF_DATA_POINTS,
    ZONE_OBSERVED_IGNORE_SECONDS,
    ZONE_OPEN_RESENDS,
    ZONE_PLANT_TYPE,
    ZONE_PRECIPITATION_RATE,
    ZONE_PRECIPITATION_SUPERSEDED,
    ZONE_SAFETY_OFF_ENTITY,
    ZONE_SAFETY_OFF_MODE,
    ZONE_SAFETY_OFF_REQUIRED,
    ZONE_SAFETY_OFF_STATE_KEY,
    ZONE_SAFETY_OFF_TOPIC,
    ZONE_SIZE,
    ZONE_SOIL_MOISTURE_SENSOR,
    ZONE_SOIL_MOISTURE_THRESHOLD,
    ZONE_SOIL_TYPE,
    ZONE_STATE,
    ZONE_STATE_AUTOMATIC,
    ZONE_SUPPLY_ID,
    ZONE_THROUGHPUT,
    ZONE_WATER_USED,
)
from .helpers import loadModules
from .localize import localize
from .units import (
    CONF_STORED_UNITS,
    STORED_UNITS_METRIC,
    ZONE_UNIT_FIELDS,
    zone_from_display,
)

_LOGGER = logging.getLogger(__name__)

DATA_REGISTRY = f"{DOMAIN}_storage"
STORAGE_KEY = f"{DOMAIN}.storage"
STORAGE_VERSION = 5
# How long a change waits before the store is written, in seconds, so that a
# burst of readings (continuous updates) is one write instead of one per
# reading, each a full copy of every buffer. Home Assistant writes what is
# pending when it stops. What must survive a power cut is written at once
# instead: the valves that are open, and a zone's bucket (see _save_now).
SAVE_DELAY = 10


def _parse_history_start(value) -> datetime.datetime | None:
    """Parse an irrigation-history start stamp into an aware UTC datetime.

    Returns None when the value is missing or not a readable timestamp, so
    callers can decide what to do with a record they cannot date.
    """
    if isinstance(value, datetime.datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.datetime.fromisoformat(value)
        except ValueError:
            _LOGGER.warning("Unparseable irrigation history start: %s", value)
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=datetime.UTC)
    return parsed.astimezone(datetime.UTC)


@attr.s(slots=True, frozen=True)
class ZoneEntry:
    """Zone storage Entry."""

    id = attr.ib(type=int, default=None)
    name = attr.ib(type=str, default=None)
    size = attr.ib(type=float, default=0.0)
    throughput = attr.ib(type=float, default=0.0)
    state = attr.ib(type=str, default="automatic")
    bucket = attr.ib(type=float, default=0)
    delta = attr.ib(type=float, default=0)
    # This zone's daily need and the reference ET behind it, from the last
    # calculation (see ZONE_ET_DEFICIENCY and ZONE_ETO).
    et_deficiency = attr.ib(type=float, default=0)
    eto = attr.ib(type=float, default=0)
    duration = attr.ib(type=float, default=0)
    module = attr.ib(type=str, default=None)
    multiplier = attr.ib(type=float, default=1)
    explanation = attr.ib(type=str, default=None)
    mapping = attr.ib(type=str, default=None)
    # The soil and the planting these zones were described by, when they were
    # (see presets.py). The numbers they stand for are what is calculated with.
    soil_type = attr.ib(type=str, default=None)
    plant_type = attr.ib(type=str, default=None)
    lead_time = attr.ib(type=float, default=None)
    maximum_duration = attr.ib(type=float, default=CONF_DEFAULT_MAXIMUM_DURATION)
    maximum_bucket = attr.ib(type=float, default=CONF_DEFAULT_MAXIMUM_BUCKET)
    last_calculated = attr.ib(type=datetime, default=None)
    last_updated = attr.ib(type=datetime, default=None)
    number_of_data_points = attr.ib(type=int, default=0)
    drainage_rate = attr.ib(type=float, default=CONF_DEFAULT_DRAINAGE_RATE)
    current_drainage = attr.ib(type=float, default=0)
    # Timestamp of the last credited irrigation run + cumulative water (litres).
    last_irrigation = attr.ib(type=datetime, default=None)
    water_used = attr.ib(type=float, default=0.0)
    # What the last credited run delivered (litres), None before the first.
    last_run_volume = attr.ib(type=float, default=None)
    # Optional valve/switch entity watched to credit the bucket (closed-loop).
    linked_entity = attr.ib(type=str, default=None)
    # Optional MQTT dead-man for direct valve control: a set-topic the runner
    # publishes an on_time "on with timed off" to, so the valve shuts itself
    # off if Home Assistant dies mid-run. Empty = disabled (see const).
    safety_off_topic = attr.ib(type=str, default=None)
    safety_off_state_key = attr.ib(type=str, default=None)
    safety_off_mode = attr.ib(type=str, default=None)
    # The valve's own duration, set before each open (see const).
    safety_off_entity = attr.ib(type=str, default=None)
    safety_off_required = attr.ib(type=bool, default=None)
    # How long the valves are given to confirm, and how often the open is sent
    # again meanwhile (see ZONE_CONFIRM_TIMEOUT). None keeps the defaults.
    confirm_timeout = attr.ib(type=float, default=None)
    open_resends = attr.ib(type=int, default=None)
    # The supply (pump or main valve) that feeds this zone, by id (full controller).
    supply_id = attr.ib(type=str, default=None)
    # Other valves that open and close with the linked one (full controller).
    extra_entities = attr.ib(type=list, default=None)
    # How much of a deficit to let build up before watering, in the user's depth
    # unit. 0 keeps watering as soon as anything is missing (#815).
    irrigation_threshold = attr.ib(
        type=float, default=CONF_DEFAULT_IRRIGATION_THRESHOLD
    )
    # Days between irrigation for this zone alone, replacing the general setting
    # (#875). None follows it; 0 means no restriction for this zone.
    days_between_irrigation = attr.ib(type=int, default=None)
    # What the soil can hold for the plants (mm), the share they may use up
    # before suffering (%), and the share of the emitters' water that reaches
    # them (%). All optional; None leaves the calculation as it was.
    # The crop factor of each month, January first; None entries (or the whole
    # field) use the zone's crop factor.
    crop_factor_by_month = attr.ib(type=list, default=None)
    available_water = attr.ib(type=float, default=None)
    allowed_depletion = attr.ib(type=float, default=None)
    distribution_efficiency = attr.ib(type=float, default=None)
    # Days since this zone was last watered, kept by the scheduler. None until a
    # run has been seen, which never holds the zone back.
    days_since_irrigation = attr.ib(type=int, default=None)
    # Rain already accounted for by an asserted bucket value. Setting the bucket
    # says the soil is in a known state, which supersedes the rain collected
    # since the last calculation; without this it lands in the bucket again at
    # the next one (#811).
    precipitation_superseded = attr.ib(type=float, default=0.0)
    # Optional cumulative volume meter; credits the bucket by measured volume.
    flow_sensor = attr.ib(type=str, default=None)
    # Observed runs this short or shorter are not credited (see const).
    observed_ignore_seconds = attr.ib(type=float, default=None)
    # Optional soil moisture sensor (%): the zone sits out a run while the
    # reading is at or above the threshold.
    soil_moisture_sensor = attr.ib(type=str, default=None)
    soil_moisture_threshold = attr.ib(
        type=float, default=CONF_DEFAULT_SOIL_MOISTURE_THRESHOLD
    )
    # How far this zone has read its sensor group's shared buffer (see const).
    # None means it has never consumed one, and its first calculation takes
    # everything there, which is what clearing the buffer used to leave behind.
    last_consumed_at = attr.ib(type=datetime, default=None)
    # Why the last calculation failed, until one succeeds (calc_problem.py).
    calculation_problem = attr.ib(type=dict, default=None)
    # What the flow meter says the zone actually delivers, smoothed over runs,
    # with the number of runs behind it. Advisory only (see const).
    measured_throughput = attr.ib(type=float, default=None)
    measured_throughput_samples = attr.ib(type=int, default=0)
    # How the precipitation rate is determined: from throughput+size, or entered directly.
    input_method = attr.ib(type=str, default=CONF_DEFAULT_ZONE_INPUT_METHOD)
    # Directly entered precipitation rate (mm/h or in/h), used when input_method is "direct".
    precipitation_rate = attr.ib(type=float, default=None)


@attr.s(slots=True, frozen=True)
class ModuleEntry:
    """Module storage Entry."""

    id = attr.ib(type=int, default=None)
    name = attr.ib(type=str, default=None)
    description = attr.ib(type=str, default=None)
    config = attr.ib(type=str, default=None)
    schema = attr.ib(type=str, default=None)


def default_mapping_entry(
    mapping_key: str, use_weather_service: bool, weather_service: str | None = None
) -> dict:
    """Return the default source configuration for a single sensor group field.

    Evapotranspiration and solar radiation are never delivered by the configured
    weather service directly. Neither is the precipitation depth: a weather
    service supplies a rate, which reaches the water balance through Current
    Precipitation (#764), and the depth is for a rain gauge of one's own. Those
    three default to "none" when a weather service is in use and to a sensor
    otherwise. Every other field defaults to the weather service when there is
    one, except the rain rate of a service that reports no rain that fell (a
    weather entity): taken from it, no rain would ever be recorded, so it
    starts on "none" until a sensor is chosen.
    """
    rain_from_nowhere = (
        mapping_key == MAPPING_CURRENT_PRECIPITATION
        and weather_service in CONF_WEATHER_SERVICES_WITHOUT_RAIN
    )
    if rain_from_nowhere or mapping_key in (
        MAPPING_EVAPOTRANSPIRATION,
        MAPPING_SOLRAD,
        MAPPING_PRECIPITATION,
    ):
        source = (
            MAPPING_CONF_SOURCE_NONE
            if use_weather_service
            else MAPPING_CONF_SOURCE_SENSOR
        )
    elif use_weather_service:
        source = MAPPING_CONF_SOURCE_WEATHER_SERVICE
    else:
        source = MAPPING_CONF_SOURCE_SENSOR
    return {
        MAPPING_CONF_SOURCE: source,
        MAPPING_CONF_SENSOR: "",
        MAPPING_CONF_UNIT: "",
    }


def adopt_module_from_zones(mappings: dict, zones: dict) -> dict:
    """Record each sensor group's engine on the group itself.

    The engine used to live only on the zone, alongside a separate reference to
    the sensor group. The two were independent, so a group could be shared by a
    PyETO zone and a Passthrough one and there was no answer to "which sources
    does this group need" - which is why the editor showed every field whatever
    the engine consumed.

    Moving it onto the group makes that question answerable. This migration
    only records what is already true: a group whose zones all use the same
    engine adopts it, and nothing else changes.

    A group whose zones disagree is left undecided on purpose. Picking one for
    them would silently change how the other zone's water balance is computed,
    and splitting the group would rearrange a list the user built. Those zones
    keep resolving through their own module, and the disagreement surfaces in
    the editor instead of being resolved behind their back.
    """

    def uses(zone, mapping_id) -> bool:
        # A zone's group reference may be stored as a string.
        try:
            return zone.mapping is not None and int(zone.mapping) == int(mapping_id)
        except (TypeError, ValueError):
            return False

    for mapping_id, mapping in mappings.items():
        if mapping.module is not None:
            continue
        engines = {
            zone.module
            for zone in zones.values()
            if zone.module is not None and uses(zone, mapping_id)
        }
        if len(engines) == 1:
            mappings[mapping_id] = attr.evolve(mapping, module=engines.pop())
        elif len(engines) > 1:
            _LOGGER.info(
                "Sensor group %s is used by zones with different calculation "
                "modules %s, so it has no module of its own; those zones keep "
                "using theirs",
                mapping_id,
                sorted(engines),
            )
    return mappings


def static_delta_dries(name, config):
    """A fixed-amount engine's delta, as the drying it was typed for.

    The Static engine adds its delta to the bucket, so a zone dries by a
    negative one. The zone card and the setup assistant asked for the
    evaporation per day and stored it as typed: 4 mm of evaporation added 4 mm
    of water every day, and the zone was never watered, with nothing to say so.
    A positive delta never means anything else, so it is turned around.
    """
    if name != "Static" or not isinstance(config, dict):
        return config
    try:
        delta = float(config.get("delta"))
    except (TypeError, ValueError):
        return config
    if delta <= 0:
        return config
    _LOGGER.warning(
        "A fixed-amount engine added %s mm of water a day instead of removing "
        "it; it now dries the zone by that amount",
        delta,
    )
    return {**config, "delta": -delta}


def move_service_precipitation_to_the_rate(the_map: dict) -> dict:
    """Move a weather-service precipitation mapping onto the rate field.

    A weather service does not supply a precipitation depth worth using. It
    supplies the rain of the last hour, a rate, which reaches the water balance
    through ``Current Precipitation`` and is integrated over the calculation
    interval (#764). Its daily figure is a forecast for the part of the day that
    has not happened yet.

    A group that asked the service for its rain has to keep getting it, from the
    field that now carries it, or it would silently lose precipitation
    altogether. Groups older than the rate field carry an empty slot for it,
    backfilled by the loader with no source at all, which is exactly that case.

    The depth slot is then pointed at "none", because the panel no longer offers
    the weather service there and a source that does nothing is how a sensor
    group comes to look configured while it is not (#809). A rate sensor
    somebody configured is left alone, and so is a depth coming from a rain
    gauge, which still takes precedence over the service.
    """
    if not isinstance(the_map, dict):
        return the_map
    depth = the_map.get(MAPPING_PRECIPITATION)
    if (
        not isinstance(depth, dict)
        or depth.get(MAPPING_CONF_SOURCE) != MAPPING_CONF_SOURCE_WEATHER_SERVICE
    ):
        return the_map

    rate = the_map.get(MAPPING_CURRENT_PRECIPITATION)
    rate_is_unset = not isinstance(rate, dict) or rate.get(MAPPING_CONF_SOURCE) in (
        None,
        "",
        MAPPING_CONF_SOURCE_NONE,
    )
    if rate_is_unset:
        the_map[MAPPING_CURRENT_PRECIPITATION] = {
            MAPPING_CONF_SOURCE: MAPPING_CONF_SOURCE_WEATHER_SERVICE,
            MAPPING_CONF_SENSOR: "",
            MAPPING_CONF_UNIT: "",
        }
    the_map[MAPPING_PRECIPITATION] = {
        **depth,
        MAPPING_CONF_SOURCE: MAPPING_CONF_SOURCE_NONE,
    }
    return the_map


def normalize_mapping_conf(
    the_map: dict, use_weather_service: bool, weather_service: str | None = None
) -> dict:
    """Replace sourceless sensor group fields by their default configuration.

    Sensor groups created from the panel used to store a plain empty string for
    every field. The panel renders the source dropdown with "weather service" as
    its first option, so such a group looks fully configured while the backend
    sees no source at all and never fetches anything for it. Turn those entries
    into the configuration the panel was showing all along.
    """
    if not isinstance(the_map, dict):
        return the_map
    for mapping_key, value in the_map.items():
        if not isinstance(value, dict):
            the_map[mapping_key] = default_mapping_entry(
                mapping_key, use_weather_service, weather_service
            )
    return the_map


def as_reading_list(value):
    """Return a sensor group's buffer as the list every reader expects.

    The buffer defaulted to the string ``"[]"`` until v2026.9.2, and the API
    accepts whatever a caller sends, so it can arrive as a string. ``"[]"`` is
    truthy, so a reader that only checked truthiness took it for a buffer with
    readings in it and then appended to a string (#846). Anything that is not a
    list of readings is an empty buffer, with a JSON string decoded rather than
    discarded so a hand-posted buffer is not silently lost.
    """
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            return []
        if isinstance(decoded, list):
            return decoded
    return []


def as_field_values(value):
    """Return a sensor group's last values as the dict every reader expects.

    Old installations stored a list here, and it was carried from one version
    to the next. Writing a reading by its field name into it raised before the
    reading was saved, so the group never took another one (#1099). A list
    names no field: there is nothing in it to keep.
    """
    return value if isinstance(value, dict) else {}


@attr.s(slots=True, frozen=True)
class MappingEntry:
    """Mapping storage Entry."""

    id = attr.ib(type=int, default=None)
    name = attr.ib(type=str, default=None)
    mappings = attr.ib(type=str, default=None)
    # The buffer of readings, a list. It used to default to the string "[]",
    # which every reader then had to recognise as "empty" (#846).
    data = attr.ib(type=list, factory=list)
    data_last_updated = attr.ib(type=datetime, default=None)
    # When the weather service last answered for this group (liveness).
    data_last_service_fetch = attr.ib(type=datetime, default=None)
    data_last_entry = attr.ib(type=str, default={})
    data_last_calculation = attr.ib(type=str, default={})
    # An enclosed environment: no rain reaches these zones and the weather
    # service has nothing useful to say about what does (#815 follow-up).
    greenhouse = attr.ib(type=bool, default=CONF_DEFAULT_GREENHOUSE)
    # The engine that turns this group's sources into evapotranspiration. None
    # means "not decided here", and the zones fall back to their own module.
    module = attr.ib(type=int, default=None)


def mapping_as_dict(entry) -> dict:
    """A sensor group as a dict, its readings in a list of their own.

    ``attr.asdict`` copies every reading of the buffer, field by field. A group
    fed every minute keeps tens of thousands of them, and the group was copied
    so on every reading, every save and every estimate: seconds of Home
    Assistant's event loop each time (#1064). The list is a new one, so adding
    to it or replacing it does not touch the store; the readings in it are the
    store's own, which nothing changes once recorded.
    """
    result = attr.asdict(entry, filter=lambda field, _value: field.name != "data")
    data = entry.data
    result["data"] = list(data) if isinstance(data, list) else data
    return result


@attr.s(slots=True, frozen=True)
class IrrigationHistoryEntry:
    """One completed irrigation run, as shown on the panel's History tab.

    ``start`` is an ISO 8601 UTC timestamp (the moment the water started
    flowing, not the moment the run was credited), ``duration`` is in seconds
    and ``water_used`` in litres.
    """

    start = attr.ib(type=str, default=None)
    zone_id = attr.ib(type=int, default=None)
    zone_name = attr.ib(type=str, default=None)
    duration = attr.ib(type=float, default=0.0)
    water_used = attr.ib(type=float, default=0.0)
    program_id: str | None = attr.ib(default=None)


@attr.s(slots=True, frozen=True)
class Config:
    """(General) Config storage Entry."""

    calctime = attr.ib(type=str, default=CONF_DEFAULT_CALC_TIME)
    units = attr.ib(type=str, default=None)
    use_weather_service = attr.ib(type=bool, default=CONF_DEFAULT_USE_WEATHER_SERVICE)
    weather_service = attr.ib(type=str, default=CONF_DEFAULT_WEATHER_SERVICE)
    autocalcenabled = attr.ib(type=bool, default=CONF_AUTO_CALC_ENABLED)
    autoupdateenabled = attr.ib(type=bool, default=CONF_AUTO_UPDATE_ENABLED)
    autoupdateschedule = attr.ib(type=str, default=CONF_DEFAULT_AUTO_UPDATE_SCHEDULE)
    autoupdatedelay = attr.ib(type=str, default=CONF_DEFAULT_AUTO_UPDATE_DELAY)
    autoupdateinterval = attr.ib(type=str, default=CONF_DEFAULT_AUTO_UPDATE_INTERVAL)
    autoclearenabled = attr.ib(type=bool, default=CONF_DEFAULT_AUTO_CLEAR_ENABLED)
    cleardatatime = attr.ib(type=str, default=CONF_DEFAULT_CLEAR_TIME)
    starteventfiredtoday = attr.ib(type=bool, default=False)
    starteventfiredon = attr.ib(type=str, default=None)
    continuousupdates = attr.ib(
        type=bool, default=CONF_DEFAULT_CONTINUOUS_UPDATES
    )  # continuous updates are disabled by default for now
    # Reference ET summed hour by hour (FAO-56 Eq. 53) instead of the daily
    # equation on the window's means. Off by default while in beta.
    hourly_calculation = attr.ib(type=bool, default=CONF_DEFAULT_HOURLY_CALCULATION)
    forecast_rain_credit = attr.ib(type=bool, default=CONF_DEFAULT_FORECAST_RAIN_CREDIT)
    effective_rain = attr.ib(type=bool, default=CONF_DEFAULT_EFFECTIVE_RAIN)
    recalculate_before_start = attr.ib(
        type=bool, default=CONF_DEFAULT_RECALCULATE_BEFORE_START
    )
    # "standard" or "advanced"; None until the first load decides (see
    # _async_choose_ui_mode).
    ui_mode = attr.ib(type=str, default=None)
    # True once every zone has its own engine instance (see
    # _async_split_engines_per_zone).
    zone_engines_split = attr.ib(type=bool, default=False)
    # Watering is postponed until this moment (ISO 8601), or None.
    postpone_until = attr.ib(type=str, default=None)
    # "metric" once the zones' values are stored in metric (see units.py);
    # None on an install that has not been through that migration yet.
    stored_units = attr.ib(type=str, default=None)
    sensor_debounce = attr.ib(type=int, default=CONF_DEFAULT_SENSOR_DEBOUNCE)
    # Opt-in calculation audit log (#12): append every calculation's inputs,
    # intermediates and outputs to a JSON Lines file so days can be diffed.
    calc_log_enabled = attr.ib(type=bool, default=CONF_DEFAULT_CALC_LOG_ENABLED)
    # Whether the bundled blueprints are copied at all, and the ones that were
    # (blueprint_install.py): a blueprint somebody deleted is not laid down
    # again. None until the first run that records them.
    install_blueprints = attr.ib(type=bool, default=CONF_DEFAULT_INSTALL_BLUEPRINTS)
    installed_blueprints = attr.ib(type=list, default=None)
    irrigation_start_triggers = attr.ib(
        type=list, default=CONF_DEFAULT_IRRIGATION_START_TRIGGERS
    )
    # Which configured trigger actually starts irrigation ("default" = sunrise
    # minus the total watering duration).
    active_start_trigger = attr.ib(type=str, default=CONF_DEFAULT_ACTIVE_START_TRIGGER)
    skip_irrigation_on_precipitation = attr.ib(
        type=bool, default=CONF_DEFAULT_SKIP_IRRIGATION_ON_PRECIPITATION
    )
    precipitation_threshold_mm = attr.ib(
        type=float, default=CONF_DEFAULT_PRECIPITATION_THRESHOLD_MM
    )
    # Conditions read at the start of a run. A threshold of None means the
    # default for the unit system in use (see skip_conditions).
    skip_on_freeze = attr.ib(type=bool, default=CONF_DEFAULT_SKIP_ON_FREEZE)
    freeze_threshold = attr.ib(type=float, default=None)
    freeze_sensor = attr.ib(type=str, default=None)
    skip_on_wind = attr.ib(type=bool, default=CONF_DEFAULT_SKIP_ON_WIND)
    wind_threshold = attr.ib(type=float, default=None)
    wind_sensor = attr.ib(type=str, default=None)
    skip_on_rain_sensor = attr.ib(type=bool, default=CONF_DEFAULT_SKIP_ON_RAIN_SENSOR)
    rain_sensor = attr.ib(type=str, default=None)
    rain_history_enabled = attr.ib(type=bool, default=CONF_DEFAULT_RAIN_HISTORY_ENABLED)
    days_between_irrigation = attr.ib(
        type=int, default=CONF_DEFAULT_DAYS_BETWEEN_IRRIGATION
    )
    days_since_last_irrigation = attr.ib(
        type=int, default=CONF_DEFAULT_DAYS_SINCE_LAST_IRRIGATION
    )
    precipitation_skips_in_a_row = attr.ib(type=int, default=0)
    seasonal_adjustments = attr.ib(type=list, default=CONF_DEFAULT_SEASONAL_ADJUSTMENTS)
    recurring_schedules = attr.ib(type=list, default=CONF_DEFAULT_RECURRING_SCHEDULES)
    # Manual coordinates (used for weather data instead of HA's location).
    # Without these fields attr.evolve() would reject the keys the frontend
    # saves, so the websocket config update would error.
    manual_coordinates_enabled = attr.ib(type=bool, default=False)
    manual_latitude = attr.ib(type=float, default=None)
    manual_longitude = attr.ib(type=float, default=None)
    manual_elevation = attr.ib(type=float, default=0)
    # Closed-loop bucket: credit each zone's bucket from its linked valve's real
    # run time instead of a manual reset automation. Off by default (opt-in).
    observed_watering_enabled = attr.ib(
        type=bool, default=CONF_DEFAULT_OBSERVED_WATERING_ENABLED
    )
    # Direct valve control: SI opens/closes each zone's linked valve itself.
    direct_valve_control_enabled = attr.ib(
        type=bool, default=CONF_DEFAULT_DIRECT_VALVE_CONTROL_ENABLED
    )
    # Full controller mode and its programs (see programs.py).
    full_controller = attr.ib(type=bool, default=CONF_DEFAULT_FULL_CONTROLLER)
    irrigation_enabled = attr.ib(type=bool, default=CONF_DEFAULT_IRRIGATION_ENABLED)
    watering_enabled = attr.ib(type=bool, default=CONF_DEFAULT_WATERING_ENABLED)
    programs = attr.ib(
        type=list, default=attr.Factory(lambda: list(CONF_DEFAULT_PROGRAMS))
    )
    supplies = attr.ib(
        type=list, default=attr.Factory(lambda: list(CONF_DEFAULT_SUPPLIES))
    )
    zone_sequencing = attr.ib(type=str, default=CONF_DEFAULT_ZONE_SEQUENCING)
    # Cycle and soak, and the pause between two zones of a sequential run.
    watering_passes = attr.ib(type=int, default=CONF_DEFAULT_WATERING_PASSES)
    soak_minutes = attr.ib(type=float, default=CONF_DEFAULT_SOAK_MINUTES)
    pause_between_zones = attr.ib(type=float, default=CONF_DEFAULT_PAUSE_BETWEEN_ZONES)
    # In-flight direct-control runs, persisted so a reboot can resume them.
    active_valve_runs = attr.ib(type=list, default=attr.Factory(list))
    active_cycle = attr.ib(type=dict, default=None)
    active_program_run = attr.ib(type=dict, default=None)
    program_last_runs = attr.ib(type=dict, default=None)
    program_last_started = attr.ib(type=dict, default=None)
    pause_until = attr.ib(type=str, default=None)
    paused_owed = attr.ib(type=list, default=None)
    queued_manual_runs = attr.ib(type=list, default=None)
    pending_chained_starts = attr.ib(type=list, default=None)
    program_adjustments = attr.ib(type=dict, default=None)
    suspensions = attr.ib(type=dict, default=None)
    set_aside_after = attr.ib(type=int, default=CONF_DEFAULT_SET_ASIDE_AFTER)
    zone_failures = attr.ib(type=dict, default=None)
    leak_alert_litres = attr.ib(type=float, default=CONF_DEFAULT_LEAK_ALERT_LITRES)
    # What the last Irrigation Unlimited import created (iu_import_ha.py).
    iu_import = attr.ib(type=dict, default=None)
    # Direct valve control as it was before the full controller forced it on.
    direct_valve_control_before_full_controller = attr.ib(type=bool, default=None)
    # Moved to the one choice of 2026.11 (one_choice.py).
    one_choice_migrated = attr.ib(type=bool, default=False)
    # The mark of the main program's conversion. deprecated: remove in 2027.11
    main_program_converted = attr.ib(type=bool, default=False)
    # The highest zone id ever given. A new zone took the highest id in use
    # plus one, so deleting the last zone and adding one gave the new zone the
    # deleted one's id, and with it the deleted zone's entities: Home
    # Assistant brings a deleted entity back, entity id and history, when its
    # unique id comes back.
    last_zone_id = attr.ib(type=int, default=None)


class MigratableStore(Store):
    """Store subclass that supports migration for Smart Irrigation storage."""

    async def _async_migrate_func(self, old_version, data: dict):
        """Migration function for Smart Irrigation storage.

        This function ALWAYS runs on version mismatch to ensure config compatibility.
        It performs critical tasks:
        1. Migrates old config keys to new format
        2. Adds missing required fields with defaults
        3. Strips unrecognized config keys to prevent TypeError on Config initialization

        The stripping step is essential because old versions or corrupted configs
        may contain keys that don't match the current Config class attributes,
        which would cause TypeError during Config(**config_data) calls.
        """
        if old_version == 3:
            if "config" in data:
                if "use_owm" in data["config"]:
                    data["config"]["use_weather_service"] = data["config"].pop(
                        "use_owm"
                    )
                if data["config"]["use_weather_service"]:
                    data["config"]["weather_service"] = CONF_WEATHER_SERVICE_OWM
                # if "owm_api_version" in data:
                #    data["forecasting_api_version"] = data.pop("owm_api_version")
                # v3 to v4
                # use_owm --> use_forecasting
                # owm_api_key --> forecasting_api_key
                # owm_api_version --> forecasting_api_version
                # new: forecasting_service (OWM or PirateWeather)
        if old_version <= 4:
            # v4 to v5: Add irrigation start triggers configuration
            # Default to backward compatible behavior (sunrise trigger with total duration offset)
            if "config" in data:
                if CONF_IRRIGATION_START_TRIGGERS not in data["config"]:
                    # Create default trigger that mimics current behavior
                    default_trigger = {
                        TRIGGER_CONF_TYPE: TRIGGER_TYPE_SUNRISE,
                        TRIGGER_CONF_OFFSET_MINUTES: 0,  # Will be calculated from total duration
                        TRIGGER_CONF_ENABLED: True,
                        TRIGGER_CONF_NAME: "Sunrise (Legacy)",
                        TRIGGER_CONF_ACCOUNT_FOR_DURATION: True,  # Default to accounting for duration
                    }
                    data["config"][CONF_IRRIGATION_START_TRIGGERS] = [default_trigger]
                else:
                    # Update existing triggers to include account_for_duration if missing
                    for trigger in data["config"][CONF_IRRIGATION_START_TRIGGERS]:
                        if TRIGGER_CONF_ACCOUNT_FOR_DURATION not in trigger:
                            trigger[TRIGGER_CONF_ACCOUNT_FOR_DURATION] = True

                # Add weather skip configuration if missing
                if CONF_SKIP_IRRIGATION_ON_PRECIPITATION not in data["config"]:
                    data["config"][
                        CONF_SKIP_IRRIGATION_ON_PRECIPITATION
                    ] = CONF_DEFAULT_SKIP_IRRIGATION_ON_PRECIPITATION
                if CONF_PRECIPITATION_THRESHOLD_MM not in data["config"]:
                    data["config"][
                        CONF_PRECIPITATION_THRESHOLD_MM
                    ] = CONF_DEFAULT_PRECIPITATION_THRESHOLD_MM

                # Add days between irrigation configuration if missing
                if CONF_DAYS_BETWEEN_IRRIGATION not in data["config"]:
                    data["config"][
                        CONF_DAYS_BETWEEN_IRRIGATION
                    ] = CONF_DEFAULT_DAYS_BETWEEN_IRRIGATION
                if CONF_DAYS_SINCE_LAST_IRRIGATION not in data["config"]:
                    data["config"][
                        CONF_DAYS_SINCE_LAST_IRRIGATION
                    ] = CONF_DEFAULT_DAYS_SINCE_LAST_IRRIGATION

        # CRITICAL: Always ensure required fields are present and strip unrecognized keys
        # This prevents TypeError when Config(**config_data) is called
        if "config" in data:
            # Ensure all required fields are present with defaults
            if CONF_IRRIGATION_START_TRIGGERS not in data["config"]:
                data["config"][
                    CONF_IRRIGATION_START_TRIGGERS
                ] = CONF_DEFAULT_IRRIGATION_START_TRIGGERS
            if CONF_SKIP_IRRIGATION_ON_PRECIPITATION not in data["config"]:
                data["config"][
                    CONF_SKIP_IRRIGATION_ON_PRECIPITATION
                ] = CONF_DEFAULT_SKIP_IRRIGATION_ON_PRECIPITATION
            if CONF_PRECIPITATION_THRESHOLD_MM not in data["config"]:
                data["config"][
                    CONF_PRECIPITATION_THRESHOLD_MM
                ] = CONF_DEFAULT_PRECIPITATION_THRESHOLD_MM
            if CONF_DAYS_BETWEEN_IRRIGATION not in data["config"]:
                data["config"][
                    CONF_DAYS_BETWEEN_IRRIGATION
                ] = CONF_DEFAULT_DAYS_BETWEEN_IRRIGATION
            if CONF_DAYS_SINCE_LAST_IRRIGATION not in data["config"]:
                data["config"][
                    CONF_DAYS_SINCE_LAST_IRRIGATION
                ] = CONF_DEFAULT_DAYS_SINCE_LAST_IRRIGATION

            # Get valid field names from Config class to filter out unrecognized keys
            valid_fields = set(attr.fields_dict(Config).keys())
            original_keys = set(data["config"].keys())

            # Filter config to only include recognized fields
            filtered_config = {
                k: v for k, v in data["config"].items() if k in valid_fields
            }
            removed_keys = original_keys - set(filtered_config.keys())

            if removed_keys:
                _LOGGER.warning(
                    "Removed unrecognized config keys during migration: %s",
                    list(removed_keys),
                )

            data["config"] = filtered_config

        return data


class SmartIrrigationStorage:
    """Class to hold Smart Irrigation configuration data."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the storage."""
        self.hass = hass
        self.config: Config = Config()
        self.zones: MutableMapping[ZoneEntry] = {}
        self.modules: MutableMapping[ModuleEntry] = {}
        self.mappings: MutableMapping[MappingEntry] = {}
        self.irrigation_history: list[IrrigationHistoryEntry] = []
        self._store = MigratableStore(hass, STORAGE_VERSION, STORAGE_KEY)

    async def async_load(self) -> None:
        """Load the registry of schedule entries."""
        data = await self._store.async_load()
        await self._populate_from_data(data)
        await self._async_store_zones_in_metric()
        await self._async_choose_ui_mode()
        await self._async_split_engines_per_zone()
        await self._async_drop_orphan_engines()
        await self._async_move_days_between_to_zones()

    async def _async_move_days_between_to_zones(self) -> None:
        """Hand the general days between irrigation to the zones, once.

        The days between irrigation were set twice: in general, and on each
        zone, the zone's own number replacing the general one. The panel now
        sets them on the zone only. A general number above 0 goes to every
        zone that had none of its own, so each waters as it did; a zone with
        its own number keeps it. The general number is then 0, and a zone
        without one has no limit.

        A general number written later (an API call, a panel still cached from
        before) still applies until the next start, which moves it the same way.
        """
        general = self.config.days_between_irrigation or 0
        if general <= 0:
            return
        # A zone that followed the general number counted with the general
        # counter: it takes that count along, so its next watering day stays
        # the one it was.
        since = getattr(self.config, "days_since_last_irrigation", None)
        moved = []
        for zone_id, zone in self.zones.items():
            if zone.days_between_irrigation is None:
                self.zones[zone_id] = attr.evolve(
                    zone,
                    days_between_irrigation=general,
                    **(
                        {"days_since_irrigation": since}
                        if isinstance(since, (int, float))
                        else {}
                    ),
                )
                moved.append(zone.name)
        self.config = attr.evolve(self.config, days_between_irrigation=0)
        _LOGGER.info(
            "The general days between irrigation (%s) now belong to the zones: "
            "set on %s",
            general,
            ", ".join(moved) or "no zone (each has its own)",
        )
        self.async_schedule_save()

    async def _async_split_engines_per_zone(self) -> None:
        """Give every zone its own engine instance, once.

        An engine carries settings a zone owns: how many days it looks ahead,
        the fixed amount it uses. While zones shared one instance, changing one
        of those on a zone changed it on every other zone using the same
        engine, silently. So each zone gets a copy of its own.

        The engine each zone uses is first resolved the way the calculation
        used to: the sensor group's when it had adopted one, the zone's
        otherwise. Nothing therefore changes about what any zone computes; the
        settings simply stop being shared.
        """
        if self.config.zone_engines_split:
            self.config = attr.evolve(self.config, zone_engines_split=True)
            return

        taken: dict[int, int] = {}
        for zone_id in sorted(self.zones):
            zone = self.zones[zone_id]
            module_id = zone.module
            mapping = (
                self.mappings.get(zone.mapping) if zone.mapping is not None else None
            )
            if mapping is not None and mapping.module is not None:
                module_id = mapping.module
            if module_id is None or module_id not in self.modules:
                continue
            if module_id not in taken:
                taken[module_id] = zone_id
                if zone.module != module_id:
                    self.zones[zone_id] = attr.evolve(zone, module=module_id)
                continue
            source = self.modules[module_id]
            copy = await self.async_create_module(
                {
                    MODULE_NAME: source.name,
                    MODULE_DESCRIPTION: source.description,
                    MODULE_CONFIG: dict(source.config or {}),
                    MODULE_SCHEMA: source.schema,
                }
            )
            self.zones[zone_id] = attr.evolve(zone, module=copy[MODULE_ID])
            _LOGGER.debug("Zone %s now has its own %s engine", zone_id, source.name)

        self.config = attr.evolve(self.config, zone_engines_split=True)
        self.async_schedule_save()

    async def _async_drop_orphan_engines(self) -> None:
        """Remove calculation engines nothing points at.

        Nobody creates an engine by hand any more: a zone says how it is
        calculated and the instance behind that answer is created, reused or
        replaced underneath. Replacing one leaves the old instance behind, and
        the split that gave every zone its own left the shared ones behind, so
        an installation accumulates engines it cannot see.

        They are not harmless. An engine is picked up by name when a caller has
        no zone to go on -- the setup assistant -- so a leftover carrying a
        stale setting can be adopted by the next zone created, which is how a
        look-ahead of two days arrives on a zone nobody set it on. One of these
        even held its forecast days as the string "2".

        Referenced means a zone or a sensor group names it. Nothing else can.
        """
        referenced = {
            zone.module for zone in self.zones.values() if zone.module is not None
        }
        referenced |= {
            mapping.module
            for mapping in self.mappings.values()
            if mapping.module is not None
        }
        orphans = [
            module_id
            for module_id in list(self.modules)
            if int(module_id) not in {int(ref) for ref in referenced}
        ]
        if not orphans:
            return
        for module_id in orphans:
            module = self.modules[module_id]
            _LOGGER.info(
                "Removing the %s engine %s: no zone and no sensor group uses it",
                module.name,
                module_id,
            )
            del self.modules[module_id]
        self.async_schedule_save()

    async def _async_choose_ui_mode(self) -> None:
        """Decide, once, how much of the panel this installation is shown, and
        which form of the equation a fresh one starts on.

        An installation that already has zones was set up on a panel that
        showed every setting, and some of those settings were changed on
        purpose: folding them away under it would hide decisions its owner
        made. So it stays on the full panel, and a fresh one starts on the
        standard one. Either way the choice is written down and is the user's
        from then on.

        A fresh installation also starts on the hourly calculation. It is the
        better arithmetic -- the daily form averages a cool night with a hot
        afternoon and evapotranspiration is not linear in its terms -- and
        nothing now stops it running anywhere: the sun of each hour comes from
        a sensor, from the weather service's history, or from the day's
        temperature range. An installation that already exists is left exactly
        as it is, because switching it would change how long its zones water
        without anybody asking.
        """
        if self.config.ui_mode in (CONF_UI_MODE_STANDARD, CONF_UI_MODE_ADVANCED):
            return
        fresh = not self.zones
        mode = CONF_UI_MODE_STANDARD if fresh else CONF_UI_MODE_ADVANCED
        changes = {"ui_mode": mode}
        if fresh:
            changes[CONF_HOURLY_CALCULATION] = True
            # A shower smaller than a fifth of the evapotranspiration wets the
            # leaves and evaporates: counting it as water for the roots is
            # simply wrong, so a new installation does not. An existing one
            # keeps what it had, since its amounts would change.
            changes[CONF_EFFECTIVE_RAIN] = True
        self.config = attr.evolve(self.config, **changes)
        self.async_schedule_save()

    async def _async_store_zones_in_metric(self) -> None:
        """Convert an imperial install's zone values to metric, once.

        Zones used to keep their depths, rates, area and flow in Home
        Assistant's unit system. They are stored in metric now and converted
        only where they are shown or entered (units.py). Values on an install
        in imperial are read as the imperial ones they were entered as, as
        every calculation read them until now, and converted; a metric install
        has nothing to convert. Either way the configuration then records that
        its zones are in metric, so this never runs twice.
        """
        if self.config.stored_units == STORED_UNITS_METRIC:
            return
        if self.hass.config.units is not METRIC_SYSTEM:
            for zone_id, zone in list(self.zones.items()):
                converted = zone_from_display(attr.asdict(zone), metric=False)
                changes = {
                    key: converted[key] for key in ZONE_UNIT_FIELDS if key in converted
                }
                self.zones[zone_id] = attr.evolve(zone, **changes)
            _LOGGER.info(
                "Stored the values of %s zone(s) in metric; they are still shown "
                "in imperial",
                len(self.zones),
            )
        self.config = attr.evolve(self.config, stored_units=STORED_UNITS_METRIC)
        self.async_schedule_save()

    async def _populate_from_data(self, data) -> None:
        """Rebuild config/zones/modules/mappings/history from a storage-shaped dict.

        Shared by async_load (data read from disk) and async_import (data from a
        user-provided backup). ``data`` may be None on a fresh install, in which
        case defaults are used. The reconstructed values are only assigned to
        ``self`` at the very end, so a malformed payload raises before touching
        the live configuration (atomic restore).
        """
        config: Config = Config(
            calctime=CONF_DEFAULT_CALC_TIME,
            units=(
                CONF_METRIC
                if self.hass.config.units is METRIC_SYSTEM
                else CONF_IMPERIAL
            ),
            use_weather_service=CONF_DEFAULT_USE_WEATHER_SERVICE,
            weather_service=CONF_DEFAULT_WEATHER_SERVICE,
            autocalcenabled=CONF_DEFAULT_AUTO_CALC_ENABLED,
            autoupdateenabled=CONF_DEFAULT_AUTO_UPDATE_ENABLED,
            autoupdateschedule=CONF_DEFAULT_AUTO_UPDATE_SCHEDULE,
            autoupdatedelay=CONF_DEFAULT_AUTO_UPDATE_DELAY,
            autoupdateinterval=CONF_DEFAULT_AUTO_UPDATE_INTERVAL,
            autoclearenabled=CONF_DEFAULT_AUTO_CLEAR_ENABLED,
            cleardatatime=CONF_DEFAULT_CLEAR_TIME,
            starteventfiredtoday=False,
            continuousupdates=CONF_DEFAULT_CONTINUOUS_UPDATES,
            hourly_calculation=CONF_DEFAULT_HOURLY_CALCULATION,
            forecast_rain_credit=CONF_DEFAULT_FORECAST_RAIN_CREDIT,
            effective_rain=CONF_DEFAULT_EFFECTIVE_RAIN,
            recalculate_before_start=CONF_DEFAULT_RECALCULATE_BEFORE_START,
            full_controller=CONF_DEFAULT_FULL_CONTROLLER,
            irrigation_enabled=CONF_DEFAULT_IRRIGATION_ENABLED,
            programs=[],
            supplies=[],
            sensor_debounce=CONF_DEFAULT_SENSOR_DEBOUNCE,
            calc_log_enabled=CONF_DEFAULT_CALC_LOG_ENABLED,
        )
        zones: OrderedDict[str, ZoneEntry] = OrderedDict()
        modules: OrderedDict[str, ModuleEntry] = OrderedDict()
        mappings: OrderedDict[str, MappingEntry] = OrderedDict()
        irrigation_history: list[IrrigationHistoryEntry] = []

        if data is not None:
            config = Config(
                calctime=data["config"].get(CONF_CALC_TIME, CONF_DEFAULT_CALC_TIME),
                units=data["config"].get(
                    CONF_UNITS,
                    (
                        CONF_METRIC
                        if self.hass.config.units is METRIC_SYSTEM
                        else CONF_IMPERIAL
                    ),
                ),
                use_weather_service=data["config"].get(
                    CONF_USE_WEATHER_SERVICE, CONF_DEFAULT_USE_WEATHER_SERVICE
                ),
                weather_service=data["config"].get(
                    CONF_WEATHER_SERVICE, CONF_DEFAULT_WEATHER_SERVICE
                ),
                autocalcenabled=data["config"].get(
                    CONF_AUTO_CALC_ENABLED, CONF_DEFAULT_AUTO_CALC_ENABLED
                ),
                autoupdateenabled=data["config"].get(
                    CONF_AUTO_UPDATE_ENABLED, CONF_DEFAULT_AUTO_UPDATE_ENABLED
                ),
                autoupdateschedule=data["config"].get(
                    CONF_AUTO_UPDATE_SCHEDULE, CONF_DEFAULT_AUTO_UPDATE_SCHEDULE
                ),
                autoupdatedelay=data["config"].get(
                    CONF_AUTO_UPDATE_DELAY, CONF_DEFAULT_AUTO_UPDATE_DELAY
                ),
                autoupdateinterval=data["config"].get(
                    CONF_AUTO_UPDATE_INTERVAL, CONF_DEFAULT_AUTO_UPDATE_INTERVAL
                ),
                autoclearenabled=data["config"].get(
                    CONF_AUTO_CLEAR_ENABLED, CONF_DEFAULT_AUTO_CLEAR_ENABLED
                ),
                cleardatatime=data["config"].get(
                    CONF_CLEAR_TIME, CONF_DEFAULT_CLEAR_TIME
                ),
                starteventfiredtoday=data["config"].get(START_EVENT_FIRED_TODAY, False),
                starteventfiredon=data["config"].get(START_EVENT_FIRED_ON),
                continuousupdates=data["config"].get(
                    CONF_CONTINUOUS_UPDATES, CONF_DEFAULT_CONTINUOUS_UPDATES
                ),
                hourly_calculation=data["config"].get(
                    CONF_HOURLY_CALCULATION, CONF_DEFAULT_HOURLY_CALCULATION
                ),
                forecast_rain_credit=data["config"].get(
                    CONF_FORECAST_RAIN_CREDIT, CONF_DEFAULT_FORECAST_RAIN_CREDIT
                ),
                effective_rain=data["config"].get(
                    CONF_EFFECTIVE_RAIN, CONF_DEFAULT_EFFECTIVE_RAIN
                ),
                recalculate_before_start=data["config"].get(
                    CONF_RECALCULATE_BEFORE_START,
                    CONF_DEFAULT_RECALCULATE_BEFORE_START,
                ),
                ui_mode=data["config"].get(CONF_UI_MODE),
                zone_engines_split=data["config"].get(CONF_ZONE_ENGINES_SPLIT, False),
                postpone_until=data["config"].get(CONF_POSTPONE_UNTIL),
                stored_units=data["config"].get(CONF_STORED_UNITS),
                sensor_debounce=data["config"].get(
                    CONF_SENSOR_DEBOUNCE, CONF_DEFAULT_SENSOR_DEBOUNCE
                ),
                calc_log_enabled=data["config"].get(
                    CONF_CALC_LOG_ENABLED, CONF_DEFAULT_CALC_LOG_ENABLED
                ),
                install_blueprints=data["config"].get(
                    CONF_INSTALL_BLUEPRINTS, CONF_DEFAULT_INSTALL_BLUEPRINTS
                ),
                installed_blueprints=data["config"].get(CONF_INSTALLED_BLUEPRINTS),
                # These two are configuration the user entered, not state the
                # integration derives, and they were never read back here: a
                # restart replaced them with the empty defaults and the next
                # save wrote those over the file.
                seasonal_adjustments=data["config"].get(
                    CONF_SEASONAL_ADJUSTMENTS, CONF_DEFAULT_SEASONAL_ADJUSTMENTS
                ),
                recurring_schedules=data["config"].get(
                    CONF_RECURRING_SCHEDULES, CONF_DEFAULT_RECURRING_SCHEDULES
                ),
                irrigation_start_triggers=data["config"].get(
                    CONF_IRRIGATION_START_TRIGGERS,
                    CONF_DEFAULT_IRRIGATION_START_TRIGGERS,
                ),
                active_start_trigger=data["config"].get(
                    CONF_ACTIVE_START_TRIGGER,
                    CONF_DEFAULT_ACTIVE_START_TRIGGER,
                ),
                skip_irrigation_on_precipitation=data["config"].get(
                    CONF_SKIP_IRRIGATION_ON_PRECIPITATION,
                    CONF_DEFAULT_SKIP_IRRIGATION_ON_PRECIPITATION,
                ),
                precipitation_threshold_mm=data["config"].get(
                    CONF_PRECIPITATION_THRESHOLD_MM,
                    CONF_DEFAULT_PRECIPITATION_THRESHOLD_MM,
                ),
                skip_on_freeze=data["config"].get(
                    CONF_SKIP_ON_FREEZE, CONF_DEFAULT_SKIP_ON_FREEZE
                ),
                freeze_threshold=data["config"].get(CONF_FREEZE_THRESHOLD, None),
                freeze_sensor=data["config"].get(CONF_FREEZE_SENSOR, None),
                skip_on_wind=data["config"].get(
                    CONF_SKIP_ON_WIND, CONF_DEFAULT_SKIP_ON_WIND
                ),
                wind_threshold=data["config"].get(CONF_WIND_THRESHOLD, None),
                wind_sensor=data["config"].get(CONF_WIND_SENSOR, None),
                skip_on_rain_sensor=data["config"].get(
                    CONF_SKIP_ON_RAIN_SENSOR, CONF_DEFAULT_SKIP_ON_RAIN_SENSOR
                ),
                rain_sensor=data["config"].get(CONF_RAIN_SENSOR, None),
                rain_history_enabled=data["config"].get(
                    CONF_RAIN_HISTORY_ENABLED, CONF_DEFAULT_RAIN_HISTORY_ENABLED
                ),
                days_between_irrigation=data["config"].get(
                    CONF_DAYS_BETWEEN_IRRIGATION,
                    CONF_DEFAULT_DAYS_BETWEEN_IRRIGATION,
                ),
                days_since_last_irrigation=data["config"].get(
                    CONF_DAYS_SINCE_LAST_IRRIGATION,
                    CONF_DEFAULT_DAYS_SINCE_LAST_IRRIGATION,
                ),
                precipitation_skips_in_a_row=data["config"].get(
                    "precipitation_skips_in_a_row", 0
                ),
                # Manual coordinates are persisted by _data_to_save (attr.asdict)
                # but must be read back here too, otherwise they reset to defaults
                # on every restart and the feature silently reverts to HA's location.
                manual_coordinates_enabled=data["config"].get(
                    CONF_MANUAL_COORDINATES_ENABLED, False
                ),
                manual_latitude=data["config"].get(CONF_MANUAL_LATITUDE, None),
                manual_longitude=data["config"].get(CONF_MANUAL_LONGITUDE, None),
                manual_elevation=data["config"].get(CONF_MANUAL_ELEVATION, 0),
                observed_watering_enabled=data["config"].get(
                    CONF_OBSERVED_WATERING_ENABLED,
                    CONF_DEFAULT_OBSERVED_WATERING_ENABLED,
                ),
                direct_valve_control_enabled=data["config"].get(
                    CONF_DIRECT_VALVE_CONTROL_ENABLED,
                    CONF_DEFAULT_DIRECT_VALVE_CONTROL_ENABLED,
                ),
                irrigation_enabled=data["config"].get(
                    CONF_IRRIGATION_ENABLED, CONF_DEFAULT_IRRIGATION_ENABLED
                ),
                watering_enabled=data["config"].get(
                    CONF_WATERING_ENABLED, CONF_DEFAULT_WATERING_ENABLED
                ),
                full_controller=data["config"].get(
                    CONF_FULL_CONTROLLER, CONF_DEFAULT_FULL_CONTROLLER
                ),
                programs=list(
                    data["config"].get(CONF_PROGRAMS, CONF_DEFAULT_PROGRAMS) or []
                ),
                supplies=list(
                    data["config"].get(CONF_SUPPLIES, CONF_DEFAULT_SUPPLIES) or []
                ),
                zone_sequencing=data["config"].get(
                    CONF_ZONE_SEQUENCING, CONF_DEFAULT_ZONE_SEQUENCING
                ),
                watering_passes=data["config"].get(
                    CONF_WATERING_PASSES, CONF_DEFAULT_WATERING_PASSES
                ),
                soak_minutes=data["config"].get(
                    CONF_SOAK_MINUTES, CONF_DEFAULT_SOAK_MINUTES
                ),
                pause_between_zones=data["config"].get(
                    CONF_PAUSE_BETWEEN_ZONES, CONF_DEFAULT_PAUSE_BETWEEN_ZONES
                ),
                active_valve_runs=data["config"].get(CONF_ACTIVE_VALVE_RUNS, []),
                active_cycle=data["config"].get(CONF_ACTIVE_CYCLE),
                active_program_run=data["config"].get(CONF_ACTIVE_PROGRAM_RUN),
                program_last_runs=data["config"].get(CONF_PROGRAM_LAST_RUNS),
                program_last_started=data["config"].get(CONF_PROGRAM_LAST_STARTED),
                pause_until=data["config"].get(CONF_PAUSE_UNTIL),
                paused_owed=data["config"].get(CONF_PAUSED_OWED),
                queued_manual_runs=data["config"].get(CONF_QUEUED_MANUAL_RUNS),
                pending_chained_starts=data["config"].get(CONF_PENDING_CHAINED_STARTS),
                program_adjustments=data["config"].get(CONF_PROGRAM_ADJUSTMENTS),
                suspensions=data["config"].get(CONF_SUSPENSIONS),
                set_aside_after=data["config"].get(
                    CONF_SET_ASIDE_AFTER, CONF_DEFAULT_SET_ASIDE_AFTER
                ),
                zone_failures=data["config"].get(CONF_ZONE_FAILURES),
                leak_alert_litres=data["config"].get(
                    CONF_LEAK_ALERT_LITRES, CONF_DEFAULT_LEAK_ALERT_LITRES
                ),
                iu_import=data["config"].get(CONF_IU_IMPORT),
                direct_valve_control_before_full_controller=data["config"].get(
                    CONF_DIRECT_VALVE_BEFORE_FULL_CONTROLLER
                ),
                one_choice_migrated=data["config"].get(CONF_ONE_CHOICE_MIGRATED, False),
                main_program_converted=data["config"].get(
                    CONF_MAIN_PROGRAM_CONVERTED, False
                ),
                last_zone_id=data["config"].get(CONF_LAST_ZONE_ID),
            )

            if "zones" in data:
                for zone in data["zones"]:
                    zones[zone[ZONE_ID]] = ZoneEntry(
                        id=zone[ZONE_ID],
                        name=zone[ZONE_NAME],
                        size=zone[ZONE_SIZE],
                        throughput=zone[ZONE_THROUGHPUT],
                        state=zone[ZONE_STATE],
                        delta=zone[ZONE_DELTA],
                        et_deficiency=zone.get(ZONE_ET_DEFICIENCY, 0),
                        eto=zone.get(ZONE_ETO, 0),
                        bucket=zone[ZONE_BUCKET],
                        duration=zone[ZONE_DURATION],
                        module=zone[ZONE_MODULE],
                        multiplier=zone[ZONE_MULTIPLIER],
                        mapping=zone[ZONE_MAPPING],
                        soil_type=zone.get(ZONE_SOIL_TYPE),
                        plant_type=zone.get(ZONE_PLANT_TYPE),
                        lead_time=zone[ZONE_LEAD_TIME],
                        maximum_duration=zone.get(
                            ZONE_MAXIMUM_DURATION, CONF_DEFAULT_MAXIMUM_DURATION
                        ),
                        maximum_bucket=zone.get(
                            ZONE_MAXIMUM_BUCKET, CONF_DEFAULT_MAXIMUM_BUCKET
                        ),
                        # Both of these were dropped here, so every restart
                        # rebuilt the zone without them and the next save wrote
                        # the emptied values back. The explanation is the only
                        # place the water balance shows its work, and it did
                        # not survive a restart; last_calculated was never set
                        # on any install at all.
                        explanation=zone.get(ZONE_EXPLANATION, None),
                        last_calculated=zone.get(ZONE_LAST_CALCULATED, None),
                        last_updated=zone.get(ZONE_LAST_UPDATED, None),
                        number_of_data_points=zone.get(
                            ZONE_NUMBER_OF_DATA_POINTS, None
                        ),
                        drainage_rate=zone.get(ZONE_DRAINAGE_RATE, None),
                        current_drainage=zone.get(ZONE_CURRENT_DRAINAGE, None),
                        last_irrigation=zone.get(ZONE_LAST_IRRIGATION, None),
                        water_used=zone.get(ZONE_WATER_USED, 0.0),
                        last_run_volume=zone.get(ZONE_LAST_RUN_VOLUME, None),
                        precipitation_superseded=zone.get(
                            ZONE_PRECIPITATION_SUPERSEDED, 0.0
                        ),
                        irrigation_threshold=zone.get(
                            ZONE_IRRIGATION_THRESHOLD, CONF_DEFAULT_IRRIGATION_THRESHOLD
                        ),
                        linked_entity=zone.get(ZONE_LINKED_ENTITY, None),
                        crop_factor_by_month=zone.get(ZONE_CROP_FACTOR_BY_MONTH, None),
                        available_water=zone.get(ZONE_AVAILABLE_WATER, None),
                        allowed_depletion=zone.get(ZONE_ALLOWED_DEPLETION, None),
                        distribution_efficiency=zone.get(
                            ZONE_DISTRIBUTION_EFFICIENCY, None
                        ),
                        days_between_irrigation=zone.get(
                            ZONE_DAYS_BETWEEN_IRRIGATION, None
                        ),
                        days_since_irrigation=zone.get(
                            ZONE_DAYS_SINCE_IRRIGATION, None
                        ),
                        safety_off_topic=zone.get(ZONE_SAFETY_OFF_TOPIC, None),
                        safety_off_state_key=zone.get(ZONE_SAFETY_OFF_STATE_KEY, None),
                        safety_off_mode=zone.get(ZONE_SAFETY_OFF_MODE, None),
                        safety_off_entity=zone.get(ZONE_SAFETY_OFF_ENTITY, None),
                        safety_off_required=zone.get(ZONE_SAFETY_OFF_REQUIRED, None),
                        confirm_timeout=zone.get(ZONE_CONFIRM_TIMEOUT, None),
                        open_resends=zone.get(ZONE_OPEN_RESENDS, None),
                        supply_id=zone.get(ZONE_SUPPLY_ID, None),
                        extra_entities=zone.get(ZONE_EXTRA_ENTITIES, None),
                        flow_sensor=zone.get(ZONE_FLOW_SENSOR, None),
                        observed_ignore_seconds=zone.get(
                            ZONE_OBSERVED_IGNORE_SECONDS, None
                        ),
                        soil_moisture_sensor=zone.get(ZONE_SOIL_MOISTURE_SENSOR, None),
                        soil_moisture_threshold=zone.get(
                            ZONE_SOIL_MOISTURE_THRESHOLD,
                            CONF_DEFAULT_SOIL_MOISTURE_THRESHOLD,
                        ),
                        last_consumed_at=zone.get(ZONE_LAST_CONSUMED_AT, None),
                        calculation_problem=zone.get(ZONE_CALCULATION_PROBLEM, None),
                        measured_throughput=zone.get(ZONE_MEASURED_THROUGHPUT, None),
                        measured_throughput_samples=zone.get(
                            ZONE_MEASURED_THROUGHPUT_SAMPLES, 0
                        ),
                        input_method=zone.get(
                            ZONE_INPUT_METHOD, CONF_DEFAULT_ZONE_INPUT_METHOD
                        ),
                        precipitation_rate=zone.get(ZONE_PRECIPITATION_RATE, None),
                    )
            if "modules" in data:
                for module in data["modules"]:
                    schema_from_code = None
                    modconfig = None
                    if MODULE_CONFIG in module:
                        modconfig = static_delta_dries(
                            module.get(MODULE_NAME), module[MODULE_CONFIG]
                        )
                    # load the calc modules and set up the schema
                    mods = await self.hass.async_add_executor_job(
                        loadModules, MODULE_DIR
                    )
                    for mod in mods:
                        if mods[mod]["class"] == module[MODULE_NAME]:
                            m = getattr(mods[mod]["module"], mods[mod]["class"])
                            inst = m(self.hass, module[MODULE_DESCRIPTION], modconfig)
                            schema_from_code = inst.schema_serialized()
                            break
                    modules[module[MODULE_ID]] = ModuleEntry(
                        id=module[MODULE_ID],
                        name=module[MODULE_NAME],
                        description=module[MODULE_DESCRIPTION],
                        config=modconfig,
                        schema=schema_from_code,
                    )
            if "mappings" in data:
                for mapping in data["mappings"]:
                    the_map = mapping.get(MAPPING_MAPPINGS)
                    # remove max and min temp is present in mapping, they should only be there for old versions.
                    if MAPPING_MAX_TEMP in the_map:
                        the_map.pop(MAPPING_MAX_TEMP)
                    if MAPPING_MIN_TEMP in the_map:
                        the_map.pop(MAPPING_MIN_TEMP)
                    if MAPPING_CURRENT_PRECIPITATION not in the_map:
                        the_map[MAPPING_CURRENT_PRECIPITATION] = {}
                    # repair sensor groups saved without any source at all
                    the_map = normalize_mapping_conf(
                        the_map, config.use_weather_service
                    )
                    the_map = move_service_precipitation_to_the_rate(the_map)
                    mappings[mapping[MAPPING_ID]] = MappingEntry(
                        id=mapping[MAPPING_ID],
                        name=mapping[MAPPING_NAME],
                        mappings=the_map,
                        data=as_reading_list(mapping.get(MAPPING_DATA)),
                        data_last_updated=mapping.get(MAPPING_DATA_LAST_UPDATED, None),
                        data_last_service_fetch=mapping.get(
                            MAPPING_DATA_LAST_SERVICE_FETCH, None
                        ),
                        data_last_entry=as_field_values(
                            mapping.get(MAPPING_DATA_LAST_ENTRY)
                        ),
                        data_last_calculation=as_field_values(
                            mapping.get(MAPPING_DATA_LAST_CALCULATION)
                        ),
                        greenhouse=mapping.get(
                            MAPPING_GREENHOUSE, CONF_DEFAULT_GREENHOUSE
                        ),
                        module=mapping.get(MAPPING_MODULE, None),
                    )
            # Absent before the History tab existed, so treat a missing key as
            # "no runs recorded yet" rather than a broken store.
            for run in data.get(IRRIGATION_HISTORY) or []:
                if not isinstance(run, dict):
                    continue
                irrigation_history.append(
                    IrrigationHistoryEntry(
                        start=run.get(HISTORY_START),
                        zone_id=run.get(HISTORY_ZONE_ID),
                        zone_name=run.get(HISTORY_ZONE_NAME),
                        duration=run.get(HISTORY_DURATION, 0.0),
                        water_used=run.get(HISTORY_WATER_USED, 0.0),
                        program_id=run.get(HISTORY_PROGRAM_ID),
                    )
                )

        mappings = adopt_module_from_zones(mappings, zones)

        self.config = config
        self.zones = zones
        self.modules = modules
        self.mappings = mappings
        self.irrigation_history = irrigation_history

    async def set_up_factory_defaults(self):
        """Set up factory default zones, modules, and mappings if they do not exist."""
        if not self.zones:
            await self.async_factory_default_zones()
        if not self.modules:
            await self.async_factory_default_modules()
        if not self.mappings and self.weather_service_in_use():
            await self.async_factory_default_mappings()

    async def async_factory_default_zones(self):
        """Set up factory default zones if none exist."""
        # new_zone1 = ZoneEntry(
        #    **{ZONE_ID: 0, ZONE_NAME: localize("defaults.default-zone", self.hass.config.language)+" 1", ZONE_SIZE: 50.5, ZONE_THROUGHPUT: 10.1,ZONE_MODULE:0,ZONE_MAPPING:0,ZONE_LEAD_TIME:0, ZONE_MAXIMUM_DURATION:CONF_DEFAULT_MAXIMUM_DURATION, ZONE_MAXIMUM_BUCKET: CONF_DEFAULT_MAXIMUM_BUCKET}
        # )
        # new_zone2 = ZoneEntry(
        #    **{ZONE_ID: 1, ZONE_NAME: localize("defaults.default-zone", self.hass.config.language)+" 2", ZONE_SIZE: 100.1, ZONE_THROUGHPUT: 20.2,ZONE_MODULE:0,ZONE_MAPPING: 0, ZONE_LEAD_TIME:0, ZONE_MAXIMUM_DURATION: CONF_DEFAULT_MAXIMUM_DURATION, ZONE_MAXIMUM_BUCKET: CONF_DEFAULT_MAXIMUM_BUCKET}
        # )
        # self.zones[0] = new_zone1
        # self.zones[1] = new_zone2
        # self.async_schedule_save()
        return

    async def async_factory_default_modules(self):
        """Set up factory default modules if none exist."""
        schema_from_code = None
        module0schema = None
        module1schema = None
        mods = await self.hass.async_add_executor_job(loadModules, MODULE_DIR)
        for mod in mods:
            if mods[mod]["class"] in ["PyETO", "Static"]:
                m = getattr(mods[mod]["module"], mods[mod]["class"])
                inst = m(self.hass, {}, {})
                schema_from_code = inst.schema_serialized()
                if mods[mod]["class"] == "PyETO":
                    module0schema = schema_from_code
                elif mods[mod]["class"] == "Static":
                    module1schema = schema_from_code
        module0 = ModuleEntry(
            **{
                MODULE_ID: 0,
                MODULE_NAME: "PyETO",
                MODULE_DESCRIPTION: await localize(
                    "calcmodules.pyeto.description", self.hass.config.language
                )
                + ".",
                MODULE_SCHEMA: module0schema,
            }
        )
        module1 = ModuleEntry(
            **{
                MODULE_ID: 1,
                MODULE_NAME: "Static",
                MODULE_DESCRIPTION: await localize(
                    "calcmodules.static.description", self.hass.config.language
                )
                + ".",
                MODULE_SCHEMA: module1schema,
            }
        )
        self.modules[0] = module0
        self.modules[1] = module1
        self.async_schedule_save()

    async def async_factory_default_mappings(self):
        """Set up the default sensor group, reading from the weather service.

        Only with a weather service in use: without one, every source of the
        group would be a sensor nobody chose, a group that looks set up and
        never delivers anything. A fresh install has no service yet, so it
        starts without a group; the assistant creates one with the zone, and
        turning on a weather service later brings this one when the
        integration reloads and there's no group.
        """
        service = self.weather_service_in_use()
        if not service:
            return
        mappings = [
            MAPPING_DEWPOINT,
            MAPPING_EVAPOTRANSPIRATION,
            MAPPING_HUMIDITY,
            MAPPING_PRECIPITATION,
            MAPPING_CURRENT_PRECIPITATION,
            MAPPING_PRESSURE,
            MAPPING_SOLRAD,
            MAPPING_TEMPERATURE,
            MAPPING_WINDSPEED,
        ]
        conf = {
            mapping_key: default_mapping_entry(mapping_key, True, service)
            for mapping_key in mappings
        }
        new_mapping1 = MappingEntry(
            **{
                MAPPING_ID: 0,
                MAPPING_NAME: await localize(
                    "defaults.default-mapping", self.hass.config.language
                ),
                MAPPING_MAPPINGS: conf,
            }
        )
        self.mappings[0] = new_mapping1
        self.async_schedule_save()

    @callback
    def async_schedule_save(self) -> None:
        """Schedule saving the registry of Smart Irrigation."""
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    async def _save_now(self) -> None:
        """Write the store at once, for what a power cut must not lose.

        An open valve is recorded so that a restart closes it: lost, the valve
        stays open. A bucket credited by a run is what stops the zone being
        watered again: lost, it waters twice. Both are rare writes.
        """
        await self._store.async_save(self._data_to_save())

    async def async_save(self) -> None:
        """Save the registry of Smart Irrigation."""
        await self._store.async_save(self._data_to_save())

    @callback
    def _data_to_save(self) -> dict:
        """Return data for the registry for Smart Irrigation to store in a file."""
        store_data = {
            "config": attr.asdict(self.config),
        }

        store_data["zones"] = [attr.asdict(entry) for entry in self.zones.values()]
        store_data["modules"] = [attr.asdict(entry) for entry in self.modules.values()]
        store_data["mappings"] = [
            mapping_as_dict(entry) for entry in self.mappings.values()
        ]
        store_data[IRRIGATION_HISTORY] = [
            attr.asdict(entry) for entry in self.irrigation_history
        ]
        return store_data

    async def async_export(self) -> dict:
        """Return the full configuration (config + zones + modules + mappings).

        Same shape as the on-disk storage, so it round-trips through
        async_import without any conversion.
        """
        return self._data_to_save()

    async def async_import(self, data: dict) -> None:
        """Replace the entire stored configuration with ``data`` and persist it.

        ``data`` must be storage-shaped: a dict with at least a ``config`` key
        and optional ``zones`` / ``modules`` / ``mappings`` lists (extra keys
        such as backup metadata are ignored). The caller must reload the config
        entry afterwards so the running coordinator applies the restored config
        (sensor subscriptions, weather client, schedules).
        """
        if not isinstance(data, dict) or "config" not in data:
            raise ValueError("Invalid backup: missing 'config'")
        # The ids handed out so far, whether or not the backup knows them: a
        # zone the backup leaves out keeps its entities until they are removed,
        # and a new zone that took its id again would take them over too.
        known = [self.config.last_zone_id, *self.zones]
        # _populate_from_data assigns to self only once fully rebuilt, so a bad
        # payload raises here without corrupting the live configuration.
        await self._populate_from_data(data)
        highest = [
            int(i)
            for i in (*known, self.config.last_zone_id, *self.zones)
            if isinstance(i, int) or str(i).isdigit()
        ]
        if highest:
            self.config = attr.evolve(self.config, last_zone_id=max(highest))
        # A backup taken before zones were stored in metric carries no marker,
        # and is converted the same way.
        await self._async_store_zones_in_metric()
        await self.async_save()

    async def async_delete(self):
        """Delete config."""
        _LOGGER.warning("Removing Smart Irrigation configuration data!")
        await self._store.async_remove()
        # self.config = Config()
        # await self.async_factory_default_zones()
        # await self.async_factory_default_modules()

    @callback
    def get_config(self):
        """Return the current configuration as a dictionary."""
        return attr.asdict(self.config)

    async def async_get_config(self):
        """Return the current configuration as a dictionary asynchronously."""
        return attr.asdict(self.config)

    async def async_update_config(self, changes: dict):
        """Update existing config."""

        old = self.config
        changes.pop("id", None)
        new = self.config = attr.evolve(old, **changes)
        if (
            CONF_ACTIVE_VALVE_RUNS in changes
            or CONF_ACTIVE_CYCLE in changes
            or CONF_ACTIVE_PROGRAM_RUN in changes
            or CONF_PAUSE_UNTIL in changes
            or CONF_PAUSED_OWED in changes
            or CONF_QUEUED_MANUAL_RUNS in changes
        ):
            await self._save_now()
        else:
            self.async_schedule_save()
        return attr.asdict(new)

    @callback
    def get_zone(self, zone_id: int) -> ZoneEntry:
        """Get an existing ZoneEntry by id."""
        res = self.zones.get(int(zone_id))
        return attr.asdict(res) if res else None
        # res = None
        # for key,val in self.zones.items():
        #    if str(val.id) == str(zone_id):
        #        res = val
        #        break
        # return attr.asdict(res) if res else None

    async def async_get_zones(self):
        """Get all ZoneEntries."""
        # res = {}
        # for key, val in self.zones.items():
        #    res[key] = attr.asdict(val)
        # return res

        return [attr.asdict(val) for val in self.zones.values()]

    async def async_create_zone(self, data: dict) -> ZoneEntry:
        """Create a new ZoneEntry."""
        # zone_id = str(int(time.time()))
        # new_zone = ZoneEntry(**data, id=zone_id)
        new_zone = ZoneEntry(**data)
        last = self.config.last_zone_id
        if not new_zone.id:
            zones = await self.async_get_zones()
            next_id = self.generate_next_id(zones)
            if isinstance(last, int) and last >= next_id:
                next_id = last + 1
            new_zone = attr.evolve(new_zone, id=next_id)
        zone_id = int(new_zone.id)
        if not isinstance(last, int) or zone_id > last:
            self.config = attr.evolve(self.config, last_zone_id=zone_id)
        self.zones[zone_id] = new_zone
        self.async_schedule_save()
        return attr.asdict(new_zone)

    async def async_delete_zone(self, zone_id: int) -> None:
        """Delete ZoneEntry."""
        zone_id = int(zone_id)
        if zone_id in self.zones:
            del self.zones[zone_id]
            self.async_schedule_save()
            return True
        return False

    async def async_update_zone(self, zone_id: int, changes: dict) -> ZoneEntry:
        """Update existing zone."""
        zone_id = int(zone_id)
        old = self.zones[zone_id]
        if changes:
            # handle multiplier value change
            if ATTR_NEW_MULTIPLIER_VALUE in changes:
                changes[ZONE_MULTIPLIER] = changes[ATTR_NEW_MULTIPLIER_VALUE]
                changes.pop(ATTR_NEW_MULTIPLIER_VALUE)
            # handle bucket value change
            if ATTR_NEW_BUCKET_VALUE in changes:
                changes[ZONE_BUCKET] = changes[ATTR_NEW_BUCKET_VALUE]
                changes.pop(ATTR_NEW_BUCKET_VALUE)
            # Apply the maximum bucket value. Either can come on its own, now
            # that the panel sends only what changed, so the other one is the
            # zone's current value; reading it from the changes raised a
            # KeyError on a maximum sent without a bucket.
            if ZONE_MAXIMUM_BUCKET in changes or ZONE_BUCKET in changes:
                maximum = changes.get(ZONE_MAXIMUM_BUCKET, old.maximum_bucket)
                bucket = changes.get(ZONE_BUCKET, old.bucket)
                if maximum is not None and bucket is not None and bucket > maximum:
                    changes[ZONE_BUCKET] = maximum
            # if bucket on zone is 0, then duration should be 0, but only if zone is automatic
            if (
                ZONE_BUCKET in changes
                and changes[ZONE_BUCKET] == 0
                and old.state == ZONE_STATE_AUTOMATIC
            ):
                changes[ZONE_DURATION] = 0
            changes.pop("id", None)
            # Only keep changes that are valid attributes of the ZoneEntry
            valid_fields = set(attr.fields_dict(type(old)).keys())
            filtered_changes = {k: v for k, v in changes.items() if k in valid_fields}
            new = self.zones[zone_id] = attr.evolve(old, **filtered_changes)
        else:
            new = old
        if changes and ZONE_BUCKET in changes:
            await self._save_now()
        else:
            self.async_schedule_save()
        return attr.asdict(new)

    @callback
    def get_module(self, module_id: int) -> ModuleEntry:
        """Get an existing ModuleEntry by id."""
        if module_id is not None:
            res = self.modules.get(int(module_id))
            return attr.asdict(res) if res else None
        return None

    async def async_get_modules(self):
        """Get all ModuleEntries."""
        # res = {}
        # for key, val in self.modules.items():
        #    res[key] = attr.asdict(val)
        # return res

        return [attr.asdict(val) for val in self.modules.values()]

    async def async_create_module(self, data: dict) -> ModuleEntry:
        """Create a new ModuleEntry."""
        # module_id = str(int(time.time()))
        # new_module = moduleEntry(**data, id=module_id)
        new_module = ModuleEntry(**data)
        if not new_module.id:
            modules = await self.async_get_modules()
            new_module = attr.evolve(new_module, id=self.generate_next_id(modules))
        self.modules[int(new_module.id)] = new_module
        self.async_schedule_save()
        return attr.asdict(new_module)

    async def async_delete_module(self, module_id: int) -> None:
        """Delete ModuleEntry."""
        if int(module_id) in self.modules:
            del self.modules[int(module_id)]
            self.async_schedule_save()
            return True
        return False

    async def async_update_module(self, module_id: int, changes: dict) -> ModuleEntry:
        """Update existing module."""
        module_id = int(module_id)
        old = self.modules[module_id]
        changes.pop("id", None)
        new = self.modules[module_id] = attr.evolve(old, **changes)
        self.async_schedule_save()
        return attr.asdict(new)

    @callback
    def get_mapping(self, mapping_id: int) -> MappingEntry:
        """Get an existing MappingEntry by id."""
        if mapping_id is not None:
            res = self.mappings.get(int(mapping_id))
            return mapping_as_dict(res) if res else None
        return None

    async def async_get_mappings(self):
        """Get all MappingEntries."""
        # res = {}
        # for key, val in self.modules.items():
        #    res[key] = attr.asdict(val)
        # return res

        return [mapping_as_dict(val) for val in self.mappings.values()]

    def weather_service_in_use(self) -> str | None:
        """The weather service in use, as the integration runs it, or None.

        Read where the coordinator keeps it: the panel changes it in place
        there, and the store's own config only learns of it on such a change.
        """
        data = self.hass.data.get(DOMAIN) if self.hass else None
        if not isinstance(data, dict) or not data.get(CONF_USE_WEATHER_SERVICE):
            return None
        return data.get(CONF_WEATHER_SERVICE)

    async def async_create_mapping(self, data: dict) -> MappingEntry:
        """Create a new MappingEntry."""
        if isinstance(data.get(MAPPING_MAPPINGS), dict):
            data = {
                **data,
                MAPPING_MAPPINGS: normalize_mapping_conf(
                    dict(data[MAPPING_MAPPINGS]),
                    self.config.use_weather_service,
                    self.weather_service_in_use(),
                ),
            }
        if MAPPING_DATA in data:
            data = {**data, MAPPING_DATA: as_reading_list(data[MAPPING_DATA])}
        new_mapping = MappingEntry(**data)
        if not new_mapping.id:
            mappings = await self.async_get_mappings()
            new_mapping = attr.evolve(new_mapping, id=self.generate_next_id(mappings))
        self.mappings[int(new_mapping.id)] = new_mapping
        self.async_schedule_save()
        return mapping_as_dict(new_mapping)

    async def async_delete_mapping(self, mapping_id: str) -> None:
        """Delete MappingEntry."""
        mapping_id = int(mapping_id)
        if mapping_id in self.mappings:
            del self.mappings[mapping_id]
            self.async_schedule_save()
            return True
        return False

    async def async_update_mapping(
        self, mapping_id: int, changes: dict
    ) -> MappingEntry:
        """Update existing mapping."""
        mapping_id = int(mapping_id)
        old = self.mappings[mapping_id]
        # make sure we don't override the ID
        changes.pop("id", None)
        if isinstance(changes.get(MAPPING_MAPPINGS), dict):
            changes[MAPPING_MAPPINGS] = normalize_mapping_conf(
                dict(changes[MAPPING_MAPPINGS]),
                self.config.use_weather_service,
                self.weather_service_in_use(),
            )
        if MAPPING_DATA in changes:
            changes[MAPPING_DATA] = as_reading_list(changes[MAPPING_DATA])
        for field in (MAPPING_DATA_LAST_ENTRY, MAPPING_DATA_LAST_CALCULATION):
            if field in changes:
                changes[field] = as_field_values(changes[field])
        if old is not None:
            if old.data_last_entry is not None and len(old.data_last_entry) > 0:
                if MAPPING_DATA_LAST_ENTRY not in changes:
                    changes[MAPPING_DATA_LAST_ENTRY] = {}
                for key in old.data_last_entry:
                    if key not in changes[MAPPING_DATA_LAST_ENTRY]:
                        changes[MAPPING_DATA_LAST_ENTRY][key] = old.data_last_entry[key]
            if (
                old.data_last_calculation is not None
                and len(old.data_last_calculation) > 0
            ):
                if MAPPING_DATA_LAST_CALCULATION not in changes:
                    changes[MAPPING_DATA_LAST_CALCULATION] = {}
                for key in old.data_last_calculation:
                    if key not in changes[MAPPING_DATA_LAST_CALCULATION]:
                        changes[MAPPING_DATA_LAST_CALCULATION][key] = (
                            old.data_last_calculation[key]
                        )
        new = self.mappings[mapping_id] = attr.evolve(old, **changes)
        self.async_schedule_save()
        return mapping_as_dict(new)

    async def async_get_irrigation_history(self):
        """Return every recorded irrigation run, oldest first."""
        return [attr.asdict(entry) for entry in self.irrigation_history]

    async def async_add_irrigation_history(self, data: dict) -> dict:
        """Record one completed irrigation run and prune what has aged out.

        Runs are appended in completion order, which is also start order for
        sequential watering; the panel sorts by start time anyway, so a parallel
        run finishing early cannot put the list out of order for the user.
        """
        entry = IrrigationHistoryEntry(**data)
        self.irrigation_history.append(entry)
        self._prune_irrigation_history()
        self.async_schedule_save()
        return attr.asdict(entry)

    def _prune_irrigation_history(self) -> None:
        """Drop runs older than the retention window, then cap the total kept."""
        cutoff = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            days=IRRIGATION_HISTORY_RETENTION_DAYS
        )
        kept = []
        for entry in self.irrigation_history:
            started = _parse_history_start(entry.start)
            # An unparseable timestamp cannot be aged out; keep it and let the
            # entry cap below bound it, rather than silently dropping a run.
            if started is not None and started < cutoff:
                continue
            kept.append(entry)
        if len(kept) > IRRIGATION_HISTORY_MAX_ENTRIES:
            kept = kept[-IRRIGATION_HISTORY_MAX_ENTRIES:]
        self.irrigation_history = kept

    def generate_next_id(self, the_list):
        """Generate a next id for the_list."""
        if the_list is None or len(the_list) == 0:
            return 0
        ids = [the_list[i]["id"] for i in range(len(the_list))]
        if ids is None:
            return 0
        return max(ids) + 1


@bind_hass
async def async_get_registry(hass: HomeAssistant) -> SmartIrrigationStorage:
    """Return Smart Irrigation storage instance."""
    task = hass.data.get(DATA_REGISTRY)

    if task is None:

        async def _load_reg() -> SmartIrrigationStorage:
            registry = SmartIrrigationStorage(hass)
            await registry.async_load()
            return registry

        # Create task to load registry asynchronously - will be awaited below
        task = hass.data[DATA_REGISTRY] = hass.async_create_task(_load_reg())

    data = await task
    return cast(SmartIrrigationStorage, data)
